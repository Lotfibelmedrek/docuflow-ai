
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr


class WorkspaceSummary(BaseModel):
    """A single organization workspace the user can access."""

    id: UUID
    name: str
    slug: str
    role: str
    is_active: bool = True


class OrganizationMemberResponse(BaseModel):
    """A membership with the minimal user context needed for display."""

    membership_id: UUID
    user_id: UUID
    email: EmailStr
    full_name: str
    role: Literal[
        "owner",
        "admin",
        "operator",
        "reviewer",
        "viewer",
    ]
    created_at: datetime


class OrganizationDetailResponse(BaseModel):
    """Organization details including its members."""

    id: UUID
    name: str
    slug: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    members: list[OrganizationMemberResponse]


class AddMemberRequest(BaseModel):
    """Invite / add an email address to the organization."""

    email: EmailStr
    role: Literal[
        "owner",
        "admin",
        "operator",
        "reviewer",
        "viewer",
    ] = "viewer"


class TransferOwnershipRequest(BaseModel):
    """Transfer organization ownership to another member."""

    user_id: UUID


class ChangeMemberRoleRequest(BaseModel):
    """Change a membership role."""

    role: Literal[
        "owner",
        "admin",
        "operator",
        "reviewer",
        "viewer",
    ]
