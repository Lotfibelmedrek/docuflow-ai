# DocuFlow AI Architecture

## Components

| Component | Responsibility |
| --- | --- |
| `apps/web` (Next.js 16) | App router UI, session cookies, BFF route handlers that attach `Authorization` and forward to the API, CSP/security headers |
| `apps/api` (FastAPI) | Auth, organization membership and RBAC, documents, jobs, review workflow, analytics endpoints |
| Processing worker (in-process asyncio) | Claims `processing_jobs` with `FOR UPDATE SKIP LOCKED`, extracts text/OCR, enforces limits and timeouts, retries with backoff |
| PostgreSQL (+ pgvector) | Durable state: identity, documents, idempotency keys, jobs, audit, review events, rate-limit counters |
| MinIO / S3 | Private document objects; presigned download URLs; API uses a scoped bucket user |
| Mailpit / SMTP | Verification and password-reset email delivery |

## Request flow

1. Browser calls same-origin `/api/...` BFF routes only. BFF validates origin,
   forwards cookies/tokens as `Authorization` and, when present,
   `Idempotency-Key`.
2. FastAPI resolves the session, verifies organization membership and role.
3. Responses carry `X-Request-ID` (echoing a safe caller value or generating
   one); every request is logged as one JSON line with request id, method,
   path, status and duration. Error responses contain `detail`, `error_code`
   and `request_id` while keeping `detail` backwards compatible.
4. Rate limits and the per-organization daily assistant quota use fixed-window
   counters in `rate_limit_counters` and return `429` with `Retry-After`.

## Data model (high level)

- Identity: `users`, `organizations`, `memberships`, `auth_sessions`,
  `auth_tokens`, `oauth_accounts`, `login_attempts`.
- Documents: `documents` (status, classification, validated `structured_data`,
  `extraction_warnings`, `field_metadata`, `review_version`, review fields),
  `processing_jobs`, `idempotency_keys`, `review_events`, `audit_events`.
- Protection: `rate_limit_counters`.
- Schema changes are additive Alembic migrations only.

## Extraction and review

1. Upload validates type/size/magic bytes, stores privately, enqueues a job.
2. Worker extracts text (PyMuPDF native text, OCR fallback with page/image
   pixel guards and timeout), detects language, classifies by type,
   extracts fields and validates them against per-type Pydantic schemas.
   Warnings record inconsistencies; `field_metadata` records provenance.
3. Reviewers see a queue of processed unvalidated documents, edit fields via
   `PATCH /documents/{id}/structured-data`, approve/reject/reopen with a note,
   and inspect `review_events`. Optimistic locking via `expected_version`
   returns `409` on stale writes. Reprocessing resets the review decision and
   logs a `reset` event.

## Security boundaries

- Tokens stay in `HttpOnly` cookies; the API never trusts client-supplied
  organization ids without a membership check.
- Private storage only; download responses use injection-safe
  `Content-Disposition`.
- Internal extraction/processing errors are masked for non-admin roles.
- CORS is restricted to configured origins; security headers are applied to
  all API responses.
- CI runs compile checks, migrations, unit tests, type check, lint, build,
  dependency audit, ruff and a tracked-file secret scan.
