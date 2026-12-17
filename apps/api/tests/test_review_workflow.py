import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException

from app.api.v1.documents import (
    ensure_review_version,
    serialize_review_event,
)


class ReviewVersionTests(unittest.TestCase):
    def test_missing_expected_version_skips_check(self) -> None:
        document = SimpleNamespace(review_version=4)

        ensure_review_version(document, None)

    def test_matching_version_passes(self) -> None:
        document = SimpleNamespace(review_version=4)

        ensure_review_version(document, 4)

    def test_stale_version_returns_conflict(self) -> None:
        document = SimpleNamespace(review_version=5)

        with self.assertRaises(HTTPException) as context:
            ensure_review_version(document, 4)

        self.assertEqual(context.exception.status_code, 409)
        self.assertIn("refresh", context.exception.detail)


class ReviewEventSerializationTests(unittest.TestCase):
    def test_event_is_serialized_for_api(self) -> None:
        event_id = uuid.uuid4()
        document_id = uuid.uuid4()
        actor_id = uuid.uuid4()
        created_at = datetime(2026, 12, 17, tzinfo=timezone.utc)
        event = SimpleNamespace(
            id=event_id,
            document_id=document_id,
            actor_user_id=actor_id,
            action="edit",
            field_name="total_amount",
            previous_value=120.0,
            new_value=125.0,
            comment="Corrected amount",
            created_at=created_at,
        )

        serialized = serialize_review_event(event)

        self.assertEqual(
            serialized,
            {
                "id": str(event_id),
                "document_id": str(document_id),
                "actor_user_id": str(actor_id),
                "action": "edit",
                "field_name": "total_amount",
                "previous_value": 120.0,
                "new_value": 125.0,
                "comment": "Corrected amount",
                "created_at": created_at.isoformat(),
            },
        )

    def test_anonymous_actor_is_null(self) -> None:
        created_at = datetime(2026, 12, 17, tzinfo=timezone.utc)
        event = SimpleNamespace(
            id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            actor_user_id=None,
            action="approve",
            field_name=None,
            previous_value="unvalidated",
            new_value="validated",
            comment=None,
            created_at=created_at,
        )

        self.assertIsNone(serialize_review_event(event)["actor_user_id"])


if __name__ == "__main__":
    unittest.main()
