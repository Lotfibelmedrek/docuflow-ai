# DocuFlow AI — Phase 8 security review

Date: 2026-12-19
Scope: repository state for Phase 8 (production readiness). Review against the
engineering roadmap threat model (auth, multi-tenancy, uploads, secrets,
headers/CSP, TLS, DB privileges, images/CI) and the new operations surface.

## Summary

No critical or high-severity issues were found in the reviewed code and
configuration. All organization-scoped routes re-check membership server-side
and the integration suite includes a cross-tenant matrix. Images build
non-root with dropped capabilities, dependency audits and tracked-file secret
scan are clean, and both images scan with zero HIGH/CRITICAL vulnerabilities
(Trivy `--ignore-unfixed`, 2026-12-19).

Items that remain open are tracked in the table below; several depend on
production credentials, DNS or infrastructure not available locally.

## Verified controls

### Authentication and sessions

- Short-lived JWT access tokens (30 min default) signed with
  `JWT_SECRET_KEY`, with refresh-token rotation, reuse detection/grace window,
  and server-side session revocation (`logout`, `logout-all`, session list).
- Browser tokens stay in `HttpOnly` cookies set by Next.js BFF routes; API
  `Authorization` headers are added server-side. The API never accepts tokens
  from query strings.
- Password hashing (Argon2 via passlib/argon2-cffi), email verification gate
  (`REQUIRE_EMAIL_VERIFICATION=true`), single-use hashed verification/reset
  tokens, password reset revoking sessions, login lockout (user + IP) and
  PostgreSQL-backed rate limits on registration, Google login, email requests
  and assistant questions.
- Google Sign-In verifies the GIS ID token against the configured client ID
  on the backend; existing password accounts are never silently linked
  (`409`, explicit link flow requires an authenticated session with a matching
  email).
- Unhandled exceptions return a generic `500` with `error_code` and
  `request_id`; extraction/provider errors remain masked for non-admin roles.

### Multi-tenancy and authorization

- Every org-scoped route requires authentication and resolves membership from
  `organization_id` + user id; roles are enforced server-side via shared
  helpers (`require_membership_role`, owner/admin protections).
- Integration tests (`apps/api/tests_integration`) run a cross-tenant matrix
  covering org-scoped document, job, review, analytics, ask and organization
  endpoints: non-members and other-org members receive `403`/`404` as
  designed, and viewer read-only checks cover mutating endpoints.
- Analytics aggregates and CSV exports filter by `organization_id` in SQL;
  CSV cells are neutralized against spreadsheet formula injection and exports
  are audited in the same transaction.
- Assistant retrieval filters chunks by both chunk and document
  `organization_id` and processed status; excerpts are treated as untrusted
  input with prompt-injection detection/sanitization and extraction/LLM
  fallbacks.
- No PostgreSQL RLS is enabled (deferred defense-in-depth; see residual risks).

### Uploads, storage and extraction safety

- Uploads accept only PDF, JPEG and PNG; MIME/extension allow-list (15 MB cap),
  non-empty check and magic-byte signature validation.
- Uploaded files are stored privately in MinIO/S3 under generated keys;
  downloads use short-lived signed URLs and injection-safe
  `Content-Disposition`. Deleting a document removes its stored object.
- Extraction safety guards: `PROCESSING_TIMEOUT_SECONDS=120`, `PDF_MAX_PAGES=100`,
  per-page/rendered pixel ceilings (`PDF_PAGE_MAX_PIXELS`,
  `IMAGE_MAX_PIXELS`), and per-type Pydantic schema validation of all extracted
  fields. Legacy cleanup removes failed-upload artifacts via existing paths.
- Idempotency keys are scoped by organization/operation and validated against
  a strict character/length pattern.

### Secrets and configuration

- No real secrets are tracked: `scripts/scan_secrets.py` reports clean and
  `.env*` files are gitignored (only `.env.example` is tracked).
- `.dockerignore` files exclude `.env`, `.env.*`, tests, caches and backups
  from API/web build contexts.
