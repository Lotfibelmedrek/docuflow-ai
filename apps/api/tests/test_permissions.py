import unittest
import uuid
from types import SimpleNamespace

from fastapi import HTTPException

from app.api.dependencies import get_membership, require_membership_role
from app.core.permissions import (
    DELETE_DOCUMENT_ROLES,
    READ_DOCUMENT_ROLES,
    UPLOAD_DOCUMENT_ROLES,
    Role,
    has_any_role,
)
from app.models.membership import Membership


class RoleTests(unittest.TestCase):
    def test_role_values_match_database_constraint(self) -> None:
        self.assertEqual(
            {role.value for role in Role},
            {
                "owner",
                "admin",
                "operator",
                "reviewer",
                "viewer",
            },
        )

    def test_unknown_roles_fail_closed(self) -> None:
        self.assertFalse(has_any_role("superadmin", READ_DOCUMENT_ROLES))
        self.assertFalse(has_any_role("", READ_DOCUMENT_ROLES))

    def test_every_member_can_read_documents(self) -> None:
        for role in Role:
            self.assertTrue(
                has_any_role(role, READ_DOCUMENT_ROLES),
                msg=f"{role.value} should be able to read documents",
            )

    def test_upload_and_delete_permissions(self) -> None:
        allowed_roles = {Role.OWNER, Role.ADMIN, Role.OPERATOR}
        denied_roles = {Role.REVIEWER, Role.VIEWER}

        for role in allowed_roles:
            self.assertTrue(
                has_any_role(role, UPLOAD_DOCUMENT_ROLES),
                msg=f"{role.value} should be able to upload",
            )
            self.assertTrue(
                has_any_role(role, DELETE_DOCUMENT_ROLES),
                msg=f"{role.value} should be able to delete",
            )

        for role in denied_roles:
            self.assertFalse(
                has_any_role(role, UPLOAD_DOCUMENT_ROLES),
                msg=f"{role.value} should not be able to upload",
            )
            self.assertFalse(
                has_any_role(role, DELETE_DOCUMENT_ROLES),
                msg=f"{role.value} should not be able to delete",
            )

    def test_string_roles_are_normalized(self) -> None:
        self.assertTrue(
            has_any_role("owner", UPLOAD_DOCUMENT_ROLES)
        )
        self.assertFalse(
            has_any_role("viewer", UPLOAD_DOCUMENT_ROLES)
        )


class MembershipRoleTests(unittest.TestCase):
    def test_allowed_role_passes(self) -> None:
        membership = Membership(role="owner")

        require_membership_role(
            membership,
            UPLOAD_DOCUMENT_ROLES,
            "upload documents",
        )

    def test_denied_role_raises_403(self) -> None:
        membership = Membership(role="viewer")

        with self.assertRaises(HTTPException) as context:
            require_membership_role(
                membership,
                UPLOAD_DOCUMENT_ROLES,
                "upload documents",
            )

        self.assertEqual(context.exception.status_code, 403)

    def test_unknown_role_raises_403(self) -> None:
        membership = Membership(role="superadmin")

        with self.assertRaises(HTTPException) as context:
            require_membership_role(
                membership,
                UPLOAD_DOCUMENT_ROLES,
                "upload documents",
            )

        self.assertEqual(context.exception.status_code, 403)


class _EmptyResult:
    def scalar_one_or_none(self) -> None:
        return None


class _FakeSession:
    async def execute(self, statement) -> _EmptyResult:
        return _EmptyResult()


class MembershipLookupTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_inactive_membership_raises_403(self) -> None:
        user = SimpleNamespace(id=uuid.uuid4())

        with self.assertRaises(HTTPException) as context:
            await get_membership(
                organization_id=uuid.uuid4(),
                user=user,
                db=_FakeSession(),
            )

        self.assertEqual(context.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
