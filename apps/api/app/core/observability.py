"""Request correlation and structured JSON logging for the API."""

import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone


REQUEST_ID_HEADER = "X-Request-ID"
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

        for field in ("method", "path", "status", "duration_ms"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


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
