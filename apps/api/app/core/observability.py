"""Request correlation and structured JSON logging for the API."""

import contextvars
import json
import logging
import re
import sys
import traceback
from datetime import datetime, timezone
from urllib.request import Request as UrlRequest, urlopen

from app.core.config import settings


REQUEST_ID_HEADER = "X-Request-ID"
METRICS_TOKEN_HEADER = "X-Metrics-Token"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

request_id_context: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id",
    default=None,
)

request_logger = logging.getLogger("docuflow.request")


def normalize_request_id(value: str | None) -> str | None:
    """Accept only short, header-safe correlation ids from callers."""

    if not value:
        return None

    candidate = value.strip()

    if not _REQUEST_ID_PATTERN.fullmatch(candidate):
        return None

    return candidate


class JsonLogFormatter(logging.Formatter):
    """Render log records as single-line JSON with the request id."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = getattr(record, "request_id", None) or (
            request_id_context.get()
        )
        if request_id:
            payload["request_id"] = request_id

        for field in (
            "method",
            "path",
            "route",
            "status",
            "duration_ms",
            "event",
            "error_type",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def _post_error_webhook(url: str, payload: dict) -> None:
    request = UrlRequest(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=2):
            pass
    except Exception:
        request_logger.warning(
            "error report webhook delivery failed",
            extra={"event": "error_report_failed"},
        )


def report_exception(
    exc: BaseException,
    *,
    request_id: str,
    method: str,
    path: str,
    status_code: int,
    duration_ms: float,
) -> dict:
    """Log an unhandled exception and optionally POST it to a webhook.

    This is a self-hosted, Sentry-style error hook: the JSON payload carries
    the correlation id, route and exception type/message/stack, and is sent
    only when ``ERROR_REPORT_WEBHOOK_URL`` is configured.
    """

    error_type = type(exc).__name__
    stack = "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    )[:4000]
    webhook_payload = {
        "event": "error_report",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": "docuflow-api",
        "request_id": request_id,
        "method": method,
        "path": path,
        "status": status_code,
        "duration_ms": duration_ms,
        "error_type": error_type,
        "error_message": str(exc)[:500],
        "stack": stack,
    }

    request_logger.error(
        "request failed",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={
            "request_id": request_id,
            "method": method,
            "path": path,
            "status": status_code,
            "duration_ms": duration_ms,
            "event": "error_report",
            "error_type": error_type,
        },
    )

    webhook_url = settings.error_report_webhook_url

    if webhook_url:
        _post_error_webhook(webhook_url, webhook_payload)

    return webhook_payload


def configure_logging() -> None:
    """Attach one JSON stdout handler to the root logger (idempotent)."""

    root = logging.getLogger()

    for handler in root.handlers:
        if getattr(handler, "_docuflow_json", False):
            return

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    handler._docuflow_json = True  # type: ignore[attr-defined]

    root.addHandler(handler)
    root.setLevel(logging.INFO)
