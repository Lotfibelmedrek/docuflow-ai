"""In-process request metrics for operational visibility.

The registry is intentionally dependency-free: low-cardinality counters and
latency buckets exposed by the token-protected ``/health/metrics`` endpoint.
For multi-instance deployments, scrape each instance or forward logs to the
chosen observability backend.
"""

import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

LATENCY_BUCKETS_MS = (
    5,
    10,
    25,
    50,
    100,
    250,
    500,
    1000,
    2500,
    5000,
    10000,
)

PROCESS_STARTED_AT = datetime.now(timezone.utc)
PROCESS_STARTED_MONOTONIC = time.monotonic()


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._total_requests = 0
        self._responses_4xx = 0
        self._responses_5xx = 0
        self._duration_sum_ms = 0.0
        self._duration_max_ms = 0.0
        self._bucket_counts = {bucket: 0 for bucket in LATENCY_BUCKETS_MS}
        self._routes: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "requests": 0,
                "errors_5xx": 0,
                "duration_sum_ms": 0.0,
                "duration_max_ms": 0.0,
            }
        )

    def observe(
        self,
        *,
        method: str,
        route: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        duration = max(0.0, float(duration_ms))

        with self._lock:
            self._total_requests += 1
            self._duration_sum_ms += duration
            self._duration_max_ms = max(self._duration_max_ms, duration)

            if status_code >= 500:
                self._responses_5xx += 1
            elif status_code >= 400:
                self._responses_4xx += 1

            for bucket in LATENCY_BUCKETS_MS:
                if duration <= bucket:
                    self._bucket_counts[bucket] += 1

            key = f"{method.upper()} {route}"
            entry = self._routes[key]
            entry["requests"] += 1
            entry["duration_sum_ms"] += duration
            entry["duration_max_ms"] = max(
                entry["duration_max_ms"], duration
            )

            if status_code >= 500:
                entry["errors_5xx"] += 1

    def reset(self) -> None:
        with self._lock:
            self._total_requests = 0
            self._responses_4xx = 0
            self._responses_5xx = 0
            self._duration_sum_ms = 0.0
            self._duration_max_ms = 0.0
            self._bucket_counts = {
                bucket: 0 for bucket in LATENCY_BUCKETS_MS
            }
            self._routes.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self._total_requests
            daily_routes = []

            for key, entry in sorted(self._routes.items()):
                requests = entry["requests"]
                daily_routes.append(
                    {
                        "route": key,
                        "requests": requests,
                        "errors_5xx": entry["errors_5xx"],
                        "avg_duration_ms": round(
                            entry["duration_sum_ms"] / requests, 2
                        )
                        if requests
                        else 0.0,
                        "max_duration_ms": round(
                            entry["duration_max_ms"], 2
                        ),
                    }
                )

            return {
                "started_at": PROCESS_STARTED_AT.isoformat(),
                "uptime_seconds": round(
                    time.monotonic() - PROCESS_STARTED_MONOTONIC, 1
                ),
                "requests_total": total,
                "requests_4xx_total": self._responses_4xx,
                "requests_5xx_total": self._responses_5xx,
                "avg_duration_ms": round(
                    self._duration_sum_ms / total, 2
                )
                if total
                else 0.0,
                "max_duration_ms": round(self._duration_max_ms, 2),
                "latency_buckets_cumulative": {
                    str(bucket): self._bucket_counts[bucket]
                    for bucket in LATENCY_BUCKETS_MS
                },
                "routes": daily_routes,
            }


request_metrics = MetricsRegistry()
