import asyncio
import json
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from app.core.metrics import MetricsRegistry, request_metrics
from app.core.observability import (
    JsonLogFormatter,
    report_exception,
)
from app.main import app
from app.services.health import (
    _check_worker,
    build_readiness,
    check_redis,
)
from app.workers.processing_worker import worker_health


class MetricsRegistryTests(unittest.TestCase):
    def test_observe_tracks_totals_errors_and_cumulative_buckets(self) -> None:
        registry = MetricsRegistry()
        registry.observe(
            method="GET",
            route="/api/v1/documents",
            status_code=200,
            duration_ms=12.5,
        )
        registry.observe(
            method="POST",
            route="/api/v1/documents/upload",
            status_code=500,
            duration_ms=250.0,
        )
        registry.observe(
            method="GET",
            route="/api/v1/documents",
            status_code=404,
            duration_ms=4.0,
        )

        snapshot = registry.snapshot()

        self.assertEqual(snapshot["requests_total"], 3)
        self.assertEqual(snapshot["requests_4xx_total"], 1)
        self.assertEqual(snapshot["requests_5xx_total"], 1)
        self.assertEqual(snapshot["max_duration_ms"], 250.0)
        self.assertEqual(
            snapshot["avg_duration_ms"],
            round((12.5 + 250.0 + 4.0) / 3, 2),
        )
        self.assertEqual(
            snapshot["latency_buckets_cumulative"]["5"], 1
        )
        self.assertEqual(
            snapshot["latency_buckets_cumulative"]["25"], 2
        )
        self.assertEqual(
            snapshot["latency_buckets_cumulative"]["250"], 3
        )
        routes = {route["route"]: route for route in snapshot["routes"]}
        self.assertEqual(
            routes["GET /api/v1/documents"]["requests"], 2
        )
        self.assertEqual(
            routes["POST /api/v1/documents/upload"]["errors_5xx"], 1
        )

        registry.reset()
        empty = registry.snapshot()
        self.assertEqual(empty["requests_total"], 0)
        self.assertEqual(empty["routes"], [])


class RequestMiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        request_metrics.reset()

    def test_requests_are_recorded_in_metrics_registry(self) -> None:
        client = TestClient(app)
        response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        snapshot = request_metrics.snapshot()
        self.assertGreaterEqual(snapshot["requests_total"], 1)
        routes = {
            route["route"]: route for route in snapshot["routes"]
        }
        self.assertIn("GET /health", routes)
        self.assertEqual(routes["GET /health"]["errors_5xx"], 0)

    def test_unhandled_exception_returns_json_500_and_reports(self) -> None:
        async def boom():
            raise RuntimeError("boom during request")

        route_path = f"/test-unhandled-{uuid.uuid4().hex}"
        app.add_api_route(route_path, boom, methods=["GET"])
        client = TestClient(app, raise_server_exceptions=False)

        try:
            with (
                patch.object(
                    settings,
                    "error_report_webhook_url",
                    "https://errors.example/ingest",
                ),
                patch(
                    "app.core.observability._post_error_webhook"
                ) as webhook,
                self.assertLogs("docuflow.request", level="ERROR") as logs,
            ):
                response = client.get(
                    route_path,
                    headers={"X-Request-ID": "err-trace-1"},
                )
        finally:
            app.router.routes = [
                route
                for route in app.router.routes
                if getattr(route, "path", None) != route_path
            ]

        self.assertEqual(response.status_code, 500)
        body = response.json()
        self.assertEqual(body["detail"], "Internal server error")
        self.assertEqual(body["error_code"], "internal_error")
        self.assertEqual(body["request_id"], "err-trace-1")
        self.assertEqual(
            response.headers["X-Request-ID"], "err-trace-1"
        )

        webhook.assert_called_once()
        url, payload = webhook.call_args.args
        self.assertEqual(url, "https://errors.example/ingest")
        self.assertEqual(payload["event"], "error_report")
        self.assertEqual(payload["request_id"], "err-trace-1")
        self.assertEqual(payload["error_type"], "RuntimeError")
        self.assertIn("boom during request", payload["error_message"])
        self.assertIn("Traceback", payload["stack"])

        report_records = [
            record
            for record in logs.records
            if getattr(record, "event", None) == "error_report"
        ]
        self.assertEqual(len(report_records), 1)
        formatted = json.loads(
            JsonLogFormatter().format(report_records[0])
        )
        self.assertEqual(formatted["event"], "error_report")
        self.assertEqual(formatted["error_type"], "RuntimeError")
        self.assertIn("exception", formatted)

        snapshot = request_metrics.snapshot()
        self.assertGreaterEqual(snapshot["requests_5xx_total"], 1)

    def test_report_exception_skips_webhook_when_not_configured(self) -> None:
        with (
            patch.object(settings, "error_report_webhook_url", None),
            patch(
                "app.core.observability._post_error_webhook"
            ) as webhook,
            self.assertLogs("docuflow.request", level="ERROR"),
        ):
            payload = report_exception(
                ValueError("bad value"),
                request_id="trace-2",
                method="GET",
                path="/x",
                status_code=500,
                duration_ms=1.0,
            )

        webhook.assert_not_called()
        self.assertEqual(payload["error_type"], "ValueError")


