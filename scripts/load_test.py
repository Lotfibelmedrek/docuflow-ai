#!/usr/bin/env python3
"""Small dependency-free load test for DocuFlow AI.

Scenarios (choose with --scenarios):
  health  GET /health
  stats   GET /api/v1/documents/stats?organization_id=...
  ask     POST /api/v1/documents/ask (extractive/LLM answer; counts against
          the assistant hourly/daily quotas)
  upload  POST /api/v1/documents/upload with --upload-file; uploaded documents
          are deleted again during cleanup unless --keep-uploads is set

Example:
  python scripts/load_test.py \
      --token "$TOKEN" --organization-id "$ORG" \
      --scenarios health,stats,ask \
      --requests 100 --ask-requests 20 --concurrency 8 \
      --upload-file fixture.pdf --output load-report.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Sample:
    scenario: str
    status: int | None
    latency_ms: float
    error: str | None = None
    document_id: str | None = None


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 60.0,
) -> tuple[int, bytes, dict[str, str]]:
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers=headers or {},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers or {})


def run_sample(
    scenario: str,
    *,
    base_url: str,
    token: str | None,
    organization_id: str,
    question: str,
    upload_payload: tuple[str, bytes, str] | None,
    timeout: float,
) -> Sample:
    started = time.perf_counter()
    try:
        if scenario == "health":
            status, _, _ = http_request(
                "GET", f"{base_url}/health", timeout=timeout
            )
            body: bytes = b""
        elif scenario == "stats":
            status, body, _ = http_request(
                "GET",
                f"{base_url}/api/v1/documents/stats"
                f"?organization_id={organization_id}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=timeout,
            )
        elif scenario == "ask":
            payload = json.dumps(
                {
                    "organization_id": organization_id,
                    "question": question,
                }
            ).encode("utf-8")
            status, body, _ = http_request(
                "POST",
                f"{base_url}/api/v1/documents/ask",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                body=payload,
                timeout=timeout,
            )
        elif scenario == "upload":
            if upload_payload is None:
                raise ValueError("upload scenario requires --upload-file")
            filename, content, content_type = upload_payload
            boundary = f"----docuflow-load-{uuid.uuid4().hex}"
            parts = [
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="organization_id"'
                f"\r\n\r\n{organization_id}\r\n".encode(),
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n".encode(),
                content,
                f"\r\n--{boundary}--\r\n".encode(),
            ]
            status, body, _ = http_request(
                "POST",
                f"{base_url}/api/v1/documents/upload",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Idempotency-Key": f"load-{uuid.uuid4().hex}",
                },
                body=b"".join(parts),
                timeout=timeout,
            )
        else:
            raise ValueError(f"Unknown scenario: {scenario}")
    except Exception as exc:  # noqa: BLE001 - report all failures
        return Sample(
            scenario=scenario,
            status=None,
            latency_ms=(time.perf_counter() - started) * 1000,
            error=f"{type(exc).__name__}: {exc}",
        )

    elapsed_ms = (time.perf_counter() - started) * 1000
    expected = (201,) if scenario == "upload" else (200,)
    document_id = None
    if scenario == "upload" and status == 201:
        try:
            document_id = json.loads(body).get("id")
        except Exception:  # noqa: BLE001
            document_id = None
    error = None
    if status not in expected:
        snippet = body.decode("utf-8", errors="replace")[:200]
        error = f"HTTP {status}: {snippet}"
    return Sample(
        scenario=scenario,
        status=status,
        latency_ms=elapsed_ms,
        error=error,
        document_id=document_id,
    )


def percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    rank = max(1, round(fraction * len(sorted_values)))
    return sorted_values[min(rank - 1, len(sorted_values) - 1)]


def decode_upload(path: Path) -> tuple[str, bytes, str]:
    content = path.read_bytes()
    suffix = path.suffix.lower()
    content_type = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(suffix)
    if content_type is None:
        raise ValueError("--upload-file must be a PDF, JPEG or PNG")
    return path.name, content, content_type


def summarize(samples: list[Sample]) -> dict:
    latencies = sorted(sample.latency_ms for sample in samples)
    status_counts: dict[str, int] = {}
    errors = [sample.error for sample in samples if sample.error]
    for sample in samples:
        key = str(sample.status) if sample.status is not None else "error"
        status_counts[key] = status_counts.get(key, 0) + 1
    return {
        "requests": len(samples),
        "errors": len(errors),
        "error_rate": round(len(errors) / len(samples), 4)
        if samples
        else 0.0,
        "status_counts": status_counts,
        "avg_ms": round(statistics.fmean(latencies), 2)
        if latencies
        else 0.0,
        "p50_ms": round(percentile(latencies, 0.50), 2),
        "p95_ms": round(percentile(latencies, 0.95), 2),
        "p99_ms": round(percentile(latencies, 0.99), 2),
        "max_ms": round(max(latencies), 2) if latencies else 0.0,
        "sample_errors": errors[:3],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default=None)
    parser.add_argument(
        "--session-file",
        default=None,
        help="JSON file with an access token under key 'access'",
    )
    parser.add_argument("--organization-id", default=None)
    parser.add_argument(
        "--scenarios",
        default="health,stats,ask",
        help="Comma-separated: health,stats,ask,upload",
    )
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--ask-requests", type=int, default=10)
    parser.add_argument("--upload-requests", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--question", default="What are the invoice totals?")
    parser.add_argument("--upload-file", default=None)
    parser.add_argument("--keep-uploads", action="store_true")
    parser.add_argument("--cleanup-wait-seconds", type=float, default=30.0)
    parser.add_argument(
        "--max-error-rate", type=float, default=0.01
    )
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)

    token = args.token
    if token is None and args.session_file:
        session = json.loads(
            Path(args.session_file).read_text(encoding="utf-8")
        )
        token = session.get("access")
    scenarios = [item.strip() for item in args.scenarios.split(",") if item.strip()]
    if any(item in ("stats", "ask", "upload") for item in scenarios):
        if not token:
            parser.error("--token or --session-file is required")
        if not args.organization_id:
            parser.error("--organization-id is required")

    upload_payload = None
    if "upload" in scenarios:
        if not args.upload_file:
            parser.error("--upload-file is required for the upload scenario")
        upload_payload = decode_upload(Path(args.upload_file))

    base_url = args.base_url.rstrip("/")
    report: dict[str, dict] = {}
    uploaded_ids: list[str] = []
    started_at = time.time()

    for scenario in scenarios:
        count = args.requests
        if scenario == "ask":
            count = args.ask_requests
        elif scenario == "upload":
            count = args.upload_requests
        if count <= 0:
            continue
        print(f"Running {scenario}: {count} requests, concurrency {args.concurrency}")
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
            futures = [
                pool.submit(
                    run_sample,
                    scenario,
                    base_url=base_url,
                    token=token,
                    organization_id=args.organization_id or "",
                    question=args.question,
                    upload_payload=upload_payload,
                    timeout=args.timeout,
                )
                for _ in range(count)
            ]
            samples = [future.result() for future in futures]
        elapsed = time.perf_counter() - started
        summary = summarize(samples)
        summary["wall_seconds"] = round(elapsed, 2)
        summary["requests_per_second"] = round(
            count / elapsed, 2
        ) if elapsed > 0 else 0.0
        report[scenario] = summary
        for sample in samples:
            if sample.document_id:
                uploaded_ids.append(sample.document_id)
        print(
            f"  {scenario}: {count} req in {elapsed:.2f}s "
            f"({summary['requests_per_second']} req/s) "
            f"p50={summary['p50_ms']}ms p95={summary['p95_ms']}ms "
            f"p99={summary['p99_ms']}ms errors={summary['errors']}"
        )
        for error in summary["sample_errors"]:
            print(f"    sample error: {error}")

    if uploaded_ids and not args.keep_uploads and token:
        headers = {"Authorization": f"Bearer {token}"}
        cleanup_deadline = time.time() + args.cleanup_wait_seconds
        pending = list(uploaded_ids)
        while pending and time.time() < cleanup_deadline:
            still_pending = []
            for document_id in pending:
                status, body, _ = http_request(
                    "GET",
                    f"{base_url}/api/v1/documents/{document_id}"
                    f"?organization_id={args.organization_id}",
                    headers=headers,
                    timeout=args.timeout,
                )
                document_status = None
                if status == 200:
                    try:
                        document_status = json.loads(body).get("status")
                    except Exception:  # noqa: BLE001
                        document_status = None
                if status == 404 or document_status in ("processed", "failed"):
                    continue
                still_pending.append(document_id)
            pending = still_pending
            if pending:
                time.sleep(0.25)
        print(f"Cleaning up {len(uploaded_ids)} uploaded documents ...")
        deleted = 0
        failed = 0
        for document_id in uploaded_ids:
            status, body, _ = http_request(
                "DELETE",
                f"{base_url}/api/v1/documents/{document_id}"
                f"?organization_id={args.organization_id}",
                headers=headers,
                timeout=args.timeout,
            )
            if status == 200:
                deleted += 1
            else:
                failed += 1
                print(
                    f"  cleanup failed for {document_id}: HTTP {status} "
                    f"{body.decode('utf-8', errors='replace')[:120]}"
                )
        print(f"  deleted={deleted} failed={failed}")

    result = {
        "base_url": base_url,
        "started_at_utc": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_at)
        ),
        "concurrency": args.concurrency,
        "scenarios": report,
    }
    if args.output:
        Path(args.output).write_text(
            json.dumps(result, indent=2),
            encoding="utf-8",
        )

    failed_scenarios = [
        name
        for name, summary in report.items()
        if summary["error_rate"] > args.max_error_rate
    ]
    if failed_scenarios:
        print(
            "Load test FAILED: error rate above "
            f"{args.max_error_rate}: {', '.join(failed_scenarios)}",
            file=sys.stderr,
        )
        return 1
    print("Load test PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
