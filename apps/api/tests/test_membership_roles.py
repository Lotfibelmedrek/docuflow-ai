
import unittest
import uuid

from pydantic import ValidationError

from app.core.permissions import (
    Role,
    can_assign_role,
    can_modify_member,
)
from app.schemas.organizations import (
    AddMemberRequest,
    ChangeMemberRoleRequest,
)


class AssignableRoleTests(unittest.TestCase):
    def test_owner_can_grant_every_non_owner_role(self) -> None:
        for role in (
            Role.ADMIN,
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        ):
            self.assertTrue(can_assign_role(Role.OWNER, role))

    def test_owner_cannot_grant_owner_through_role_endpoints(self) -> None:
        self.assertFalse(can_assign_role(Role.OWNER, Role.OWNER))

    def test_admin_cannot_grant_admin_or_owner(self) -> None:
        self.assertFalse(can_assign_role(Role.ADMIN, Role.ADMIN))
        self.assertFalse(can_assign_role(Role.ADMIN, Role.OWNER))

    def test_admin_can_grant_operational_roles(self) -> None:
        for role in (Role.OPERATOR, Role.REVIEWER, Role.VIEWER):
            self.assertTrue(can_assign_role(Role.ADMIN, role))

    def test_non_administrative_roles_grant_nothing(self) -> None:
        for actor in (Role.OPERATOR, Role.REVIEWER, Role.VIEWER):
            for target in Role:
                self.assertFalse(
                    can_assign_role(actor, target),
                    msg=f"{actor} should not grant {target}",
                )

    def test_unknown_roles_fail_closed(self) -> None:
        self.assertFalse(can_assign_role("superadmin", Role.VIEWER))
        self.assertFalse(can_assign_role(Role.OWNER, "root"))


class ModifiableMemberTests(unittest.TestCase):
    def test_owner_cannot_modify_an_owner(self) -> None:
        self.assertFalse(can_modify_member(Role.OWNER, Role.OWNER))

    def test_owner_can_modify_non_owner_members(self) -> None:
        for role in (
            Role.ADMIN,
            Role.OPERATOR,
            Role.REVIEWER,
            Role.VIEWER,
        ):
            self.assertTrue(can_modify_member(Role.OWNER, role))

    def test_admin_cannot_modify_owner_or_admin(self) -> None:
        self.assertFalse(can_modify_member(Role.ADMIN, Role.OWNER))
        self.assertFalse(can_modify_member(Role.ADMIN, Role.ADMIN))

    def test_admin_can_modify_operational_members(self) -> None:
        for role in (Role.OPERATOR, Role.REVIEWER, Role.VIEWER):
            self.assertTrue(can_modify_member(Role.ADMIN, role))

    def test_everyone_else_cannot_modify_anyone(self) -> None:
        for actor in (Role.OPERATOR, Role.REVIEWER, Role.VIEWER):
            for target in Role:
                self.assertFalse(
                    can_modify_member(actor, target),
                    msg=f"{actor} should not modify {target}",
                )


class RoleRequestSchemaTests(unittest.TestCase):
    def test_add_member_rejects_owner_role(self) -> None:
        with self.assertRaises(ValidationError):
            AddMemberRequest(
                email="member@example.com",
                role="owner",
            )

    def test_change_role_rejects_owner_role(self) -> None:
        with self.assertRaises(ValidationError):
            ChangeMemberRoleRequest(role="owner")

    def test_non_owner_roles_are_accepted(self) -> None:
        for role in ("admin", "operator", "reviewer", "viewer"):
            self.assertEqual(
                AddMemberRequest(
                    email="member@example.com",
                    role=role,
                ).role,
                role,
            )
            self.assertEqual(
                ChangeMemberRoleRequest(role=role).role,
                role,
            )

    def test_transfer_request_requires_a_user_id(self) -> None:
        from app.schemas.organizations import TransferOwnershipRequest

        self.assertEqual(
            TransferOwnershipRequest(
                user_id=uuid.UUID(
                    "00000000-0000-0000-0000-000000000001"
                )
            ).user_id,
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
        )


if __name__ == "__main__":
    unittest.main()
