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
  `document_chunks` (page-aware chunks, computed `content_tsv`, pgvector
  embeddings with provider/model tags), `processing_jobs`, `idempotency_keys`,
  `review_events`, `audit_events`.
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

## RAG assistant

1. When a document finishes processing, its pages are split into overlapping
   chunks (`rag_chunk_chars` / `rag_chunk_overlap_chars`, capped by
   `rag_max_chunks_per_document`) and stored in `document_chunks` with page
   numbers. Reprocessing re-indexes idempotently; a startup backfill indexes
   legacy processed documents.
2. Embeddings come from a provider abstraction (`EMBEDDING_PROVIDER`):
   `hashed` (default, deterministic local feature hashing, no network or key)
   or an OpenAI-compatible `/embeddings` endpoint. Provider failures fall back
   to `hashed` and the batch is flagged degraded. Only vectors from the same
   provider/model are compared.
3. `POST /api/v1/documents/ask` runs hybrid retrieval: PostgreSQL `tsvector`
   lexical rank plus pgvector cosine similarity over `document_chunks`,
   always filtered by `organization_id` and `Document.status = processed`.
   Scores are fused, capped per document, and legacy documents without chunks
   fall back to extractive passage search.
4. Sources carry document, excerpt, page and chunk index; extraction-based
   answers cite `[filename, p. N]`. Without `AI_API_KEY` (or on provider
   failure) the assistant returns extractive passages; the question is refused
   when evidence is insufficient.
5. Excerpts are treated as untrusted data: markup/control characters are
   neutralized, detected prompt-injection passages are never sent to the LLM,
   and if all sources are blocked the assistant returns a refusal with
   `warnings: ["prompt_injection_blocked"]`. The evaluation set
   (`apps/api/eval/rag_eval_cases.json`) runs in CI via integration tests.

## Business analytics

1. `GET /api/v1/analytics/overview?organization_id=...` returns SQL-computed
   metrics over persisted, schema-validated document fields for any member:
   invoice totals grouped by month/currency (amounts are never summed across
   currencies), supplier distribution per vendor/currency, due-date buckets
   (overdue / upcoming / without due date, rejected invoices excluded) with
   the most overdue documents, classification and per-field confidence
   averages by type, review workload (pending/validated/rejected, oldest
   pending age, last 7 days actions, decisions by reviewer) and extraction
   success by document type. Missing values stay `null` and an empty
   workspace returns explicit empty structures with `has_data: false`.
2. `GET /api/v1/analytics/export?organization_id=...&document_type=...`
   exports extracted document rows as CSV (`text/csv` attachment, up to
   10,000 rows with `X-Export-Rows`/`X-Export-Truncated`). It requires
   owner/admin/operator/reviewer roles (viewers receive `403`), rejects
   unknown type filters with `400`, neutralizes spreadsheet formula prefixes
   in text cells, sets `Cache-Control: no-store` and records an
   `analytics.exported` audit event (actor, org, filter, row count, IP).
3. Next.js BFF routes `/api/analytics/overview` and `/api/analytics/export`
   keep the CSP same-origin contract; `forwardBackendText` refreshes expired
   sessions once and preserves CSV headers. `components/analytics` renders
   the business analytics section in the existing Analytics tab with tables,
   KPI cards, export control and empty/error states.

## Operations and production topology

- **Probes:** `/health/live` is a pure process check; `/health/ready` aggregates
  PostgreSQL (`SELECT 1` + queue counts by job status), object storage
  (bucket probe), worker state (`active_tasks > 0` when enabled) and optional
  Redis (`REDIS_URL`), returning `200` or `503` with check details. Legacy
  `/health` and diagnostics `/health/database` / `/health/google` remain.
- **Observability:** JSON request logs with `X-Request-ID`, error responses
  with `error_code` + `request_id`, token-gated `/health/metrics`
  (`X-Metrics-Token`) with in-process latency/error/route counters, optional
  Sentry-style error webhook (`ERROR_REPORT_WEBHOOK_URL`) for unhandled 5xx
  exceptions, and worker health fields on `worker_health()`.
- **Backups:** `scripts/backup.py` dumps PostgreSQL, mirrors MinIO objects,
  writes checksummed manifests, supports `restore-drill` (throw-away database
  verification) and `restore-objects`. See `docs/OPERATIONS.md`.
- **Production containers:** multi-stage Dockerfiles produce non-root images
  (API uid 999, web uid 1001) with OS updates and no pip/npm in runtime stages.
  `compose.prod.yaml` runs PostgreSQL, Silo/MinIO, one-shot `migrate` (owner
  role), `api` (least-privilege `docuflow_app` role), `web` and Caddy TLS
  ingress; only ports 80/443 are published, capabilities are dropped and
  `no-new-privileges` is set. `scripts/provision_db_roles.sql` provisions the
  runtime role; `POSTGRES_SSL_MODE`/`POSTGRES_SSL_CA_FILE` and `S3_CA_BUNDLE`
  enable TLS to database and object storage.
- **CI:** backend secret scan, `pip-audit`, ruff, migration
  up/check/down/up, compile, unit + integration tests; frontend npm audit,
  `tsc`, lint, build; container builds with Trivy HIGH/CRITICAL scans; and
  `compose.prod.yaml` config validation.
- **Known gaps:** see `docs/security/SECURITY_REVIEW.md` (RLS, malware
  scanning, storage SSE/lifecycle, alerting/log retention, external backup
  scheduling, frontend unit/E2E suites).

## Security boundaries

- Tokens stay in `HttpOnly` cookies; the API never trusts client-supplied
  organization ids without a membership check.
- Private storage only; download responses use injection-safe
  `Content-Disposition`.
- Internal extraction/processing errors are masked for non-admin roles.
- CORS is restricted to configured origins; security headers are applied to
  all API responses.
- Production images run non-root with dropped capabilities; only the TLS
  reverse proxy publishes ports; `/health/metrics` and the error webhook are
  opt-in and token/URL gated.
- CI runs compile checks, migrations, unit and integration tests, type check,
  lint, build, dependency audits, container vulnerability scans and a
  tracked-file secret scan.
