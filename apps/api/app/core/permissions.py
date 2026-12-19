"""Central role definitions and authorization helpers.

Keeping role names and permission sets in one module prevents the API routes,
database constraints, and future organization-management endpoints from
drifting apart.
"""

from enum import StrEnum


class Role(StrEnum):
    """Roles supported by the membership table."""

    OWNER = "owner"
    ADMIN = "admin"
    OPERATOR = "operator"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


# Every member of an organization can read its documents.
READ_DOCUMENT_ROLES = frozenset(Role)

# Verbose processing diagnostics (exception text, storage internals) are
# only exposed to organization administrators. Other members receive a
# generic "processing failed" message and can retry.
PROCESSING_DETAILS_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
    }
)

# Uploading and deleting documents are operational actions.
UPLOAD_DOCUMENT_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
        Role.OPERATOR,
    }
)
DELETE_DOCUMENT_ROLES = UPLOAD_DOCUMENT_ROLES

# Reviewing extracted data (validating or rejecting a document and
# correcting its structured fields) is an operational/reviewer duty.
# Viewers only read documents.
VALIDATE_DOCUMENT_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
        Role.OPERATOR,
        Role.REVIEWER,
    }
)

# Organization roles that may export analytics data as CSV.
EXPORT_ANALYTICS_ROLES = VALIDATE_DOCUMENT_ROLES

# Organization administration is reserved for owners and admins.
MANAGE_ORGANIZATION_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
    }
)
MANAGE_MEMBERS_ROLES = MANAGE_ORGANIZATION_ROLES

# Roles that may be granted through the member-management endpoints.
# ``owner`` is deliberately absent: ownership only changes through the
# explicit transfer endpoint, which atomically demotes the previous
# owner. Letting a regular role update assign ``owner`` would allow any
# admin to create a second owner and bypass that invariant entirely.
ASSIGNABLE_ROLES_BY_ACTOR: dict[Role, frozenset[Role]] = {
    Role.OWNER: frozenset(
        {
            Role.ADMIN,
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        }
    ),
    Role.ADMIN: frozenset(
        {
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        }
    ),
}

# Roles whose membership may be modified (role change or removal)
# through the member-management endpoints. Owners are untouchable there:
# they must transfer ownership or leave explicitly. Admins cannot
# manage other admins, which prevents peers from locking each other out.
MODIFIABLE_ROLES_BY_ACTOR: dict[Role, frozenset[Role]] = {
    Role.OWNER: frozenset(
        {
            Role.ADMIN,
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        }
    ),
    Role.ADMIN: frozenset(
        {
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        }
    ),
}


def _as_role(value: str | Role) -> Role | None:
    try:
        return Role(value)
    except ValueError:
        return None


def can_assign_role(
    actor_role: str | Role,
    new_role: str | Role,
) -> bool:
    """Return whether ``actor_role`` may grant ``new_role`` to a member."""

    actor = _as_role(actor_role)
    target = _as_role(new_role)

    if actor is None or target is None:
        return False

    return target in ASSIGNABLE_ROLES_BY_ACTOR.get(actor, frozenset())


def can_modify_member(
    actor_role: str | Role,
    target_role: str | Role,
) -> bool:
    """Return whether ``actor_role`` may change or remove ``target_role``."""

    actor = _as_role(actor_role)
    target = _as_role(target_role)

    if actor is None or target is None:
        return False

    return target in MODIFIABLE_ROLES_BY_ACTOR.get(actor, frozenset())


def has_any_role(
    role: str | Role,
    allowed_roles: frozenset[Role],
) -> bool:
    """Return whether a stored role is one of the allowed roles.

    Unknown role values are treated as unauthorized. The database check
    constraint should make this impossible, but authorization must fail
    closed if the data is ever inconsistent.
    """

    try:
        normalized_role = Role(role)
    except ValueError:
        return False

    return normalized_role in allowed_roles
