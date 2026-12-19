# DocuFlow AI — Operations & security notes

## Environments

| Variable | Purpose |
| --- | --- |
| `POSTGRES_*` | PostgreSQL connection used by the API and docker compose |
| `JWT_SECRET_KEY` | Signs access tokens. Rotating it invalidates all access tokens |
| `GOOGLE_CLIENT_ID` | Google Identity client used to verify ID tokens |
| `FRONTEND_URL` | Base URL used in verification / password-reset emails |
| `CORS_ORIGINS` | Comma-separated browser origins allowed by the API |
| `S3_*` | MinIO / S3 bucket used for document storage |
| `SMTP_*` | Optional SMTP delivery. When `SMTP_HOST` is empty, emails are logged |
| `DOCUFLOW_PROXY_SECRET` | Shared secret required before trusting `X-Forwarded-For` / `X-Real-IP` |
| `TRUST_FORWARDED_HEADERS` | Set to `false` to ignore forwarded headers entirely |
| `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL` | Optional LLM answer generation (OpenAI-compatible; defaults to OpenRouter) |
| `EMBEDDING_PROVIDER`, `EMBEDDING_API_KEY`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `EMBEDDING_TIMEOUT_SECONDS` | Embedding provider for RAG (`hashed` local default, or `openai` compatible; falls back to `hashed` on failure) |
| `RAG_CHUNK_CHARS`, `RAG_CHUNK_OVERLAP_CHARS`, `RAG_MAX_CHUNKS_PER_DOCUMENT`, `RAG_MAX_SOURCES`, `RAG_VECTOR_MIN_SIMILARITY`, `RAG_MIN_SCORE` | Chunking and hybrid retrieval tuning |

`apps/web` needs `DOCUFLOW_API_URL` (backend base URL) and, in production, the
same `DOCUFLOW_PROXY_SECRET` so both proxies agree.

## Secrets checklist before production

1. Replace every `change_me_*` value in `.env` (never commit `.env`).
2. Rotate the PostgreSQL superuser password and the MinIO root credentials.
3. Generate `JWT_SECRET_KEY` and `DOCUFLOW_PROXY_SECRET` with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
4. Enable TLS for PostgreSQL and require SSL in the connection string.
5. Serve the app behind HTTPS; HSTS is enabled automatically in production.
6. Configure `SMTP_HOST` so verification and reset emails are delivered.

Status as of 2026-12-13 (local development environment):

- Items 1–3 are done and verified locally: PostgreSQL password rotated
  (`ALTER USER`), MinIO root password rotated without data loss, the API
  no longer uses MinIO root credentials — it authenticates as the
  dedicated `docuflow-api` user whose policy is limited to the documents
  bucket — and `JWT_SECRET_KEY` / `DOCUFLOW_PROXY_SECRET` were regenerated
  (the proxy secret is set identically in the root `.env` and
  `apps/web/.env.local`). Existing access tokens were invalidated by the
  JWT rotation; refresh sessions survive it.
- Item 4 is deferred to the production database: locally PostgreSQL only
  listens on `127.0.0.1` (compose port binding), so traffic never leaves
  the machine. Enable TLS at the managed database / deployment layer.
- Item 5 depends on the production domain and reverse proxy.
- Item 6 still uses Mailpit locally; set real `SMTP_*` values (with
  `SMTP_USE_TLS=true`) for the deployed environment, and set `AI_API_KEY`
  (see `.env.example`) only if LLM answers are wanted — without it the
  assistant uses extractive search.

## Google Sign-In

Authorize the exact frontend origins in Google Cloud Console
(`Authorized JavaScript origins`): `http://localhost:3000` in development and
the production domain. Without this, Google Identity returns an origin error
before the API is called.

Symptoms of a missing origin (browser console, on the sign-in page):

```
[GSI_LOGGER]: The given origin is not allowed for the given client ID.
```

Add every origin the app is opened from, without a path or trailing slash
(`http://localhost:3000`, `http://127.0.0.1:3000`, the production domain).
While the OAuth consent screen is in **Testing**, only listed test users can
sign in.

Opening `https://accounts.google.com/gsi/transform` manually shows
`405 Method Not Allowed`: that URL is an internal endpoint of the Google
widget (it only accepts background POSTs), never a page to visit. Pop-up tabs
pointing there are a side effect of a rejected origin.

### Existing password accounts

Google login never silently takes over a password account. When the Google
email already exists in DocuFlow, the API answers `409` and the user must:

1. sign in with the existing password,
2. open **Settings → Sign-in & security**,
3. use **Link Google** (`POST /api/v1/auth/google/link`) — the Google address
   must match the account email.