- `compose.prod.yaml` uses `${VAR:?error}` for required secrets; no default
  database/JWT/MinIO credentials are baked into images. The web image receives
  `NEXT_PUBLIC_GOOGLE_CLIENT_ID` as a required build arg (Next.js inlines
  `NEXT_PUBLIC_*` at build time) and as a runtime env var for the server-side
  Google diagnostic; it must equal the API's `GOOGLE_CLIENT_ID`.
- `/health/metrics` is hidden (`404`) unless `METRICS_TOKEN` is configured and
  requires a constant-time comparison with `X-Metrics-Token` (`401` otherwise).
- Error-report webhooks omit request bodies, query strings, cookies and
  headers; logs emit structured JSON without tokens/passwords.
- `compose.prod.yaml` config validated with
  `docker compose config --quiet`; Caddyfile validated with
  `caddy validate` (`caddy:2.10-alpine`).

### Headers, CSP and browser boundary

- API responses set `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: strict-origin-when-cross-origin`, HSTS,
  `Content-Security-Policy: default-src 'none'` and `Cache-Control: no-store`.
- Next.js `proxy.ts` applies CSP (`default-src 'self'`, explicit Google
  Identity origins, `frame-ancestors 'self'`, `object-src 'none'`,
  `base-uri`/`form-action 'self'`, `upgrade-insecure-requests` in production),
  `Permissions-Policy`, HSTS in production and `no-store` on `/api/*`.
- Browser calls only same-origin BFF routes; CSP `connect-src` does not allow
  the API origin. CORS on the API is restricted to configured origins.
- Client IP trust for rate limits/audit requires the shared
  `DOCUFLOW_PROXY_SECRET` and a loopback/private peer; Caddy forwards
  `X-Real-IP`.

### TLS, database privileges and containers

- Public ingress in `compose.prod.yaml` is Caddy with automatic ACME TLS; only
  ports 80/443 are published. API/web publish no host ports.
- PostgreSQL TLS is supported via `POSTGRES_SSL_MODE` (`disable`, `require`,
  `verify-ca`, `verify-full`) and optional `POSTGRES_SSL_CA_FILE`. Verified
  against a TLS-enabled PostgreSQL 17 container: both `require` and
  `verify-full` established SSL sessions (`pg_stat_ssl.ssl = true`).
- MinIO/S3 TLS with a private CA is supported via `S3_CA_BUNDLE` (passed to
  boto3 `verify`).
- `scripts/provision_db_roles.sql` creates/runs the runtime role
  `docuflow_app` without superuser/createdb/createrole/replication/bypassrls
  and without `CREATE` on `public`; only DML + sequence usage are granted
  (including default privileges for future tables). Verified locally: reads
  succeeded, `CREATE TABLE` was denied by schema permissions. Migrations use a
  separate owner role in compose.
- `scripts/provision_minio.py` provisions the documents bucket and the
  dedicated API user idempotently. Its policy is scoped to the bucket
  (`ListBucket`/`GetBucketLocation` plus object get/put/delete/multipart);
  it refuses to reuse MinIO root credentials as the API user and updates
  existing users on rerun. Verified locally against a throw-away bucket/user:
  allowed operations succeeded and bucket creation/other-bucket access were
  denied.
- `scripts/backup.py` resolves the PostgreSQL container from `--pg-container`,
  `PG_CONTAINER`, or the single running compose `db` container (supports both
  local `docuflow-postgres` and production `docuflow-prod-db-1`), reads the
  split owner credentials in production and passes `S3_CA_BUNDLE` to boto3.
  When the S3 endpoint is unreachable from the host (production compose
  publishes no MinIO port), it mirrors/restores objects with `mc` inside the
  auto-detected compose `minio` container; both modes were verified locally
  including restore into a throw-away bucket.
- API (uid 999) and web (uid 1001) images run as non-root, drop `ALL`
  capabilities and set `no-new-privileges`; Dockerfiles remove pip/npm from
  runtime stages and apply OS security updates. Smoke-tested containers
  reported the expected non-root identity and served `/health/live` and `/`
  respectively.
