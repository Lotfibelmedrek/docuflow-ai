
import uuid

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_user,
    get_membership,
    require_membership_role,
)
from app.core.database import get_db
from app.core.permissions import (
    MANAGE_ORGANIZATION_ROLES,
    can_assign_role,
    can_modify_member,
)
from app.services.audit_service import record_audit_event
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.organizations import (
    AddMemberRequest,
    ChangeMemberRoleRequest,
    OrganizationDetailResponse,
    OrganizationMemberResponse,
    TransferOwnershipRequest,
    WorkspaceSummary,
)


router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"],
)


def _as_workspace_summary(
    membership: Membership,
    organization: Organization,
) -> WorkspaceSummary:
    return WorkspaceSummary(
        id=organization.id,
        name=organization.name,
        slug=organization.slug,
        role=membership.role,
        is_active=organization.is_active,
    )


@router.get(
    "/mine",
    response_model=list[WorkspaceSummary],
)
async def list_my_organizations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return every active organization workspace the user belongs to."""

    result = await db.execute(
        select(Membership, Organization)
        .join(
            Organization,
            Organization.id == Membership.organization_id,
        )
        .where(
            Membership.user_id == user.id,
            Organization.is_active.is_(True),
        )
        .order_by(Membership.created_at.asc())
    )

    rows = result.all()

    return [
        _as_workspace_summary(membership, organization)
        for membership, organization in rows
    ]


@router.get(
    "/{organization_id}",
    response_model=OrganizationDetailResponse,
)
async def get_organization(
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return organization details with its current members."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        MANAGE_ORGANIZATION_ROLES,
        "manage organization members",
    )

    organization = await db.get(Organization, organization_id)

    if organization is None or not organization.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )

    members_result = await db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == organization_id)
        .order_by(Membership.created_at.asc())
    )

    member_rows = members_result.all()

    members = [
        OrganizationMemberResponse(
            membership_id=member.id,
            user_id=member_user.id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=str(member.role),
            created_at=member.created_at,
        )
        for member, member_user in member_rows
    ]

    return OrganizationDetailResponse(
        id=organization.id,
        name=organization.name,
        slug=organization.slug,
        is_active=organization.is_active,
        created_at=organization.created_at,
        updated_at=organization.updated_at,
        members=members,
    )


@router.post(
    "/{organization_id}/members",
    status_code=status.HTTP_201_CREATED,
)
async def add_organization_member(
    organization_id: uuid.UUID,
    data: AddMemberRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add an organization member directly (email + role)."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        MANAGE_ORGANIZATION_ROLES,
        "manage organization members",
    )

    if not can_assign_role(membership.role, data.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You cannot grant this role. "
                "Only the organization owner can assign administrators."
            ),
        )

    email = data.email.strip().lower()

    member = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    existing = await db.scalar(
        select(Membership).where(
            and_(
                Membership.user_id == member.id,
                Membership.organization_id == organization_id,
            )
        )
    )

    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member",
        )

    db.add(
        Membership(
            user_id=member.id,
            organization_id=organization_id,
            role=data.role,
        )
    )

    await record_audit_event(
        db,
        "organization.member_added",
        actor_user_id=user.id,
        target_user_id=member.id,
        organization_id=organization_id,
        metadata={"email": member.email, "role": data.role},
    )

    await db.commit()

    return {
        "message": "Member added successfully",
        "membership": {
            "user_id": str(member.id),
            "organization_id": str(organization_id),
            "role": data.role,
        },
    }


@router.patch(
    "/{organization_id}/members/{user_id}",
)
async def change_organization_member_role(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    data: ChangeMemberRoleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change a membership role."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        MANAGE_ORGANIZATION_ROLES,
        "manage organization members",
    )

    target = await db.scalar(
        select(Membership).where(
            and_(
                Membership.user_id == user_id,
                Membership.organization_id == organization_id,
            )
        )
    )

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership not found",
        )

    # Ownership is never reassigned through this endpoint: the owner
    # must use the explicit transfer flow, which also demotes the
    # previous owner atomically.
    if str(target.role) == "owner":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Organization ownership cannot be changed here. "
                "Use the ownership transfer endpoint instead."
            ),
        )

    if not can_modify_member(membership.role, target.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot modify this member",
        )

    if not can_assign_role(membership.role, data.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot grant this role",
        )

    previous_role = str(target.role)
    target.role = data.role

    await record_audit_event(
        db,
        "organization.member_role_changed",
        actor_user_id=user.id,
        target_user_id=user_id,
        organization_id=organization_id,
        metadata={
            "previous_role": previous_role,
            "new_role": data.role,
        },
    )

    await db.commit()

    return {
        "message": "Member role updated successfully",
        "user_id": str(user_id),
        "role": data.role,
    }


@router.delete(
    "/{organization_id}/members/{user_id}",
)
async def remove_organization_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove an organization member (self-removal or admin removal)."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        MANAGE_ORGANIZATION_ROLES,
        "manage organization members",
    )

    target = await db.scalar(
        select(Membership).where(
            and_(
                Membership.user_id == user_id,
                Membership.organization_id == organization_id,
            )
        )
    )

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership not found",
        )

    if not can_modify_member(membership.role, target.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot remove this member",
        )

    if str(target.role) == "owner" and str(target.organization_id) == str(
        organization_id
    ):
        owners_count = await db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.organization_id == organization_id,
                Membership.role == "owner",
            )
        )

        if owners_count is not None and owners_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The last organization owner cannot be removed",
            )

    removed_role = str(target.role)

    await db.delete(target)

    await record_audit_event(
        db,
        "organization.member_removed",
        actor_user_id=user.id,
        target_user_id=user_id,
        organization_id=organization_id,
        metadata={"role": removed_role},
    )

    await db.commit()

    return {"message": "Member removed successfully"}


@router.post(
    "/{organization_id}/leave",
)
async def leave_organization(
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Leave an organization, unless the user is its last owner."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    current_role = str(membership.role)

    if current_role == "owner":
        owners_count = await db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.organization_id == organization_id,
                Membership.role == "owner",
            )
        )

        if owners_count is not None and owners_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Transfer ownership to another member "
                    "before leaving this organization"
                ),
            )

    await db.delete(membership)

    await record_audit_event(
        db,
        "organization.member_left",
        actor_user_id=user.id,
        target_user_id=user.id,
        organization_id=organization_id,
        metadata={"role": current_role},
    )

    await db.commit()

    return {"message": "You have left the organization"}


@router.post(
    "/{organization_id}/transfer",
)
async def transfer_organization_ownership(
    organization_id: uuid.UUID,
    data: TransferOwnershipRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Transfer ownership to another member; the previous owner becomes admin."""

    membership = await get_membership(
        organization_id,
        user,
        db,
    )

    if str(membership.role) != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the organization owner can transfer ownership",
        )

    if data.user_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You already own this organization",
        )

    target = await db.scalar(
        select(Membership).where(
            and_(
                Membership.user_id == data.user_id,
                Membership.organization_id == organization_id,
            )
        )
    )

    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership not found",
        )

    target.role = "owner"
    membership.role = "admin"

    await record_audit_event(
        db,
        "organization.ownership_transferred",
        actor_user_id=user.id,
        target_user_id=data.user_id,
        organization_id=organization_id,
        metadata={"previous_owner_role": "admin"},
    )

    await db.commit()

    return {
        "message": "Ownership transferred successfully",
        "new_owner_id": str(data.user_id),
    }
