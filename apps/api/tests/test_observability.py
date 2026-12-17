import json
import logging
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.observability import (
    REQUEST_ID_HEADER,
    JsonLogFormatter,
    normalize_request_id,
)
from app.main import app
from app.services.throttling import RateLimitExceeded


class RequestObservabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_normalize_request_id_rejects_unsafe_values(self) -> None:
        self.assertIsNone(normalize_request_id(None))
        self.assertIsNone(normalize_request_id(""))
        self.assertIsNone(normalize_request_id("bad id"))
        self.assertIsNone(normalize_request_id("x" * 129))
        self.assertEqual(normalize_request_id(" req-1.a:b_2 "), "req-1.a:b_2")

    def test_response_gets_generated_request_id_and_json_log(self) -> None:
        with self.assertLogs("docuflow.request", level="INFO") as captured:
            response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)

        request_id = response.headers.get(REQUEST_ID_HEADER)
        self.assertIsNotNone(request_id)
        self.assertEqual(len(request_id), 32)

        record = captured.records[-1]
        self.assertEqual(record.request_id, request_id)
        self.assertEqual(record.method, "GET")
        self.assertEqual(record.path, "/health")
        self.assertEqual(record.status, 200)
        self.assertGreaterEqual(record.duration_ms, 0)

        payload = json.loads(JsonLogFormatter().format(record))
        self.assertEqual(payload["request_id"], request_id)
        self.assertEqual(payload["status"], 200)

    def test_incoming_request_id_is_echoed(self) -> None:
        response = self.client.get(
            "/health",
            headers={REQUEST_ID_HEADER: "trace-abc_123"},
        )

        self.assertEqual(
            response.headers.get(REQUEST_ID_HEADER),
            "trace-abc_123",
        )

    def test_invalid_incoming_request_id_is_replaced(self) -> None:
        response = self.client.get(
            "/health",
            headers={REQUEST_ID_HEADER: "bad id with spaces"},
        )

        request_id = response.headers.get(REQUEST_ID_HEADER)
        self.assertIsNotNone(request_id)
        self.assertNotEqual(request_id, "bad id with spaces")
        self.assertEqual(len(request_id), 32)

    def test_http_errors_include_code_and_request_id(self) -> None:
        response = self.client.get("/does-not-exist")

        self.assertEqual(response.status_code, 404)
        body = response.json()
        self.assertEqual(body["detail"], "Not Found")
        self.assertEqual(body["error_code"], "not_found")
        self.assertEqual(
            body["request_id"],
            response.headers.get(REQUEST_ID_HEADER),
        )

    def test_validation_errors_include_code_and_request_id(self) -> None:
        response = self.client.post("/api/v1/auth/login", json={})

        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertIsInstance(body["detail"], list)
        self.assertEqual(body["error_code"], "validation_error")
        self.assertEqual(
            body["request_id"],
            response.headers.get(REQUEST_ID_HEADER),
        )

    def test_unauthorized_errors_keep_headers_and_code(self) -> None:
        response = self.client.get(
            f"/api/v1/documents?organization_id={uuid.uuid4()}",
            headers={"Authorization": "Bearer invalid"},
        )

        self.assertEqual(response.status_code, 401)
        body = response.json()
        self.assertEqual(body["error_code"], "unauthorized")
        self.assertIn("WWW-Authenticate", response.headers)


class AskQuotaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.user = SimpleNamespace(id=uuid.uuid4())
        self.organization_id = uuid.uuid4()
        self.db = SimpleNamespace(commit=AsyncMock())

        async def fake_get_current_user():
            return self.user

        async def fake_get_db():
            yield self.db

        app.dependency_overrides[get_current_user] = fake_get_current_user
        app.dependency_overrides[get_db] = fake_get_db

    def tearDown(self) -> None:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    def test_ask_enforces_per_user_and_per_org_quotas(self) -> None:
        enforce = AsyncMock()

        with (
            patch(
                "app.api.v1.documents.get_membership",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.enforce_rate_limit",
                new=enforce,
            ),
            patch(
                "app.api.v1.documents.ask_about_documents",
                new=AsyncMock(return_value={"answer": "ok"}),
            ) as ask,
        ):
            response = self.client.post(
                "/api/v1/documents/ask",
                json={
                    "question": "What is in my documents?",
                    "organization_id": str(self.organization_id),
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"answer": "ok"})
        self.assertEqual(enforce.await_count, 2)

        user_call, org_call = enforce.await_args_list
        self.assertEqual(user_call.args, (self.db,))
        self.assertEqual(
            user_call.kwargs,
            {
                "bucket": "documents.ask.user",
                "key": str(self.user.id),
                "limit": settings.ask_rate_limit_per_hour,
                "window_seconds": 3600,
            },
        )
        self.assertEqual(org_call.args, (self.db,))
        self.assertEqual(
            org_call.kwargs,
            {
                "bucket": "documents.ask.organization",
                "key": str(self.organization_id),
                "limit": settings.ask_daily_quota_per_organization,
                "window_seconds": 86400,
            },
        )
        self.assertEqual(self.db.commit.await_count, 1)
        ask.assert_awaited_once()

    def test_daily_org_quota_returns_429_and_persists_counter(self) -> None:
        enforce = AsyncMock(side_effect=[None, RateLimitExceeded(120)])

        with (
            patch(
                "app.api.v1.documents.get_membership",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.enforce_rate_limit",
                new=enforce,
            ),
            patch(
                "app.api.v1.documents.ask_about_documents",
                new=AsyncMock(),
            ) as ask,
        ):
            response = self.client.post(
                "/api/v1/documents/ask",
                json={
                    "question": "What is in my documents?",
                    "organization_id": str(self.organization_id),
                },
            )

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers.get("Retry-After"), "120")
        body = response.json()
        self.assertEqual(body["error_code"], "rate_limited")
        self.assertIn("daily assistant quota", body["detail"])
        self.assertEqual(self.db.commit.await_count, 1)
        ask.assert_not_awaited()

    def test_quota_limits_can_be_disabled_by_zero(self) -> None:
        self.organization_id = uuid.uuid4()

        with (
            patch(
                "app.api.v1.documents.get_membership",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.api.v1.documents.enforce_rate_limit",
                new=AsyncMock(),
            ) as enforce,
            patch(
                "app.api.v1.documents.ask_about_documents",
                new=AsyncMock(return_value={"answer": "ok"}),
            ),
        ):
            response = self.client.post(
                "/api/v1/documents/ask",
                json={
                    "question": "Any documents?",
                    "organization_id": str(self.organization_id),
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(enforce.await_count, 2)
        self.assertEqual(logging.getLogger().level, logging.INFO)


if __name__ == "__main__":
    unittest.main()