- Image vulnerability scan: Trivy (`HIGH,CRITICAL`, `--ignore-unfixed`)
  reported 0 findings for both `docuflow-api` and `docuflow-web` test images
  after upgrades/cleanup. `pip-audit -r requirements.txt` and
  `npm audit --omit=dev --audit-level=high` reported 0 known vulnerabilities.
  CI runs both scans (`.github/workflows/ci.yml`).

### Availability and recovery

- Liveness is dependency-free; readiness (`/health/ready`) returns `503` JSON
  (`not_ready`) with per-dependency details instead of `500` on DB/storage/
  worker/Redis failures.
- Backups: `scripts/backup.py` dumps PostgreSQL, mirrors objects and writes a
  manifest with checksums; `restore-drill` restores into a throw-away database
  and verifies table counts and Alembic revision. The drill was executed
  successfully on 2026-12-19 (11 tables, revision `8f3a1c7d9b2e`, 3 objects,
  both boto3 and MinIO-container object modes exercised locally).
- Migration chain verified `upgrade head -> downgrade base -> upgrade head`
  and `alembic check` against an ephemeral database; CI repeats this sequence.

## Residual risks and follow-ups

| Item | Severity | Status / mitigation |
| --- | --- | --- |
| No MFA and no lockout notification email (roadmap S-12) | Low | Backlog; lockout/rate limits and audit log exist |
| No CSP report-uri/report-to endpoint (S-15) | Low | Deferred; CSP is enforced without reporting |
| No PostgreSQL RLS | Medium (defense-in-depth) | Service-layer checks + cross-tenant test matrix are the current control; RLS would need a request-scoped DB role and is deferred pending approval |
| No malware scanning (ClamAV decision D-6) | Medium | Pending approval; upload type/size/magic validation and extraction sandboxing limits are in place |
| Object storage SSE / lifecycle retention policy | Medium | Not configured in `compose.prod.yaml`; enable MinIO/S3 encryption and lifecycle at deployment |
| Alerting rules and log retention | Medium | Metrics endpoint and error webhook are hooks only; wire them to the chosen monitoring/log backend in production |
| Backups require an external scheduler and off-host encrypted copy | Medium | Script + drill verified; production schedule/storage must be configured operationally |
| Database TLS disabled by default in compose | Medium | Set `POSTGRES_SSL_MODE` + CA mount in production; code path verified locally |
| Caddy ACME/TLS and real SMTP/OpenRouter not exercised locally | Operational | Requires production DNS/ports and real credentials; config validated, stack tests deferred |
| Frontend unit/E2E tests (Playwright/Vitest) | Quality | Not yet implemented; existing live E2E checks were run manually in earlier phases |
| Multi-instance metrics/worker scope | Low | Metrics and worker run per API process; scrape each replica or aggregate logs |

## Verification commands run

```text
python -m unittest discover -s tests        -> 177 tests OK
python -m pytest -q tests_integration       -> 41 passed
python -m ruff check app tests tests_integration -> clean
alembic upgrade head / check / downgrade base / upgrade head -> clean (ephemeral DB)
python scripts/scan_secrets.py              -> Secret scan clean
python -m pip_audit -r requirements.txt     -> No known vulnerabilities found
npm audit --omit=dev --audit-level=high     -> found 0 vulnerabilities
Trivy image scan (api, web)                 -> 0 HIGH/CRITICAL (ignore-unfixed)
scripts/provision_db_roles.sql              -> role reads OK, CREATE denied
scripts/provision_minio.py                  -> bucket/policy/user OK, least-privilege checks OK
POSTGRES_SSL_MODE require / verify-full     -> ssl = true
scripts/backup.py backup + restore-drill    -> drill PASSED
scripts/load_test.py (health/stats/ask/upload) -> PASSED, 0 errors
docker compose -f compose.prod.yaml config --quiet -> valid
caddy validate (Caddyfile)                  -> Valid configuration
```