After linking, the Google button signs straight in.

The app's Content Security Policy (`apps/web/src/proxy.ts`) already allows
`https://accounts.google.com` and `https://*.gstatic.com` for `script-src` and
`frame-src`. If the Google button does not appear at all, check the browser
console for a CSP violation first.

## Email delivery in development

`compose.yaml` ships a [Mailpit](https://mailpit.axllent.org/) container that
catches every outgoing email:

```bash
docker compose up -d mailpit
```

```dotenv
SMTP_HOST=127.0.0.1
SMTP_PORT=1025
SMTP_FROM_EMAIL=no-reply@docuflow.ai
SMTP_USE_TLS=false
```

Open <http://localhost:8025> to read verification and password-reset emails and
follow their links. Without SMTP configured, the API only logs the message body
(with the link) to the backend console, so the login stays blocked by email
verification.

## Audit log

Security-relevant events are stored in `audit_events` (`event_type`,
`actor_user_id`, `target_user_id`, `organization_id`, `metadata_json`,
`created_at`). Covered events include registration, login success/failure,
lockout, email verification, password reset, logout, refresh-token reuse,
organization membership changes and document upload/download/delete/
reprocess/validation.

## Rate limiting and quotas

Abuse protection counters live in PostgreSQL (`rate_limit_counters`, one row
per bucket + key) because the app already depends on the database and does not
require Redis for correctness. Expired counters are purged at startup.

| Setting | Default | Protects |
| --- | --- | --- |
| `REGISTER_RATE_LIMIT_PER_HOUR` | 10 | registrations per client IP |
| `EMAIL_REQUEST_RATE_LIMIT_PER_15_MINUTES` | 3 | resend / forgot-password per email |
| `EMAIL_REQUEST_IP_RATE_LIMIT_PER_15_MINUTES` | 15 | resend / forgot-password per IP |
| `GOOGLE_LOGIN_RATE_LIMIT_PER_15_MINUTES` | 30 | Google ID-token exchanges per IP |
| `ASK_RATE_LIMIT_PER_HOUR` | 60 | assistant questions per user |
| `ASK_DAILY_QUOTA_PER_ORGANIZATION` | 500 | assistant questions per workspace per day |

A limit of `0` disables that counter. Exceeding a limit returns `429` with a
`Retry-After` header in seconds. The assistant applies both the per-user hourly
limit and the per-workspace daily quota before calling the answer service.
Login lockout (`LOGIN_MAX_ATTEMPTS`, `LOGIN_IP_MAX_ATTEMPTS`,
`LOGIN_LOCKOUT_MINUTES`) is separate and already applies to password logins.

## Request IDs, structured logs and error codes

Every API response carries an `X-Request-ID` header. A caller-supplied value
is echoed only when it matches `[A-Za-z0-9._:-]{1,128}`; otherwise the API
generates one. Each request writes one JSON log line (timestamp, level,
logger, message, request_id, method, path, status, duration_ms) to stdout.
Error responses include `detail` (unchanged shape), `error_code` (for
example `unauthorized`, `forbidden`, `not_found`, `validation_error`,
`conflict`, `rate_limited`, `internal_error`) and `request_id`. Unhandled
exceptions return a generic `500` body without internal details.

## Tests

- Unit/API tests: `python -m unittest discover -s tests` (137 tests).
- Integration tests: `python -m pytest -q tests_integration`. The conftest
  creates a temporary `docuflow_it_*` PostgreSQL database, applies Alembic
  migrations, runs async `httpx` requests through the ASGI app, and drops the
  database at session end. The suite covers the cross-tenant matrix, role
  enforcement, review locking and signed download redirects.

## Durable document processing

Uploads and reprocess requests enqueue a row in `processing_jobs` instead of
running extraction in a request background task. The API starts an in-process
asyncio worker (`app/workers/processing_worker.py`) with these settings:

| Setting | Default | Purpose |
| --- | --- | --- |
| `PROCESSING_WORKER_ENABLED` | true | start worker slots with the API |
| `PROCESSING_WORKER_CONCURRENCY` | 1 | documents processed in parallel |
| `PROCESSING_WORKER_POLL_SECONDS` | 2.0 | idle poll interval |
| `PROCESSING_JOB_MAX_ATTEMPTS` | 3 | attempts before a job fails |
| `PROCESSING_JOB_BACKOFF_SECONDS` | 30 | base for exponential backoff |

Jobs are claimed with `FOR UPDATE SKIP LOCKED`, so multiple API/worker
processes can share the queue safely. Stale `running` jobs (crashed process)
are returned to the queue at startup, and documents without an active job are
backfilled. `GET /api/v1/jobs?organization_id=...` exposes queue counts and
history; raw error details are only returned to owners/admins.

`processing_jobs` keeps a partial unique index on `(document_id)` for
`queued`/`running` rows, which prevents duplicate extraction of one document.

## Idempotent uploads and reprocess

`POST /api/v1/documents/upload` and
`POST /api/v1/documents/{id}/reprocess` honor an optional
`Idempotency-Key` header (1–200 characters from letters, digits, `.`, `_`,
`:` and `-`). Keys are stored in `idempotency_keys`, scoped by organization
and operation, and cascade-delete with their document.

- An upload replay with the same key returns the original document (`200`
  with `Idempotency-Replayed: true`) instead of storing a second copy.
- A reprocess replay with the same key returns the document state with the
  replay header; reusing a reprocess key on a different document returns
  `409`.
- Malformed keys return `400`. The Next.js BFF forwards the header for both
  routes.

## Human review workflow

Review state is independent from extraction status:

- `GET /api/v1/reviews/queue?organization_id=...` lists processed documents
  still `unvalidated` (oldest first) with pending/validated/rejected counts.
- `POST /api/v1/documents/{id}/validate` accepts `status`
  (`validated`/`rejected`/`unvalidated`), optional `note` and
  `expected_version`. Rejecting requires a non-empty reason (`422`).
  Approve/reject/unvalidate requires owner, admin, operator or reviewer.
- `PATCH /api/v1/documents/{id}/structured-data` edits fields with the same
  schema validation and optional `expected_version`.
- Every decision or field edit increments `documents.review_version` and
  appends to `review_events` (`action`, `field_name`, previous/new value,
  comment, actor, timestamp). A stale `expected_version` returns `409` so
  concurrent reviewers cannot overwrite each other. Reprocessing resets the
  decision, records a `reset` event and increments the version.
- `GET /api/v1/documents/{id}/review-events` returns the history. The
  documents panel exposes a review queue shortcut and a side-by-side review
  dialog with original text, editable fields, warnings, decision actions
  and history.

## Processing limits and timeouts

Extraction guards run in `document_processing.py` and fail cleanly with a
stored, presentable error instead of exhausting memory or worker slots:

- `PROCESSING_TIMEOUT_SECONDS` (default 120): download + extraction must
  finish within this budget. The in-process worker cannot kill a Python
  thread already running PyMuPDF/OCR; a timed-out attempt is marked failed
  and retried by the job rules. Page/pixel caps are the primary protection.
- `PDF_MAX_PAGES` (default 100): PDFs with more pages are rejected before
  any rendering.
- `PDF_PAGE_MAX_PIXELS` (default 25,000,000): before OCR-rendering a page at
  200 DPI, its pixel area must fit the cap (a 6000×6000 pt page is rejected
  without allocating the raster).
- `IMAGE_MAX_PIXELS` (default 20,000,000) and 16,000 px per dimension for
  JPEG/PNG uploads; EXIF orientation is applied before OCR.

Limit errors are safe to show to owners/admins; other roles still see the
generic masked error. Tests cover each guard and the timeout wrapper
(`tests/test_document_processing.py`).

## Document intelligence and review

Once extraction succeeds, the pipeline stores `document_type`, `language`,
`classification_confidence`, `structured_data`, `extraction_warnings` and
`field_metadata` (all JSONB except type/language/confidence). The default
analyzer is deterministic (keyword classification over the header + regex
extraction of number, dates, amounts, currency, VAT, vendor and customer), so
it works without an AI provider. Generic `other` documents skip business
field extraction. When `AI_API_KEY` is set, an OpenAI-compatible JSON pass
can refine the result; any provider error or schema-invalid output falls back
to the deterministic output. Pre-existing processed documents are backfilled
at startup.

Extraction output is validated against per-type Pydantic schemas
(`app/schemas/document_extraction.py`: invoice, purchase_order, quote,
receipt, contract, other, including line items and contract parties). Unknown
fields, unsupported currencies or invalid dates/amounts are rejected; nullable
fields are omitted rather than invented. Cross-field checks record warnings
without rewriting values: `subtotal + tax != total`, line-item sum mismatch,
date ordering (`issue_date` > `due_date`/`valid_until`, contract effective >
termination), missing currency and missing total (`extraction_warnings`).
`field_metadata` records each field's source (`rule`, `llm` or `human`) and a
confidence score; human edits are stamped `human` / `1.0`. When a field value
can be located in the extracted text, the pipeline adds a 1-based `page`
index and, for PDFs, a PyMuPDF `bbox` (`[x0, y0, x1, y1]` in points) to that
field's metadata. Provenance is best-effort: OCR and unlocatable values may
omit `page`/`bbox` and never fail processing.

Human review is independent from extraction status:

- `POST /api/v1/documents/{id}/validate` sets `validation_status`
  (`unvalidated` / `validated` / `rejected`).
- `PATCH /api/v1/documents/{id}/structured-data` validates and merges corrected
  fields (schema-invalid payloads return `422` with field locations) and can
  change `document_type`; warnings are recomputed after each edit.
- Both require owner/admin/operator/reviewer; viewers receive `403`.
- Every change is audited.

## Golden extraction fixtures

`apps/api/tests/fixtures/golden/` holds FR/EN/AR invoice, EN receipt and FR
contract text fixtures with `expected.json`. `tests/test_golden_extraction.py`
asserts classification, language and exact fields, and prints per-field
precision/recall. Extend the fixtures before changing extraction rules so
quality is measured rather than assumed. The deterministic extractor handles
French, English and Arabic labels (invoice number, vendor, customer, tax,
amounts, dates) and currency codes including `AED`/`SAR`/`MAD`.

## Database migrations

Additive migrations only. Current chain after `f45e7a982c96`:

```
30240ddd4838  add rate limit counters
514a42f5aeda  add processing jobs
2d4ef15c81b8  add document intelligence fields
6d6e488f2785  add extraction warnings and field metadata
d2bf42de2eb4  add idempotency keys
61bf3cf41fd5  add review events and version
8f3a1c7d9b2e  add document chunks for RAG hybrid retrieval
```

Run `alembic upgrade head` after pulling; `alembic check` must report no new
upgrade operations. Back up the database before upgrading a production
instance.

## RAG retrieval notes

- The `vector` extension must be available in PostgreSQL (the compose
  `pgvector/pgvector:0.8.7-pg17` image provides it); migration
  `8f3a1c7d9b2e` creates it if missing and adds `document_chunks` with a GIN
  index on `content_tsv` and an HNSW cosine index on `embedding`.
- `EMBEDDING_PROVIDER=hashed` (default) needs no network or key and keeps
  retrieval deterministic; switching to `openai` requires `EMBEDDING_API_KEY`
  and a provider whose output dimension matches `EMBEDDING_DIM`. Existing
  chunks are re-embedded on reprocess or by the backfill only when missing;
  vectors from a different provider/model are ignored by vector search while
  lexical search keeps working.
- Legacy processed documents without chunks are indexed by the startup
  backfill task (`backfill_document_chunks`) and remain answerable through the
  extractive fallback in the meantime.
- Prompt-injection detection and evaluation cases live in
  `apps/api/tests/test_rag.py`, `apps/api/tests_integration/test_rag_retrieval.py`
  and `apps/api/eval/rag_eval_cases.json`.

## Business analytics notes

- `GET /api/v1/analytics/overview?organization_id=...` is readable by every
  workspace member; `GET /api/v1/analytics/export` (CSV) is limited to
  owner/admin/operator/reviewer and records `analytics.exported` audit
  events. Both routes re-verify membership on every call.
- Aggregates are computed in PostgreSQL from `documents.structured_data` and
  related columns over `processed` documents; rejected invoices are excluded
  from invoice totals and due-date metrics. Amounts are grouped by currency
  and never converted or summed across currencies. Null/absent fields are
  reported as `null` (or omitted rows), never coerced to zero.
- Due-date buckets use the UTC date at request time (`as_of` in the
  response): `due_date <= as_of` is overdue, later dates are upcoming, and
  missing/invalid due dates are counted separately.
- CSV exports cap at 10,000 rows (`X-Export-Rows`, `X-Export-Truncated`),
  prefix cells starting with `=`, `+`, `-`, `@`, tab or carriage return with
  `'` to prevent spreadsheet formula injection, and are served as
  `text/csv; charset=utf-8` attachments with `Cache-Control: no-store`.
- Frontend calls go through the BFF routes `/api/analytics/overview` and
  `/api/analytics/export`; the dashboard Analytics tab shows the business
  analytics panel below the existing processing metrics. No migration is
  required for this feature; tests live in `apps/api/tests/test_analytics.py`
  and `apps/api/tests_integration/test_analytics.py`.

## Workspace switching

The active workspace is a client-side selection persisted by the dashboard;
every API call still sends an explicit `organization_id` and the backend
re-checks membership and role server-side. There is therefore no server-side
"current organization" state to drift between sessions.
