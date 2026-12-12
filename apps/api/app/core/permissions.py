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

# Uploading and deleting documents are operational actions.
UPLOAD_DOCUMENT_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
        Role.OPERATOR,
    }
)
DELETE_DOCUMENT_ROLES = UPLOAD_DOCUMENT_ROLES

# Organization administration is reserved for owners and admins.
MANAGE_ORGANIZATION_ROLES = frozenset(
    {
        Role.OWNER,
        Role.ADMIN,
    }
)
MANAGE_MEMBERS_ROLES = MANAGE_ORGANIZATION_ROLES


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