class HealthAndReadinessTests(unittest.TestCase):
    def test_liveness_endpoint_is_independent_of_dependencies(self) -> None:
        client = TestClient(app)
        response = client.get("/health/live")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "alive")
        self.assertEqual(body["service"], "docuflow-api")
        self.assertIn("worker_enabled", body)

    def test_ready_endpoint_returns_200_and_503(self) -> None:
        client = TestClient(app)

        async def ready(db):
            return (
                {
                    "status": "ready",
                    "checks": {
                        "database": {"status": "ok"},
                        "storage": {"status": "ok"},
                        "redis": {"status": "disabled"},
                        "worker": {"status": "ok"},
                    },
                    "queue": {
                        "status": "ok",
                        "queued": 0,
                        "running": 0,
                        "succeeded": 0,
                        "failed": 0,
                    },
                },
                True,
            )

        async def not_ready(db):
            return (
                {
                    "status": "not_ready",
                    "checks": {
                        "database": {"status": "ok"},
                        "storage": {
                            "status": "error",
                            "detail": "Storage unavailable",
                        },
                    },
                    "queue": {"status": "ok"},
                },
                False,
            )

        with patch(
            "app.main.build_readiness", new=AsyncMock(side_effect=ready)
        ):
            response = client.get("/health/ready")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")

        with patch(
            "app.main.build_readiness",
            new=AsyncMock(side_effect=not_ready),
        ):
            response = client.get("/health/ready")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")

    def test_build_readiness_aggregates_checks(self) -> None:
        async def run_case(
            *,
            database: dict,
            storage: dict,
            redis: dict,
            worker: dict,
        ) -> tuple[dict, bool]:
            with (
                patch(
                    "app.services.health.check_database",
                    new=AsyncMock(
                        return_value=(
                            database,
                            {
                                "status": "ok",
                                "queued": 2,
                                "running": 1,
                                "succeeded": 8,
                                "failed": 0,
                            },
                        )
                    ),
                ),
                patch(
                    "app.services.health.check_storage",
                    new=AsyncMock(return_value=storage),
                ),
                patch(
                    "app.services.health.check_redis",
                    new=AsyncMock(return_value=redis),
                ),
                patch(
                    "app.services.health._check_worker",
                    return_value=worker,
                ),
            ):
                return await build_readiness(object())

        payload, ready = asyncio.run(
            run_case(
                database={"status": "ok"},
                storage={"status": "ok"},
                redis={"status": "disabled"},
                worker={"status": "ok", "active_tasks": 1},
            )
        )
        self.assertTrue(ready)
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["queue"]["queued"], 2)

        payload, ready = asyncio.run(
            run_case(
                database={"status": "ok"},
                storage={"status": "error"},
                redis={"status": "disabled"},
                worker={"status": "ok"},
            )
        )
        self.assertFalse(ready)
        self.assertEqual(payload["status"], "not_ready")
        self.assertEqual(
            payload["checks"]["storage"]["status"], "error"
        )

        payload, ready = asyncio.run(
            run_case(
                database={"status": "error"},
                storage={"status": "ok"},
                redis={"status": "error"},
                worker={"status": "error"},
            )
        )
        self.assertFalse(ready)

        payload, ready = asyncio.run(
            run_case(
                database={"status": "ok"},
                storage={"status": "ok"},
                redis={"status": "ok"},
                worker={"status": "disabled"},
            )
        )
        self.assertTrue(ready)

    def test_worker_check_reports_disabled_and_missing_tasks(self) -> None:
        with patch(
            "app.services.health.worker_health",
            return_value={"enabled": False, "active_tasks": 0},
        ):
            state = _check_worker()

        self.assertEqual(state["status"], "disabled")

        with patch(
            "app.services.health.worker_health",
            return_value={"enabled": True, "active_tasks": 0},
        ):
            state = _check_worker()

        self.assertEqual(state["status"], "error")
        self.assertIn("No active worker", state["detail"])

        with patch(
            "app.services.health.worker_health",
            return_value={"enabled": True, "active_tasks": 1},
        ):
            state = _check_worker()

        self.assertEqual(state["status"], "ok")

    def test_redis_check_disabled_and_failure(self) -> None:
        with patch.object(settings, "redis_url", None):
            self.assertEqual(
                asyncio.run(check_redis()), {"status": "disabled"}
            )

        with patch.object(
            settings, "redis_url", "http://127.0.0.1:6379"
        ):
            self.assertEqual(
                asyncio.run(check_redis())["status"], "error"
            )

        with (
            patch.object(
                settings, "redis_url", "redis://127.0.0.1:6379/0"
            ),
            patch(
                "app.services.health.asyncio.open_connection",
                new=AsyncMock(side_effect=OSError("connection refused")),
            ),
        ):
            result = asyncio.run(check_redis())
            self.assertEqual(result["status"], "error")

    def test_worker_health_snapshot_has_operational_fields(self) -> None:
        state = worker_health()
        for key in (
            "enabled",
            "configured_concurrency",
            "active_tasks",
            "processed_jobs",
            "poll_failures",
        ):
            self.assertIn(key, state)

    def test_postgres_ssl_connect_args(self) -> None:
        import ssl

        from app.core.database import build_postgres_connect_args

        self.assertEqual(build_postgres_connect_args(None), {})
        self.assertEqual(build_postgres_connect_args("disable"), {})

        required = build_postgres_connect_args("require")["ssl"]
        self.assertEqual(required.verify_mode, ssl.CERT_NONE)
        self.assertFalse(required.check_hostname)

        verify_ca = build_postgres_connect_args("verify-ca")["ssl"]
        self.assertEqual(verify_ca.verify_mode, ssl.CERT_REQUIRED)
        self.assertFalse(verify_ca.check_hostname)

        verify_full = build_postgres_connect_args("verify-full")["ssl"]
        self.assertEqual(verify_full.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(verify_full.check_hostname)

        with self.assertRaises(ValueError):
            build_postgres_connect_args("bogus")

    def test_blank_optional_settings_are_treated_as_unset(self) -> None:
        from app.core.config import Settings

        sample = Settings(
            postgres_user="u",
            postgres_password="p",
            postgres_db="d",
            google_client_id="g",
            jwt_secret_key="j",
            s3_access_key="a",
            s3_secret_key="s",
            ai_api_key="",
            metrics_token="   ",
            redis_url="",
            error_report_webhook_url="",
            s3_ca_bundle="",
        )
        self.assertIsNone(sample.ai_api_key)
        self.assertIsNone(sample.metrics_token)
        self.assertIsNone(sample.redis_url)
        self.assertIsNone(sample.error_report_webhook_url)
        self.assertIsNone(sample.s3_ca_bundle)

    def test_s3_settings_trim_pasted_whitespace(self) -> None:
        from app.core.config import Settings

        sample = Settings(
            postgres_user="u",
            postgres_password="p",
            postgres_db="d",
            google_client_id="g",
            jwt_secret_key="j",
            s3_access_key=" key-id\n",
            s3_secret_key=" secret-key\r\n",
            s3_endpoint_url=" https://s3.example.test \n",
            s3_bucket_name=" bucket\n",
            s3_region=" region\r\n",
        )
        self.assertEqual(sample.s3_access_key, "key-id")
        self.assertEqual(sample.s3_secret_key.get_secret_value(), "secret-key")
        self.assertEqual(sample.s3_endpoint_url, "https://s3.example.test")
        self.assertEqual(sample.s3_bucket_name, "bucket")
        self.assertEqual(sample.s3_region, "region")

    def test_ai_settings_trim_pasted_whitespace(self) -> None:
        from app.core.config import Settings

        sample = Settings(
            postgres_user="u",
            postgres_password="p",
            postgres_db="d",
            google_client_id="g",
            jwt_secret_key="j",
            s3_access_key="a",
            s3_secret_key="s",
            ai_api_key=" gsk-example\r\n",
            ai_base_url=" https://api.groq.com/openai/v1 \n",
            ai_model=" openai/gpt-oss-120b\n",
        )
        self.assertEqual(
            sample.ai_api_key.get_secret_value(), "gsk-example"
        )
        self.assertEqual(
            sample.ai_base_url, "https://api.groq.com/openai/v1"
        )
        self.assertEqual(sample.ai_model, "openai/gpt-oss-120b")

    def test_database_check_handles_connection_errors(self) -> None:
        from app.services.health import check_database

        db = SimpleNamespace(
            execute=AsyncMock(side_effect=OSError("connection refused"))
        )
        database, queue = asyncio.run(check_database(db))
        self.assertEqual(database["status"], "error")
        self.assertEqual(queue["status"], "unavailable")

    def test_storage_client_uses_optional_ca_bundle(self) -> None:
        from app.services import storage_service

        with patch.object(storage_service.boto3, "client") as client:
            client.return_value = object()
            with patch.object(settings, "s3_ca_bundle", None):
                storage_service.get_s3_client()
            self.assertEqual(
                client.call_args.kwargs["verify"], True
            )
            with patch.object(
                settings, "s3_ca_bundle", "/etc/ssl/minio-ca.pem"
            ):
                storage_service.get_s3_client()
            self.assertEqual(
                client.call_args.kwargs["verify"],
                "/etc/ssl/minio-ca.pem",
            )

    def test_ensure_bucket_reraises_error_without_http_response(self) -> None:
        from app.services import storage_service

        class FakeStorageError(Exception):
            response = None

        client = SimpleNamespace(
            head_bucket=MagicMock(side_effect=FakeStorageError("boom"))
        )
        with patch.object(
            storage_service, "get_s3_client", return_value=client
        ):
            with self.assertRaises(FakeStorageError):
                storage_service.ensure_bucket_exists()

    def test_ensure_bucket_creates_missing_bucket(self) -> None:
        from app.services import storage_service

        not_found = ClientError(
            {"ResponseMetadata": {"HTTPStatusCode": 404}},
            "HeadBucket",
        )
        client = SimpleNamespace(
            head_bucket=MagicMock(side_effect=not_found),
            create_bucket=MagicMock(),
        )
        with patch.object(
            storage_service, "get_s3_client", return_value=client
        ):
            self.assertTrue(storage_service.ensure_bucket_exists())
        client.create_bucket.assert_called_once_with(
            Bucket=settings.s3_bucket_name
        )


class MetricsEndpointTests(unittest.TestCase):
    def tearDown(self) -> None:
        settings.metrics_token = None

    def test_metrics_endpoint_hidden_without_configuration(self) -> None:
        settings.metrics_token = None
        client = TestClient(app)
        response = client.get("/health/metrics")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error_code"], "not_found")

    def test_metrics_endpoint_requires_matching_token(self) -> None:
        settings.metrics_token = SecretStr("metrics-secret")
        client = TestClient(app)

        missing = client.get("/health/metrics")
        wrong = client.get(
            "/health/metrics",
            headers={"X-Metrics-Token": "wrong"},
        )
        valid = client.get(
            "/health/metrics",
            headers={"X-Metrics-Token": "metrics-secret"},
        )

        self.assertEqual(missing.status_code, 401)
        self.assertIn("WWW-Authenticate", missing.headers)
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(valid.status_code, 200)
        body = valid.json()
        self.assertIn("metrics", body)
        self.assertIn("worker", body)
        self.assertIn("requests_total", body["metrics"])


if __name__ == "__main__":
    unittest.main()
