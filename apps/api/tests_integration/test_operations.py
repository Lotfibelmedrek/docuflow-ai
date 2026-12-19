from unittest.mock import patch

from pydantic import SecretStr

from app.core.config import settings


async def test_liveness_and_readiness_with_live_dependencies(client):
    live = await client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"
    assert live.headers["X-Request-ID"]

    with (
        patch(
            "app.services.health.worker_health",
            return_value={"enabled": True, "active_tasks": 1},
        ),
        patch.object(settings, "redis_url", None),
    ):
        ready = await client.get("/health/ready")

    assert ready.status_code == 200
    payload = ready.json()
    assert payload["status"] == "ready"
    assert payload["checks"]["database"]["status"] == "ok"
    assert payload["checks"]["storage"]["status"] == "ok"
    assert payload["checks"]["redis"]["status"] == "disabled"
    assert payload["checks"]["worker"]["status"] == "ok"
    assert payload["queue"]["status"] == "ok"
    assert set(payload["queue"]) >= {
        "queued",
        "running",
        "succeeded",
        "failed",
    }


async def test_readiness_reports_worker_error_without_active_tasks(client):
    with (
        patch(
            "app.services.health.worker_health",
            return_value={"enabled": True, "active_tasks": 0},
        ),
        patch.object(settings, "redis_url", None),
    ):
        response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["worker"]["status"] == "error"


async def test_metrics_endpoint_requires_configured_token(client):
    original = settings.metrics_token
    try:
        settings.metrics_token = None
        hidden = await client.get("/health/metrics")
        assert hidden.status_code == 404

        settings.metrics_token = SecretStr("integration-metrics-token")
        unauthorized = await client.get("/health/metrics")
        assert unauthorized.status_code == 401

        metrics = await client.get(
            "/health/metrics",
            headers={"X-Metrics-Token": "integration-metrics-token"},
        )
        assert metrics.status_code == 200
        body = metrics.json()
        assert "requests_total" in body["metrics"]
        assert "routes" in body["metrics"]
        assert "active_tasks" in body["worker"]
    finally:
        settings.metrics_token = original
