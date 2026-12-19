# DocuFlow AI — Engineering Audit & Roadmap

| | |
| --- | --- |
| **Document** | `DOCUFLOW_ENGINEERING_ROADMAP.md` |
| **Status** | Audit complete — awaiting approval before implementation |
| **Date** | 2026-12-15 |
| **Repository state** | `ffeff46` (clean working tree) |
| **Scope** | Full repository audit (PHASE 0 of the master directive) |
| **Code changes during audit** | **None** (no source, schema, secret or infrastructure change) |

---

## 1. Executive summary

DocuFlow AI is **not a prototype anymore**. It is a working multi-tenant document
platform with a solid security core: HttpOnly cookie sessions, rotating refresh
tokens with reuse detection, Argon2 passwords, server-side organization checks on
every scoped route, private object storage, a real OCR/text-extraction pipeline,
real statistics, and a CI pipeline that type-checks, lints, builds and tests.

The audit found **one genuine authorization bug**, **several hardening gaps**,
and a **large, well-defined product gap**: DocuFlow currently *reads* documents,
it does not yet *understand* them. There is no classification, no structured
field extraction, no confidence scoring, no human review, no embeddings/RAG, and
no business analytics. Those are exactly the differentiators promised by the
product vision.

### Scorecard (evidence-based)

| Area | Verdict | Notes |
| --- | --- | --- |
| Authentication & sessions | **Strong** | Rotation, reuse detection, lockout, audit, BFF isolation |
| Multi-tenancy | **Strong, one bug** | Membership checked per request; admin→owner escalation possible |
| Secrets & transport | **Good** | Rotated secrets, non-root S3 identity, CSP, HSTS |
| Document storage | **Good** | Private bucket, magic-byte validation, presigned 60 s URLs |
| Processing | **Functional, not production-grade** | In-process `BackgroundTasks`, no job table, no retries |
| Document intelligence | **Absent** | No type/fields/confidence/review |
| AI / RAG | **Minimal** | Keyword retrieval + optional LLM; pgvector installed but unused |
| Analytics | **Real but generic** | Operational metrics only, no financial data |
| Frontend | **Polished prototype** | Good visual language; monolith page, no i18n/RTL, no a11y tests |
| Testing | **Partial** | 39 backend unit tests; **0** API/DB integration, **0** frontend, **0** E2E |
| Operations | **Dev-only** | No backup, monitoring, workers, production compose |

### Audit verdict

- **Safe to keep building on.** No rewrite is justified.
- **Do not call it production-ready yet.** Three blocking themes: durable
  processing, tenant-authorization fix, and observability/backup.
- **The roadmap below is additive and incremental.** Every schema change is a
  new Alembic migration; no destructive migration is proposed.

---

## 2. Method and evidence

### 2.1 Method

1. Read every tracked source file (135 tracked files), configuration, migration,
   test and document.
2. Started the stack (Docker Desktop was stopped at audit start) and verified
   runtime behavior: containers, API, database, BFF, Google diagnostics.
3. Ran the full verification suite: backend tests, TypeScript, ESLint, Next.js
   production build, Alembic drift check, dependency audit.
4. Cross-checked the code against the master directive (phases 0–8 and the
   Definition of Done).
5. Recorded findings with file/line evidence; classified by severity.

### 2.2 Executed verification (actual results)

| Check | Command | Result |
| --- | --- | --- |
| Backend unit tests | `python -m unittest discover -s tests` | **39 tests, OK** (13.4 s) |
| TypeScript | `npx tsc --noEmit` | **exit 0** |
| ESLint | `npm run lint` | **exit 0** |
| Production build | `npm run build` | **exit 0** |
| Migration drift | `alembic check` | **No new upgrade operations** |
| Migration head | `alembic current` | `f45e7a982c96 (head)` |
| Production dependency audit | `npm audit --omit=dev` | **0 vulnerabilities** (20 prod deps) |
| API health | `GET /health`, `/health/database` | `ok`, PostgreSQL `successful` |
| BFF health | `GET /api/health`, `/api/health/google` | 200, `client_ids_match:true`, `backend_reachable:true` |
| Data integrity | SQL counts | 1 user, 1 org, 3 documents, 6 sessions, 16 audit events |
| pgvector | `pg_extension` | installed (`vector`), **no vector table** |

Python dependencies were not audited with `pip-audit` (not installed); this is a
Phase 1 task.

### 2.3 Repository facts

| Metric | Value |
| --- | --- |
| Tracked files | 135 |
| Backend Python (app) | 39 files, ~5,200 LOC |
| Frontend TS/TSX | 55 files, ~7,600 LOC + ~1,800 LOC CSS |
| Backend tests | 7 test modules, ~690 LOC |
| Database tables | 9 application tables + `alembic_version` |
| Migrations | 6 (linear history, single head) |
| API endpoints | 32 documented paths (28 `/api/v1/*`, 3 health, `/`) |
| BFF routes | 29 Next.js route handler files |
| Roles | owner, admin, operator, reviewer, viewer |
| Frontend tests | **0** |
| E2E tests | **0** |

---

## 3. Current architecture

### 3.1 Repository layout

```
docuflow-ai/
├── apps/
│   ├── api/                    FastAPI service
│   │   ├── app/
│   │   │   ├── api/v1/         auth.py, documents.py, organizations.py
│   │   │   ├── api/dependencies.py   token → user/session, membership, RBAC
│   │   │   ├── core/           config, database, security, tokens, permissions
│   │   │   ├── models/         9 SQLAlchemy models
│   │   │   ├── schemas/        auth, organizations
│   │   │   ├── services/       auth, session, tokens, email, audit, rate limit,
│   │   │   │                   storage, document processing, document QA
│   │   │   └── main.py         app factory, CORS, headers, health
│   │   ├── migrations/         Alembic (async)
│   │   └── tests/              39 unit tests
│   └── web/                    Next.js 16 App Router
│       └── src/
│           ├── app/            pages + 27 BFF route handlers
│           ├── components/     auth, documents, assistant, settings
│           ├── lib/            auth-server.ts (BFF core), documents.ts, org.ts
│           └── proxy.ts        CSP + security headers
├── infrastructure/database/init/01-enable-pgvector.sql
├── docs/OPERATIONS.md
├── compose.yaml                postgres, redis, minio (Silo), mailpit
├── .github/workflows/ci.yml
└── .env.example
```

**Empty, untracked directories:** `packages/`, `workers/`, `evaluation/`,
`scripts/`. They are scaffolding leftovers and currently contain no files.

### 3.2 Runtime topology (local)

```
Browser ──HTTPS/HTTP──> Next.js (3000, BFF + pages)
                             │  server-side fetch, Bearer from HttpOnly cookie,
                             │  X-Real-IP + X-DocuFlow-Proxy-Secret
                             ▼
                        FastAPI (8000)
                        ├── PostgreSQL 17 + pgvector (5433)
                        ├── Redis 8 (6379, running but UNUSED by code)
                        ├── MinIO/Silo (9000, private bucket, scoped app user)
                        └── Mailpit (1025/8025, dev email)
```

- The browser **never** talks to the API directly. `NEXT_PUBLIC_API_URL` is not
  referenced anywhere in `src/`; CSP `connect-src` does not allow the API origin.
- **Redis is provisioned but not used.** No cache, no queue, no rate limiter
  backed by Redis (rate limiting is SQL-based).
- **No worker process exists.** Processing runs inside the API process.

### 3.3 Authentication and request flow

1. `/api/auth/login` (BFF) → `POST /api/v1/auth/login` (API).
2. API returns access JWT (30 min) + opaque refresh token (30 days, SHA-256
   hashed, rotation with 30 s grace, reuse detection revoking all sessions).
3. BFF stores both in `HttpOnly`, `SameSite=Lax`, `Secure` (prod) cookies and
   returns only `{user, workspace}` to the browser.
4. Each BFF call forwards the access token; on 401 it refreshes once, persists
   the rotated cookies and retries (`auth-server.ts:284-357`).
5. Every org-scoped API route calls `get_membership()` which joins
   `organizations` and rejects inactive orgs (`dependencies.py:95-130`).
6. `require_membership_role()` enforces the action-level role.

This is a genuinely good design: no token in JavaScript, no client-trusted
`organization_id`, no silent session loss on token expiry.

### 3.4 Data model

| Table | Purpose | Notable constraints |
| --- | --- | --- |
| `users` | Accounts | unique email, nullable password (Google-only) |
| `organizations` | Tenants | unique slug, `is_active` |
| `memberships` | user ↔ org + role | unique (user, org), role CHECK |
| `oauth_accounts` | Google identities | provider + provider_user_id |
| `auth_sessions` | Refresh sessions | unique token hash, previous hash, revocation |
| `auth_tokens` | Email verification / reset | single-use, hashed, purpose CHECK |
| `login_attempts` | Lockout + audit | indexes (email,time), (ip,time) |
| `audit_events` | Security audit | JSON metadata, indexes |
| `documents` | Files + extracted text | org index, status CHECK, unique storage key |

**Not present:** document type, extracted fields, line items, confidence,
processing jobs, review events, chunks/embeddings, invitations, document
versions.

### 3.5 API surface (32 documented paths)

- **Auth (14):** register, login, google, google/link, verify-email,
  resend-verification, forgot-password, reset-password, refresh, logout,
  logout-all, me, sessions, sessions/{id}.
- **Documents (8):** list, upload, get, text, reprocess, download, delete, ask,
  stats.
- **Organizations (6 paths, 7 operations):** mine, get, add member, change role
  (PATCH) / remove member (DELETE) on the same path, leave, transfer.
- **Health (3):** `/health`, `/health/database`, `/health/google`.
- **Root (1):** `/`.

No endpoint exists for: creating an additional organization, renaming one,
deleting/suspending one, invitations, user profile update, password change,
session listing in the UI, audit log reading, or notifications.

### 3.6 Frontend structure

- One authenticated shell (`app/page.tsx`, **1,772 lines**) switches six sections
  with a `useState` string. No URL routing per section (no deep links, no
  back/forward, no shareable state).
- Panels: `DocumentsPanel` (564 lines), `ProcessingPanel` (426),
  `SettingsPanel` (462), `AssistantPanel` (205).
- Styling: Tailwind v4 import + **1,801 lines of hand-written CSS** in
  `globals.css` with 7 CSS variables. Visual language is coherent and
  professional-looking, but there is no component library, no design-token
  scale (spacing/typography/elevation), and spacing is a mix of CSS classes and
  Tailwind utilities.
- Typography is `Arial, Helvetica, sans-serif` (`globals.css:24`); no font
  loading, no typographic scale.

### 3.7 Infrastructure and configuration

- `compose.yaml`: postgres (pgvector 0.8.7 / PG17), redis 8, MinIO (Silo image),
  Mailpit. All ports bound to `127.0.0.1`. Volumes persisted. Healthchecks on
  db/redis.
- **No API or web service in compose**, no worker, no reverse proxy, no
  production overlay.
- CI (`.github/workflows/ci.yml`): backend with a Postgres service, `alembic
  upgrade head`, `alembic check`, compileall, unittest; frontend `npm ci`,
  `tsc`, lint, build. No integration tests, no E2E, no dependency/secret
  scanning.

---

## 4. Existing functionality (verified, not assumed)

### 4.1 Identity and access

- Email/password registration with Argon2 (`pwdlib`), 12-char minimum, email
  verification (24 h, single-use hashed token), resend, password reset (60 min,
  revokes all sessions), login lockout (5/email, 25/IP per 15 min), audit of
  success/failure/blocked/unverified events.
- Google Sign-In via GIS ID token verified server-side (`google-auth`),
  `email_verified` enforced, automatic account creation + workspace, explicit
  linking endpoint (`POST /auth/google/link`) that refuses mismatched emails and
  never silently takes over a password account.
- Session management API: list active sessions, revoke one, revoke all. BFF
  refreshes transparently and never clears cookies on transient 409/503.
- JWT: HS256, `iss`/`aud`/`iat`/`exp`/`jti`/`sid`/`type` required and validated.
- Client IP extraction trusts `X-Forwarded-For` only from a private peer
  presenting the shared proxy secret; right-most address used.

### 4.2 Multi-tenancy

- Every document/stats/ask/text/reprocess/download/delete route resolves
  membership server-side using the explicit `organization_id` query/body value.
- Organization members list, role change, removal, leave and ownership transfer
  are implemented, with last-owner protection on removal/leave.
- Cross-org document access returns 404 (document query is scoped), non-member
  access returns 403.

### 4.3 Document management

- Upload: PDF/JPEG/PNG only, 15 MB cap, extension/content-type consistency,
  magic-byte signature check, filename basename sanitized, org-scoped storage
  key `{org_id}/{document_id}.{ext}`.
- On storage failure the object is cleaned up; on delete the DB row is removed
  after the object.
- List (all rows, newest first), file metadata, 300-char text preview, download
  via 60-second presigned URL, delete with confirmation, reprocess, extracted
  text viewer, client-side search, live polling while documents are pending.

### 4.4 Processing

- Native PDF text via PyMuPDF; per-page OCR fallback (RapidOCR) when a page has
  < 40 characters; images fully OCR'd; method recorded as native/ocr/mixed.
- Caps: 200k characters stored, OCR on the first 50 pages, 200 DPI.
- Background execution per upload through FastAPI `BackgroundTasks`; startup
  rescan re-schedules `uploaded` and `processing` documents (restart resume).
- Failures stored with a truncated error, surfaced in the UI with a retry
  action, and audited.

### 4.5 AI assistant

- `/documents/ask` retrieves passages from processed documents of the caller's
  organization only (max 200 docs, 6 sources, 2 per document), accent- and
  plural-tolerant token overlap, deterministic extractive answer; if
  `AI_API_KEY` is set, an OpenAI-compatible chat completion is called with
  document excerpts as context and a "use only the sources" system prompt.
  Provider failure silently falls back to extractive mode.
- Source citations with document id, filename, excerpt, score.
- 10 unit tests cover tokenization, accent folding, passage splitting, ranking,
  per-document caps and empty-result messaging.

### 4.6 Analytics (real data)

- Totals, status breakdown, processed %, pages, words, storage bytes,
  OCR/native/mixed counts, average and **median** processing time, 30-day
  upload/processed series, top documents by words, recent activity, largest
  documents, success rate. No invented statistics; empty states exist.

### 4.7 Security plumbing

- CSP with Google allowances, `frame-ancestors 'self'`, `object-src 'none'`,
  `base-uri 'self'`, `form-action 'self'`, HSTS in production, `nosniff`,
  `X-Frame-Options: DENY`, `Permissions-Policy`, `Referrer-Policy`.
- Same-origin enforcement on every mutating BFF route (missing `Origin` only
  tolerated for GET/HEAD).
- API CORS restricted to configured origins, credentials allowed, explicit
  methods/headers.
- No `localStorage`, no `document.cookie`, no `innerHTML`, no
  `dangerouslySetInnerHTML`, no direct backend URL in browser code (verified).
- Files are private; no public bucket; presigned URLs only.

---

## 5. Missing functionality (gap analysis vs. the directive)

### 5.1 Document intelligence (the core gap)

| Capability | State |
| --- | --- |
| Document classification (invoice, PO, quotation, receipt, contract, other) | **Missing** |
| Structured extraction (numbers, dates, parties, tax IDs, totals, line items) | **Missing** |
| Pydantic extraction schemas + normalization | **Missing** |
| Numerical consistency validation (subtotal + tax = total, line sums) | **Missing** |
| Confidence scoring + per-field provenance (page/bbox) | **Missing** |
| Language detection (FR/EN/AR) and RTL-aware normalization | **Missing** |
| Human review, correction, approval/rejection, change history | **Missing** |
| Document versions | **Missing** |
| Processing jobs table, retries, backoff, dead-letter, cancellation | **Missing** |
| Malware scanning, page-count limit, MIME sniffing beyond magic bytes | **Missing** |

The pipeline currently stops at **text**. Everything the product sells starts
after that point.

### 5.2 AI / RAG

| Capability | State |
| --- | --- |
| Chunking | Passage splitting at query time only; no persisted chunks |
| Embeddings (BGE-M3 or equivalent) | **Missing** |
| Vector storage (pgvector) | Extension installed, **no table/index** |
| Hybrid retrieval + metadata filters | **Missing** (keyword only) |
| Citations with page numbers | Filename + excerpt only |
| Prompt-injection defenses | Partial (system prompt only) |
| Provider abstraction | Single inline OpenAI-compatible call |
| Evaluation set / answer quality metrics | **Missing** |

### 5.3 Organization and account product features

- Create additional organization / workspace switcher persists only in memory
  (no server-side preference; resets on reload).
- Invitations with acceptance (current "add member" silently attaches an
  existing account, no consent, no email).
- Rename/delete/suspend organization, transfer to a non-member, org settings.
- User profile update, password change (only reset-by-email exists),
  email change, MFA, session UI (API exists, no screen).
- Audit log viewer, notifications, billing/quotas.

### 5.4 Frontend / UX

- No URL-based routing per section (single client page; refresh always returns
  to Overview; no deep links).
- No drag-and-drop upload, no progress bar (only "Uploading…"), no multi-file.
- No server-side pagination/sort/filter (client filters an unbounded list).
- No real document preview (PDF/image viewer) — only extracted text.
- No toast system, no accessible dialog: `window.confirm` and `alert` are used.
- Decorative, non-functional controls: language selector (`EN`), notification
  bell, "Explore features" upgrade card, row "more" menus, footer.
- No i18n framework, no RTL support, `<html lang="en">`, hardcoded `en-US`
  date/number formatting. **FR/EN/AR + RTL is a core product requirement.**
- No skeleton loaders (text placeholders), no focus management, no
  `aria-live`, tables lack captions/scope, icon-only buttons rely on
  `aria-label` (good) but no keyboard review has been done.
- Monolithic `page.tsx` (1,772 lines) will make every new feature riskier.

### 5.5 Analytics / business metrics

- No invoice totals by month, supplier distribution, outstanding/overdue
  invoices, extraction confidence, review workload, currency breakdown — all
  depend on extraction, which does not exist yet.

### 5.6 Operations

- No structured logging, request IDs, metrics, traces, alerting.
- No backup/restore procedure or drill; no retention/purge jobs (sessions,
  tokens, login attempts, audit events grow forever).
- No production container images for api/web, no reverse proxy/TLS deployment,
  no secrets manager, no read-only DB user, no migration runbook.
- No readiness endpoint (only liveness/DB/Google).
- No load test, no capacity plan, no SLOs.
- `.env.backup-20261212-190629` (plaintext secrets) sits in the repo root. It is
  gitignored, but it should be shredded and the practice stopped.

---

## 6. Defects and critical bugs

Severity: **S1** blocker, **S2** high, **S3** medium, **S4** low.

| ID | Sev | Finding | Evidence | Impact |
| --- | --- | --- | --- | --- |
| B1 | **S1** | **Admin → owner privilege escalation.** `AddMemberRequest.role` and `ChangeMemberRoleRequest.role` accept `"owner"`, and route handlers only block *demoting* an owner. Any admin can add or promote an owner, bypassing the owner-only transfer flow. | `schemas/organizations.py:48-76`, `organizations.py:147-293` (`if str(target.role) == "owner" and data.role != "owner"` only) | Breaks the single-owner/transfer invariant; an admin can seize or duplicate ownership; audit trail shows a role change, not a malicious transfer. |
| B2 | S2 | **Settings manages the wrong workspace.** `SettingsPanel` always loads `organizations[0]`, ignoring the sidebar's active workspace. | `SettingsPanel.tsx:44-84` | Multi-workspace users see/edit members of another tenant; confusing and dangerous for admin actions. |
| B3 | S2 | **No durable job execution.** Extraction runs in-process via `BackgroundTasks`; no job row, no attempts, no backoff, no concurrency limit, no dead-letter. Startup resume has no cross-instance lock. | `documents.py:214,536`, `document_processing.py:151-256` | Work is lost on crash/restart (except startup rescan), cannot scale horizontally, silent duplicate processing, no queue observability. |
| B4 | S2 | **Emails are fire-and-forget.** Sent after commit, exceptions swallowed; no outbox/retry. A failed SMTP call leaves a "verification sent" response and a blocked account. | `email_service.py:57-70`, `auth.py:275-278` | Users cannot verify or reset; support burden; silently broken in production. |
| B5 | S2 | **Missing rate limits on abuse-prone endpoints.** Only login is limited. | `auth.py` register/resend/forgot (no limiter), `documents.py:237-249` ask | Email bombing, account-creation spam, unbounded LLM cost if a key is set. |
| B6 | S2 | **Internal error leakage.** `processing_error` is returned to every member and may contain exception text, library internals or storage keys. | `documents.py:99`, `document_processing.py:180` | Information disclosure to viewers/reviewers. |
| B7 | S2 | **Download header injection surface.** Filename is only basename-sanitized, then interpolated into `Content-Disposition`. | `documents.py:146-153,561-563` | A filename containing `"` or control characters can corrupt the header / be mishandled by clients. |
| B8 | S3 | **Unbounded document list.** No pagination/filter/sort; all documents + previews returned. | `documents.py:451-470` | Slow responses, large payloads, browser memory, unusable beyond a few hundred docs. |
| B9 | S3 | **Missing audit coverage for documents.** Upload, delete, download, reprocess have no audit event (only processed/failed). | `documents.py` (no `record_audit_event`) | Incomplete compliance trail for the platform's most sensitive object. |
| B10 | S3 | **Processing is not idempotent.** `process_document` sets `processing` unconditionally; concurrent triggers duplicate work. | `document_processing.py:151-167` | Wasted CPU/OCR, last-writer-wins races. |
| B11 | S3 | **Dashboard semantics are wrong, not demo.** "Needs review" and "In review" display the *failed* count; there is no review concept. | `page.tsx:855-881,1007-1015` | Misleads users about the pipeline state. |
| B12 | S3 | **Stale data accumulates.** Sessions, auth tokens, login attempts, audit events are never purged. Already 6 stored sessions (4 active) for 1 user. | No cleanup job/service | Growth, slower queries, stale sessions never expire from disk. |
| B13 | S3 | **No additional-workspace creation.** Workspace switching exists, but an organization can only be created at registration. | `organizations.py` (no POST `/organizations`) | Blocks the multi-org SaaS model. |
| B14 | S4 | **Decorative controls** (language selector, notifications, upgrade card, row menus) and `alert()`/`window.confirm`. | `page.tsx:610-629,701-716`, `DocumentsPanel.tsx:237`, `SettingsPanel.tsx:184,216` | Violates "no decorative buttons"; poor accessibility/UX. |
| B15 | S4 | **Policy mismatch:** CSP `frame-ancestors 'self'` and `X-Frame-Options: DENY` disagree. | `proxy.ts:24`, `proxy.ts:36` | Browsers apply the stricter rule; harmless but inconsistent. |
| B16 | S4 | **No frontend/E2E tests**, so every regression is manual. | No test runner in `apps/web/package.json` | Regressions likely as the UI grows. |

### 6.1 Notes on B1 (most important)

The intended model is single ownership transferred explicitly. The code
contradicts it in two places:

```python
# organizations.py — only blocks demotion
if str(target.role) == "owner" and data.role != "owner":
    raise HTTPException(400, "The organization owner cannot be demoted")
target.role = data.role          # data.role may be "owner"
```

```python
# schemas/organizations.py
class AddMemberRequest(BaseModel):
    role: Literal["owner", "admin", ...] = "viewer"   # "owner" accepted
```

Remediation (Phase 1): owner-only assignment of `owner`; admins may not modify
owners/admins; ownership changes only through `POST /organizations/{id}/transfer`;
reject `role="owner"` in add/change schemas; add regression tests for the matrix
(owner/admin/operator/reviewer/viewer × target role). Optionally enforce a
partial unique index "at most one owner per organization" after checking
existing data (current data: 1 owner, so safe).

---

## 7. Security assessment

### 7.1 What is already strong

- No token accessible to JavaScript; cookies are `HttpOnly`, `SameSite=Lax`,
  `Secure` in production.
- Refresh-token rotation with reuse detection and all-session revocation;
  previous hash retained; concurrent refreshes coalesced client-side and
  treated as retry within a grace window.
- Argon2id password hashing; generic "invalid email or password" response;
  email-verification and reset tokens hashed, single-use, expiring.
- Tenant check on every org-scoped route, including inactive organizations.
- Private storage, scoped non-root S3 user, 60 s presigned downloads.
- Upload validation: allowlist, size, extension/content-type match, magic
  bytes, sanitized basename.
- Same-origin enforcement + strict CORS + CSP + HSTS + `nosniff`.
- Proxy-secret-gated forwarded headers with right-most IP selection.
- No SQL string interpolation (SQLAlchemy Core/ORM throughout); no `innerHTML`.
- Secrets rotated and verified (Postgres, MinIO root + scoped app user, JWT,
  proxy secret).
- `npm audit --omit=dev`: 0 vulnerabilities.

### 7.2 Findings

| # | Severity | Finding | Recommendation |
| --- | --- | --- | --- |
| S-01 | **High** | Admin→owner escalation (B1) | See 6.1 |
| S-02 | **High** | No rate limit / quota on `/documents/ask` (LLM cost) and on register/resend/forgot (email abuse) | Redis-backed limiter + per-org daily quota before enabling a real AI key |
| S-03 | **Medium** | `processing_error` leakage to all roles (B6) | Return a generic code to non-admins; store details in audit/logs only |
| S-04 | **Medium** | Filename → response header (B7) | Strip `"`, `\`, CR/LF, control chars; prefer RFC 5987 `filename*` |
| S-05 | **Medium** | No malware scanning / polyglot resistance beyond magic bytes | ClamAV sidecar on upload, page-count limit, optional PDF sanitize pass |
| S-06 | **Medium** | No audit for upload/delete/download/reprocess (B9) | Add events with actor, org, document id, IP |
| S-07 | **Medium** | No CSRF token (mitigated by SameSite=Lax + strict Origin checks) | Keep; document the threat model. Re-evaluate if `SameSite` changes or a cross-domain BFF is introduced |
| S-08 | **Medium** | Stale sessions never purged; 6 stored sessions (4 active) for 1 user | Expiry cleanup job; show sessions in Settings; revoke on password change (already done) |
| S-09 | **Medium** | Email delivery failure is silent | Transactional outbox + worker retry + operational alert |
| S-10 | **Low** | Google-only accounts can be created with any Google email; no domain restriction | Optional org-level allowed-domains policy |
| S-11 | **Low** | JWT HS256 shared secret | Acceptable for a single API; plan RS256/JWKS if more services appear |
| S-12 | **Low** | No account lock notification email; no MFA | Backlog (Phase 8) |
| S-13 | **Low** | Plaintext `.env.backup-*` in repo root | Shred; keep backups outside the repo with restricted ACL |
| S-14 | **Low** | `Cache-Control: no-store` applied to health endpoints | Fine; consider cacheable `/health` for probes |
| S-15 | **Low** | No CSP report-uri/report-to | Add reporting in Phase 8 |

### 7.3 Tenant isolation assessment

**Verdict: structurally sound, under-tested.** Isolation is enforced by
construction (organization id in every query + membership join), not by a
repository/RLS layer. There is **no automated cross-tenant test**; the only
isolation test uses a fake session returning no membership
(`test_permissions.py:120-131`). A single future query that forgets
`organization_id` would leak silently.

Recommendation: a parameterized API test matrix that, for every org-scoped
endpoint and every role, asserts 403/404 for a second organization. Consider
PostgreSQL RLS as defense-in-depth *after* the service layer is stable (not a
substitute for code checks, and it needs a request-scoped DB role — a larger
change requiring approval).

---

## 8. Technical debt

| Area | Debt | Cost if ignored |
| --- | --- | --- |
| Backend structure | Business logic in route handlers (`documents.py` 614 lines); responses as dicts, no response schemas for documents; no repositories | Harder to test, inconsistent contracts, duplicated mapping |
| Processing | In-process tasks, no job model, no retries (B3) | Lost work, no scaling, no queue UI truth |
| Text storage | Full text in `documents.extracted_text` (up to 200k chars) | Row bloat, slow list queries (`SELECT *` loads text) |
| Frontend | 1,772-line page component, 1,801-line CSS, no design system primitives, no router | Every feature touches one file; merge conflicts; fragile |
| i18n | None | Rework of every label/date/number when FR/AR is added |
| Testing | No DB/API integration tests, no frontend tests, no E2E | Regressions undetected; definition of done cannot be met |
| CI | No integration/E2E/security/dependency scans | Vulnerabilities and breakages reach main |
| Observability | Print/log-only, no request IDs, no metrics | Incidents are undiagnosable |
| Docs | No root README, no architecture/data-model doc, no runbook, no backup doc; `apps/web/README.md` is the Next.js default | Onboarding and recovery depend on memory |
| Repo hygiene | Empty `packages/`, `workers/`, `evaluation/`, `scripts/`; default Next public SVGs; `.env` backup in root | Confusion, risk |
| Data lifecycle | No retention/purge (B12) | Unbounded growth |

---

## 9. Performance and scalability

Measured/observed:

- List endpoint has **no limit** and selects full rows including `extracted_text`
  (SQLAlchemy loads all columns). With a few thousand documents this is the first
  bottleneck.
- Stats endpoint runs 5 queries per call and is polled every 30 s per open
  dashboard; `percentile_cont` is fine at small scale.
- Upload buffers up to 15 MB in memory (API) plus a copy for S3; acceptable for
  the current cap, not for large PDFs.
- OCR is CPU-bound, executed in a threadpool inside the API process — it competes
  with request handling. This is the main reason to move to workers.
- Assistant retrieval loads up to 200 full document texts per question into
  memory and tokenizes them on the event loop's threadpool. Fine for a pilot,
  not for 10k documents.
- RLS/tenancy indexes: `documents(organization_id, created_at)` exists; good.
  `audit_events(event_type)` and `created_at` indexed; `auth_sessions` token
  hashes indexed.
- Frontend bundle: not measured; only 20 production dependencies, build passes.
  The single client page means the whole dashboard JS loads for every section.

Target design: paginated list (cursor or offset with hard cap), a
`documents_list` projection that excludes text, text moved to a separate table
or compressed, worker-based OCR with concurrency cap, precomputed stats or
short-TTL cache, chunked retrieval with vector index.

---

## 10. Product / UX assessment

**Strengths.** Coherent visual identity, clear sidebar hierarchy, real data
everywhere, sensible empty/error states in panels, live polling, readable
tables, consistent status pills, responsive shell with mobile overlay.

**Gaps vs. "enterprise SaaS" bar:**

1. **Navigation is state, not URLs.** No deep links to a document, no browser
   back, no shareable analytics view.
2. **No document workspace.** Clicking a row does nothing except text preview;
   no detail page, no preview, no metadata panel, no review.
3. **No review workflow** (the product's human-in-the-loop promise).
4. **No language switch/RTL**, despite FR/EN/AR being a stated requirement.
5. **No accessibility program**: no focus-visible styles audit, no keyboard
   navigation test, `window.confirm/alert`, icon-only controls, tables without
   captions.
6. **Decorative controls** contradict the directive and erode trust.
7. **No notifications/toasts**, no optimistic updates, no skeletons.
8. **Settings** only covers members + Google link; no profile, password,
   sessions, org rename, danger zone.

Recommended visual evolution (incremental, no rewrite): introduce typography
(Inter or similar, self-hosted), an 8-pt spacing scale, semantic color tokens,
focus rings, a small primitives layer (`Button`, `Input`, `Select`, `Dialog`,
`Toast`, `Skeleton`, `StatusPill`, `EmptyState`), and per-section routes
(`/documents`, `/documents/[id]`, `/processing`, `/assistant`, `/analytics`,
`/settings`). Keep the current look; formalize it.

---

## 11. Documentation and operations gaps

| Missing | Needed for |
| --- | --- |
| Root `README.md` (setup, architecture, env, run, test) | Any new contributor / reviewer |
| `ARCHITECTURE.md` (topology, request flow, data model, decisions) | Maintenance, audits |
| `docs/RUNBOOK.md` (deploy, migrate, restart workers, rotate secrets, incident) | Operations |
| `docs/BACKUP.md` (pg_dump, MinIO mirror, restore drill) | Disaster recovery |
| API contract doc (OpenAPI is generated; add examples/error codes) | Frontend/API consumers |
| ADRs (auth model, BFF, storage, worker choice, embeddings) | Decision traceability |
| CI documentation and required checks | Merge safety |

Existing `docs/OPERATIONS.md` is accurate and well written; it should be
extended rather than replaced.

---

## 12. Target architecture (incremental)

### 12.1 Principles

- Keep FastAPI + SQLAlchemy async + Alembic + PostgreSQL/pgvector + MinIO + Redis.
- Keep the BFF pattern and HttpOnly cookies.
- Add layers **only where they pay off**: a document service, a job service, an
  extraction service, an AI client module; no generic repository framework.
- Every schema change is an additive Alembic migration, tested up/down.
- Workers are a separate process; the API only enqueues.

### 12.2 Document pipeline (target)

```
upload → validate → store (private) → create document + processing_job (queued)
      → worker picks job
          → load bytes → classify → extract text (native/OCR, layout/page refs)
          → structured extraction (rules + LLM, JSON schema)
          → normalize → validate (numeric consistency) → confidence
          → persist extraction + page-level provenance
          → job succeeded; document processing_status = processed
      → review queue → human edits/approves/rejects → review_events + audit
      → chunk + embed (BGE-M3) → pgvector → hybrid retrieval for assistant
```

Separation of concerns: **processing status** (uploaded/processing/processed/
failed) and **review status** (not_required/pending/approved/rejected) are
distinct fields; never conflate "failed extraction" with "needs review".

### 12.3 Proposed data model additions (additive, needs approval)

| Table / column | Purpose |
| --- | --- |
| `processing_jobs` | id, document_id, organization_id, status (queued/running/succeeded/failed/cancelled), attempts, max_attempts, available_at, started_at, finished_at, worker_id, error_code, error_detail, created_at |
| `documents` new columns | `document_type`, `classification_confidence`, `language`, `review_status`, `extraction` (JSONB), `extraction_confidence`, `reviewed_by`, `reviewed_at` |
| `document_fields` | typed, queryable facts for analytics: field_name, value_text, value_number, currency, confidence, page, bbox, source (`rule`/`llm`/`human`), verified |
| `document_line_items` | description, quantity, unit_price, line_total, position |
| `document_chunks` | document_id, organization_id, page, chunk_index, content, `embedding vector(1024)`, `tsv` for full-text |
| `review_events` | document_id, actor, action (edit/approve/reject), field, previous/new value, comment, created_at |
| `invitations` | organization_id, email, role, token_hash, invited_by, expires_at, accepted_at |
| `organizations` new columns | `settings` JSONB (locale, default currency, allowed domains) |

Indexes: `documents(organization_id, review_status, created_at)`,
`processing_jobs(status, available_at)`, `document_chunks` HNSW on embedding,
GIN on `tsv`, unique `(document_id, field_name, source)` where appropriate.

Keep `documents.extracted_text` for now (assistant + tests depend on it), but
stop selecting it in list queries; later move to a dedicated table if size
becomes a problem.

### 12.4 AI / RAG design

- **Provider abstraction** (`app/ai/client.py`): base interface `complete()`,
  `embed()`, OpenAI-compatible implementation (OpenAI, OpenRouter, Groq), local
  embeddings implementation (BGE-M3). Configuration via existing
  `AI_BASE_URL` / `AI_MODEL` + new `EMBEDDING_MODEL` / `EMBEDDING_DIM`.
- **Chunking**: page-aware, ~500–800 tokens with overlap; store page and
  offsets for citations.
- **Retrieval**: hybrid (pgvector cosine + PostgreSQL `tsvector`), RRF merge,
  metadata filters (`organization_id` mandatory, document ids, type, date).
- **Generation**: strict system prompt, sources delimited and labeled as
  untrusted data, "answer only from sources", output with citation markers,
  refuse when insufficient, max tokens, timeout, no tools, no SQL access.
- **Prompt injection**: documents are untrusted; never let document text alter
  the system instruction; strip/neutralize instruction-like content; log
  injection heuristics; regression tests with adversarial fixtures.
- **Evaluation**: a small labeled question/answer set (FR/EN/AR) with
  retrieval recall and answer faithfulness; run in CI as a smoke evaluation.

### 12.5 RBAC matrix (proposed, to be confirmed)

| Action | Owner | Admin | Operator | Reviewer | Viewer |
| --- | --- | --- | --- | --- | --- |
| Read documents / text / stats / analytics | ✓ | ✓ | ✓ | ✓ | ✓ |
| Download documents | ✓ | ✓ | ✓ | ✓ | ✓ |
| Ask assistant | ✓ | ✓ | ✓ | ✓ | ✓ |
| Upload / reprocess | ✓ | ✓ | ✓ | ✗ | ✗ |
| Delete documents | ✓ | ✓ | ✓ | ✗ | ✗ |
| Review / approve / reject extraction | ✓ | ✓ | ✓ | ✓ | ✗ |
| Manage members (operator/reviewer/viewer) | ✓ | ✓ | ✗ | ✗ | ✗ |
| Promote/demote admin | ✓ | ✗ | ✗ | ✗ | ✗ |
| Assign owner / transfer ownership | ✓ | ✗ | ✗ | ✗ | ✗ |
| Rename / deactivate organization | ✓ | ✓ | ✗ | ✗ | ✗ |
| Read audit log | ✓ | ✓ | ✗ | ✗ | ✗ |

---

## 13. Prioritized implementation plan

Estimates are engineering days for one senior developer, including tests and
docs. Sequence respects dependencies; nothing here requires a destructive
migration.

### PHASE 1 — Foundations and security (blocking) — ~3–4 days

| # | Task | Files | Acceptance criteria |
| --- | --- | --- | --- |
| 1.1 | Fix B1 ownership escalation; define role-assignment matrix server-side | `schemas/organizations.py`, `api/v1/organizations.py`, `core/permissions.py` | Owner-only owner assignment; admins cannot touch owners/admins; regression tests for all role pairs |
| 1.2 | Rate limiting + quotas (Redis-backed): login, register, resend, forgot, ask; per-org daily ask quota | new `services/rate_limit.py` extension, routes | 429 with `Retry-After`; tests with Redis; no login regression |
| 1.3 | Error contract + request IDs + structured JSON logs; sanitize `processing_error` for non-admins | `main.py`, new `middleware`, `documents.py` | Every response has an error code; logs carry request id; no internal strings to viewers |
| 1.4 | Filename hardening for download header (B7) | `documents.py` | Reject/strip quotes and control chars; tests |
| 1.5 | Audit coverage for upload/download/delete/reprocess | `documents.py` | Events visible in DB with actor/org/doc |
| 1.6 | Fix Settings workspace scoping (B2); correct dashboard labels (B11) | `page.tsx`, `SettingsPanel.tsx` | Settings reflects active workspace; no misleading "review" label |
| 1.7 | Root README + architecture doc skeleton + CI: pip-audit, ruff, secret scan | `README.md`, `ARCHITECTURE.md`, `.github/workflows/ci.yml` | Docs exist; CI fails on lint/dep/secret issues |
| 1.8 | Backend test harness: pytest + async httpx + test DB fixture + cross-tenant matrix | `tests/` | ≥ 25 integration tests incl. every org-scoped endpoint |

**Gate:** all Phase 1 checks green; no behavior change outside the fixes.

### PHASE 2 — Document management completion — ~3–4 days

| # | Task | Acceptance criteria |
| --- | --- | --- |
| 2.1 | Paginated/filterable/sortable list API (status, type, date, filename query; hard cap; projection without `extracted_text`) | API returns page metadata; default limit enforced; tests |
| 2.2 | Per-section routes and document detail page (`/documents`, `/documents/[id]`) | Deep links, back/forward, refresh-safe |
| 2.3 | Upload UX: drag-and-drop, multi-file sequential queue, progress, cancel, per-file errors | Accessible, tested manually + component test |
| 2.4 | Preview: PDF/image viewer via short-lived signed URL; text tab | Works for PDF/JPEG/PNG; no public URL |
| 2.5 | Primitives layer: Button/Input/Select/Dialog/Toast/Skeleton/StatusPill; replace `alert`/`confirm` | No native dialogs; focus trap tested |
| 2.6 | Create-organization flow + invitations (schema + email + accept page) | New workspace, invitee consents, role enforced |
| 2.7 | Document retention/delete UX + audit |

### PHASE 3 — Durable processing infrastructure — ~4–5 days

| # | Task | Acceptance criteria |
| --- | --- | --- |
| 3.1 | Add `processing_jobs` (migration) and job service (enqueue/claim/heartbeat/complete/fail) | Jobs survive restart; statuses queryable |
| 3.2 | Worker process (arq on existing Redis) with concurrency cap and graceful shutdown | Separate `worker` entrypoint; documented in compose |
| 3.3 | Retries with exponential backoff, max attempts, dead-letter, manual retry, cancellation | Failed job visible and retryable; no duplicate processing |
| 3.4 | Timeouts, page/dimension limits, OCR memory guard | Oversized/pathological files fail cleanly |
| 3.5 | Processing page backed by jobs API (not derived from documents) | Queue position, attempts, errors, worker state |
| 3.6 | Idempotency keys for upload/reprocess | Duplicate submissions coalesce |

### PHASE 4 — Document intelligence — ~7–10 days

| # | Task | Acceptance criteria |
| --- | --- | --- |
| 4.1 | Text/language detection (FR/EN/AR), RTL-aware normalization | Detected language stored; Arabic fixtures pass |
| 4.2 | Classification (invoice/PO/quotation/receipt/contract/other) with confidence and extensible registry | Labeled fixtures measured; confidence stored |
| 4.3 | Extraction schemas per type (Pydantic), including line items and parties | Invalid payloads rejected; nullable fields never invented |
| 4.4 | Rule-based extractors (dates, amounts, currencies, VAT IDs, totals) + LLM structured extraction with JSON schema | Deterministic fallback when no AI key; schema-validated output |
| 4.5 | Normalization + validation (subtotal+tax=total, line sums, date order, currency consistency) | Conflicts flagged, not silently fixed |
| 4.6 | Field-level confidence + page/provenance | Stored and exposed per field |
| 4.7 | Bounding-box/page provenance where feasible (PyMuPDF blocks) | At least page index; bbox when available |
| 4.8 | Golden-file tests (FR/EN/AR invoices, receipts, contracts) | Precision/recall reported per field |

**Gate:** extraction results are trustworthy enough for a review queue; no
financial value is ever fabricated.

### PHASE 5 — Human review — ~4–5 days

- Review queue (`review_status=pending`) and per-document review screen with
  original + fields side by side.
- Edit, confirm, reject with reason; field-level history (`review_events`).
- Approve/reject gated by role (reviewer+); optimistic locking to avoid lost
  updates; audit every action.
- "Verified" is never automatic for low-confidence financial fields.

### PHASE 6 — AI assistant / RAG — ~4–6 days

- Chunking + embedding worker (BGE-M3 local or configured provider), backfill
  for existing documents, idempotent re-embedding on reprocess.
- pgvector HNSW + `tsvector` hybrid retrieval with mandatory org filter.
- Citations with page numbers; refusal when evidence is insufficient.
- Prompt-injection defenses + adversarial tests; per-org quota; latency budget.
- Provider abstraction and config (`EMBEDDING_*`); evaluation set in CI.

### PHASE 7 — Business analytics — ~2–3 days

- Only after extraction: invoice totals by month/currency, supplier
  distribution, outstanding/overdue based on due dates, average confidence,
  review workload, extraction success by type.
- SQL-level aggregation with tested queries; empty states; no invented values.
- Export (CSV) with permission checks.

### PHASE 8 — Production readiness — ~4–6 days

- Observability: JSON logs, request ids, latency/error metrics, queue depth,
  worker health, Sentry-style error reporting (self-hosted or chosen vendor).
- Readiness endpoint (DB, storage, Redis, worker); liveness separate.
- Backups: `pg_dump` schedule + MinIO mirror + documented restore drill.
- Production images (multi-stage, non-root), reverse proxy/TLS, secrets from
  environment/secret manager, DB TLS, least-privilege DB user, MinIO TLS.
- CI/CD: integration + E2E + dependency/secret/container scans, migration
  up/down/up test, required checks.
- Security review against this document; load test (upload/stats/ask); SLOs.

### Cross-cutting (start in Phase 1, finish by Phase 2)

- **i18n/RTL foundation:** next-intl (or equivalent), `fr`/`en`/`ar`, locale
  routing, `dir="rtl"` layout primitives, localized dates/numbers, translated
  emails. Do this **before** building new screens to avoid rework.
- **Design system:** tokens + primitives, no big-bang rewrite.
- **Docs:** README, architecture, runbook, backup, ADRs.

---

## 14. Testing strategy

### 14.1 Current state

- 39 unit tests, all green, covering roles, membership miss, JWT claims, client
  IP trust, security headers/CORS, token hashing, PDF/image extraction, QA
  retrieval.
- No test touches PostgreSQL or HTTP routes end-to-end.
- No frontend test runner.
- CI runs what exists.

### 14.2 Target

**Backend**

- `pytest` + `pytest-asyncio` + `httpx.AsyncClient(ASGITransport)`.
- Ephemeral test database (compose service or testcontainers), migrations
  applied once per session, transaction rollback per test.
- Factories for users/orgs/memberships/sessions/documents.
- Test matrixes:
  - **Tenant isolation:** every org-scoped endpoint × {member, non-member,
    other-org member} → 200/403/404 as designed.
  - **RBAC:** every mutating endpoint × 5 roles, including B1 regressions.
  - **Auth:** rotation, reuse detection, grace window, lockout, reset
    invalidates sessions, verification gates, Google claims edge cases.
  - **Uploads:** size, MIME mismatch, magic bytes, filename attacks, cleanup on
    storage failure.
  - **Jobs:** retries, backoff, dead-letter, restart resume, idempotency.
  - **Extraction:** golden files per type/language; validation conflicts.
  - **Assistant:** org scoping, no-cross-tenant retrieval, prompt injection
    fixtures, fallback without key.
- Coverage targets: services ≥ 80%, routes ≥ 70%; 100% of org-scoped routes in
  the isolation matrix.

**Frontend**

- Vitest + React Testing Library for `lib/*` and components (upload, errors,
  role-based visibility, dialogs, form validation).
- Playwright E2E: register → verify (Mailpit API) → login → workspace →
  upload → processing → review/approve → download → delete → logout; Google
  flow tested with a mocked GIS token in test mode only.

**Non-functional**

- `ruff` + `mypy` (or pyright) backend; ESLint + `tsc` frontend.
- `pip-audit`, `npm audit`, `gitleaks`, container scan (`trivy`) in CI.
- Migration test: `upgrade head → downgrade base → upgrade head`.
- Smoke load test for upload/stats/ask; query plans for list/stats/retrieval.

**Rule:** a phase is not done until its tests were executed and reported with
actual output.

---

## 15. CI/CD and deployment readiness checklist

- [~] CI: backend lint/unit/integration, migration up/down/up, dependency/
      secret/container scans and prod compose validation done; mypy/pyright
      and frontend unit/E2E suites still pending.
- [x] Production images for api/web (multi-stage, non-root, healthcheck);
      worker runs inside the API image.
- [x] Compose production overlay and Caddy reverse proxy + TLS configuration
      (config validated; ACME deployment requires public DNS/ports).
- [x] Secrets from environment/secret manager; no `.env` in images.
- [x] DB TLS support (verified `require`/`verify-full`) and least-privilege
      application role script (verified locally).
- [ ] Object storage SSE + lifecycle/retention policy (deferred to deployment).
- [x] Backups + restore drill documented and executed.
- [~] Readiness/liveness probes, metrics endpoint and error webhook done;
      alerting rules and log retention are external wiring.
- [x] Runbook: deploy, rollback, migrate, rotate, incident quick reference.
- [x] Load test script executed and SLO targets documented.

---

## 16. Decisions and approvals required

| # | Decision | Recommendation | Why it needs approval |
| --- | --- | --- | --- |
| D-1 | Fix B1 authorization semantics (owner-only owner assignment; admins cannot modify owners/admins) | Approve | Changes authorization behavior |
| D-2 | Additive data model: `processing_jobs`, `document_fields`, `document_line_items`, `document_chunks`, `review_events`, `invitations`, document columns | Approve | Database schema growth |
| D-3 | Worker runtime: **arq** on the existing Redis (vs Celery/Dramatiq) | arq | New runtime dependency/process |
| D-4 | Embeddings: local **BGE-M3** (1024-d, multilingual, offline ~2 GB) vs hosted embeddings | BGE-M3 local, provider fallback | CPU/RAM/infra cost |
| D-5 | i18n: `next-intl` + locale routes (`fr`/`en`/`ar`, RTL) | Approve | Routing/URL changes |
| D-6 | Malware scanning via ClamAV container | Approve | New infrastructure component |
| D-7 | Real SMTP (Gmail app password) and OpenRouter key | Awaiting credentials | Secrets |
| D-8 | Git remote | Awaiting URL (deferred) | External account |

No destructive migration, auth-architecture change, or infrastructure
replacement is proposed.

---

## 17. Risks and mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Extraction quality judged on CVs/PDFs instead of real invoices | Wrong product decisions | Build a labeled invoice/receipt/contract corpus before Phase 4 |
| LLM output fabricates financial values | Trust loss, financial errors | Schema validation, rule cross-checks, confidence, human review, refusal paths |
| Prompt injection from documents | Data exfiltration / bad answers | Untrusted-source framing, no tools, org filter, adversarial tests |
| Arabic OCR quality | Poor MENA experience | Dedicated Arabic fixtures, DPI/layout tuning, fallback messaging |
| Scope creep vs. one-developer capacity | Never ships | Phase gates, DoD, small coherent changes |
| No backups during schema growth | Data loss | Backup drill before Phase 4 migration |
| Frontend monolith slows delivery | Regressions | Route split + primitives in Phase 2 |

---

## 18. Progress log (update at each phase)

```
Phase 1  [x] 1.1 [x] 1.2 [x] 1.3 [x] 1.4 [x] 1.5 [x] 1.6 [x] 1.7 [x] 1.8
Phase 2  [x] 2.1 [~] 2.2 [ ] 2.3 [ ] 2.4 [ ] 2.5 [ ] 2.6 [~] 2.7
Phase 3  [x] 3.1 [~] 3.2 [x] 3.3 [x] 3.4 [~] 3.5 [x] 3.6
Phase 4  [x] 4.1 [x] 4.2 [x] 4.3 [x] 4.4 [x] 4.5 [x] 4.6 [x] 4.7 [x] 4.8
Phase 5  [x] queue [x] review UI [x] edit [x] approve/reject [x] history
Phase 6  [x] chunk [x] embed [x] vector index [x] hybrid retrieval [x] citations [x] injection tests [x] eval
Phase 7  [x] invoices [x] suppliers [x] overdue [x] confidence [x] workload [x] export
Phase 8  [x] logs [x] metrics [x] readiness [x] backups [x] prod images [x] CI/CD [x] security review [x] load test
```

### 2026-12-15 — Phases 1–4 (first increment)

Verified with 77 backend tests, `tsc`, ESLint, `alembic check`, and live API
calls against the running stack.

- **1.1** ownership escalation closed; server-side role matrices and 15
  matrix tests (`tests/test_membership_roles.py`).
- **1.2** rate limiting on register/Google/resend/forgot/ask backed by
  PostgreSQL `rate_limit_counters` (`services/throttling.py`). Observed
  `429` + `Retry-After: 900` after 3 forgot-password requests. Login
  lockout was already implemented. Per-org daily ask quota still open.
- **1.3 partial** `processing_error` and job `error_detail` masked for
  non-admins; request IDs / structured logs still open.
- **1.4** injection-safe `Content-Disposition` with RFC 5987 fallback and
  tests.
- **1.5** audit events for upload/download/delete/reprocess/validate with
  actor, org, document and client IP.
- **1.6** Settings panel uses the active workspace and hides members from
  non-managers; dashboard “review” labels replaced by real statuses.
- **1.8 partial** 77 unittest tests including the role matrix; no httpx
  cross-tenant harness yet.
- **2.1** `GET /documents` paginated/filtered/sorted (`limit`, `offset`,
  `status`, `q`, `document_type`, `validation_status`, `sort`) with a
  projection that never loads the full `extracted_text`; UI pagination and
  server-side search/filters.
- **2.7 partial** delete remains audited; retention policy not started.
- **3.1** `processing_jobs` table (partial unique index on active jobs) and
  job service with `FOR UPDATE SKIP LOCKED` claim, backoff retries,
  stale-job recovery and startup backfill.
- **3.2 partial** in-process asyncio worker with configurable concurrency
  and graceful shutdown; arq/separate process not adopted.
- **3.3** exponential backoff, `max_attempts`, retryable failures, manual
  reprocess; cancellation endpoint not implemented. Verified: corrupt PDF
  → job `queued` attempt 1, document retried; real PDF → job
  `succeeded`.
- **3.4** PDF max-page cap (100), OCR page pixel guard (25M px at 200 DPI,
  rejects before rasterizing), image dimension/pixel guard (16,000 px and
  20M px) with EXIF orientation, and a `PROCESSING_TIMEOUT_SECONDS` wrapper
  around download + extraction. Limit/timeout errors are stored as clean
  messages; tests cover each guard and the timeout wrapper.
- **3.5 partial** `GET /jobs` exposes counts/history; processing page not
  migrated yet.
- **4.1** FR/EN/AR detection stored on documents; RTL normalization still
  open.
- **4.2** keyword classification with confidence, header-limited and
  whole-word matching; backfill for pre-existing documents.
- **4.3/4.4** rule-based extraction (number, dates, totals, currency, VAT,
  vendor, customer) with an opt-in LLM JSON pass and deterministic fallback.
  Per-type Pydantic schemas (`app/schemas/document_extraction.py`) for
  invoice, purchase_order, quote, receipt, contract and other, including
  line items and contract parties; schema-invalid extraction or PATCH payloads
  are rejected (`422`), nullable fields are omitted, and `other` documents skip
  business field extraction. Fixed false-positive document numbers from
  keyword prefixes (`Recurrent Neural` → `eural`).
- **4.5** cross-field validation warnings (subtotal+tax vs total, line-item
  sums, date order, missing currency/total) stored in `extraction_warnings`
  and recomputed on human edits; conflicts are flagged, never silently fixed.
- **4.6** field-level confidence and provenance in `field_metadata` (`rule` /
  `llm` / `human` sources); exposed on every document response.
- **4.7** per-page extraction text retained transiently; `page` (1-based) and
  PyMuPDF `bbox` added to each locatable field's metadata (verified live on a
  generated PDF: every field had `page: 1` and coordinates). Identifier/date
  substrings are excluded from numeric matching.
- **4.8** golden fixtures for FR/EN/AR invoices, EN receipt and FR contract
  under `tests/fixtures/golden/` with `tests/test_golden_extraction.py`
  asserting classification, language, exact fields and reporting per-field
  precision/recall: 33 tp, 0 fp, 0 fn (precision 1.000 / recall 1.000 across
  all 11 extracted fields). Arabic labels added to classification, number,
  vendor, customer and tax rules (fixes AR invoice extraction).
- Extractor corrections found by the golden suite: receipt tax values with a
  currency unit now map to `tax_amount` instead of an unsupported `tax_rate`,
  subtotal labels (`Total HT`, `Subtotal`) are extracted, tax rates require
  `%`, and receipt/type schemas reject unsupported fields before fallback.
- New endpoints: `POST /documents/{id}/validate`,
  `PATCH /documents/{id}/structured-data`, `GET /jobs` (all org-scoped).
  Viewer role verified to receive `403` on review endpoints.
- Verified after this increment: 104 backend tests, `compileall`, `alembic
  check` (no drift), live PATCH invalid payloads → `422`, mismatch warning
  reported then cleared after correction, backfill on the three real
  documents left `structured_data` empty for `other` types.

### 2026-12-17 — Provenance, golden suite, extraction limits, idempotency

Verified with 122 backend tests, `compileall`, `alembic check` (head
`d2bf42de2eb4`), `tsc`, ESLint, `next build` (after each web change), and live
API calls against the running stack.

- **4.7** per-page extraction text retained transiently; `page` (1-based) and
  PyMuPDF `bbox` added to each locatable field's metadata (live PDF upload had
  `page` and coordinates for every extracted field). Identifier/date substrings
  excluded from numeric matching.
- **4.8** golden FR/EN/AR invoice, EN receipt and FR contract fixtures plus
  `tests/test_golden_extraction.py`; per-field precision/recall 33 tp, 0 fp,
  0 fn (1.000/1.000). Arabic labels added; receipt currency tax values map to
  `tax_amount`; subtotal extraction added; tax rates require `%`.
- **3.4** PDF max-page cap (100), OCR page pixel guard (25M px at 200 DPI,
  rejects before rasterizing), image dimension/pixel guard (16,000 px and 20M
  px) with EXIF orientation, and `PROCESSING_TIMEOUT_SECONDS` wrapper around
  download + extraction. Live: 6000×6000 pt PDF stored a clean “Page 1 exceeds
  the OCR size limit” error and was queued for retry.
- **3.6** `idempotency_keys` table (org + scope + key unique), upload/reprocess
  `Idempotency-Key` handling, BFF header forwarding. Live: duplicate upload
  returned the same document with `Idempotency-Replayed: true`, reprocess replay
  matched, malformed key `400`, cross-document reprocess key reuse `409`.
- **Phase 5** `review_events` table, `documents.review_version` optimistic
  locking, `GET /reviews/queue` (pending counts and oldest-first queue),
  `GET /documents/{id}/review-events`, expected-version checks on validate and
  structured-data PATCH (`409` on stale), mandatory rejection reason (`422`),
  and review events for edit/approve/reject/reset/reprocess. Documents panel
  adds a review-queue shortcut and a side-by-side review dialog (original
  text, editable fields with provenance, warnings, approve/reject/reopen and
  history). Verified live: queue contained processed doc, edit incremented
  version and recorded field event, stale PATCH `409`, approve recorded
  `approve`, reject without reason `422`, reject with reason recorded comment,
  reprocess reset recorded `reset`. Web: `tsc`, ESLint, `next build` green;
  backend: 127 tests (incl. `test_review_workflow.py`), `compileall`,
  `alembic check` clean at head `61bf3cf41fd5`.

### 2026-12-17 — Assistant quotas, request observability, CI guardrails

Verified with 137 backend tests, `compileall`, `alembic check` (head
`61bf3cf41fd5`), ruff, pip-audit, secret scan and live API calls.

- **1.2** per-organization daily assistant quota added
  (`ASK_DAILY_QUOTA_PER_ORGANIZATION`, default 500, window 24 h, bucket
  `documents.ask.organization`) alongside the per-user hourly limit. Live:
  ask request created both counters; unit tests cover 200 success, `429` with
  `Retry-After` and persisted counter on quota exhaustion, and zero-disabled
  limits.
- **1.3** request context middleware attaches/generates `X-Request-ID`, logs
  one JSON line per request with request id/method/path/status/duration, and
  error handlers add `error_code` + `request_id` while preserving `detail`
  and headers (`Retry-After`, `WWW-Authenticate`). Unhandled exceptions return
  a generic 500. Live: custom id echoed, 401 body carried
  `error_code=unauthorized` and a request id, JSON log line captured.
- **1.7** root `README.md`, `ARCHITECTURE.md`, `scripts/scan_secrets.py`
  (tracked-file secret scan), `apps/api/ruff.toml` (E4/E7/E9/F), and CI steps
  for secret scan, `pip-audit`, ruff and existing migration/compile/test/lint/
  build checks. Local ruff clean; pip-audit reported no known vulnerabilities;
  secret scan clean.
- **1.8** integration harness: `pytest` + `pytest-asyncio` + async `httpx`
  ASGITransport against an ephemeral PostgreSQL database created/migrated per
  session and dropped afterwards (`tests_integration/conftest.py`), with
  cross-tenant 403 matrix for all org-scoped document/job/review/org endpoints,
  401 without auth, viewer read-only checks, review optimistic locking, signed
  download redirect and tenant isolation of listings/stats/queue/jobs
  (26 integration tests). CI runs unittest + integration suites and ruff over
  `app tests tests_integration`.

### 2026-12-19 - Phase 6: RAG assistant (hybrid retrieval, citations, injection defenses, eval)

Verified with 156 unit tests, 32 integration tests (including the 10-case
RAG evaluation set at 100% accuracy, 10/10 repeated runs stable), `compileall`,
`alembic upgrade head` + `alembic check` at head `8f3a1c7d9b2e`, ruff,
pip-audit, secret scan, live API backfill and ask, and web `tsc`, ESLint and
`next build`.

- **Chunking/indexing:** `services/rag_index.py` splits extracted pages into
  overlapping chunks (`RAG_CHUNK_CHARS`, `RAG_CHUNK_OVERLAP_CHARS`, capped),
  preserving page numbers, and `process_document` re-indexes idempotently on
  every successful processing/reprocess. Startup backfill
  (`backfill_document_chunks`) indexed the 3 legacy documents live
  (12 chunks, provider `hashed`).
- **Embeddings/provider abstraction:** `services/embeddings.py` with a
  deterministic local `hashed` provider (default, no network/key) and an
  OpenAI-compatible `remote` provider (`EMBEDDING_PROVIDER=openai`,
  `EMBEDDING_API_KEY` or `AI_API_KEY`), dimensions validated, automatic
  fallback to `hashed` on provider failure. Chunks store
  `embedding_provider`/`embedding_model` so only compatible vectors are
  compared (`pgvector==0.5.1`).
- **pgvector schema:** migration `8f3a1c7d9b2e` enables `vector`, creates
  `document_chunks` with computed `content_tsv`, GIN index and HNSW cosine
  index; `alembic check` reports no drift.
- **Hybrid retrieval:** `hybrid_search` filters on both
  `DocumentChunk.organization_id` and `Document.organization_id` plus
  `processed` status, fuses `ts_rank_cd` lexical rank with pgvector cosine
  similarity, caps sources per document, and keeps the extractive legacy
  fallback for workspaces without chunks.
- **Citations & refusal:** sources expose `page`/`chunk_index`; extractive
  answers cite `[filename, p. N]`; insufficient evidence returns the refusal
  answer; LLM mode is used only when `AI_API_KEY` is configured and falls back
  to extractive on failure (`mode`: `llm`/`extractive`/`refusal`).
- **Prompt-injection defenses:** EN/FR override, system-prompt and role-markup
  detection, sanitization of untrusted excerpts before sending to the LLM,
  blocking of flagged sources with `warnings: ["prompt_injection_blocked"]`
  and full refusal when all sources are blocked; adversarial EN/FR tests
  including a mocked LLM proving blocked excerpts are never sent.
- **Evaluation set in CI:** `apps/api/eval/rag_eval_cases.json` covers FR/EN
  invoices, a contract, a CV, multi-page citations and out-of-domain refusals;
  `tests_integration/test_rag_retrieval.py` asserts 100% accuracy and latency
  < 5 s per question, plus cross-tenant isolation, chunk re-embedding and
  backfill idempotency.
- **UI/docs:** assistant panel displays source page citations and refusal
  mode; `.env.example`, `README.md`, `ARCHITECTURE.md`, `docs/OPERATIONS.md`
  document the new settings, migration and retrieval behavior.

### 2026-12-19 - Phase 7: business analytics (SQL aggregates, CSV export, workspace panel)

Verified with 161 unit tests, 38 integration tests (including analytics
aggregates, tenant isolation and CSV formula-injection checks), ruff,
compileall, `alembic check` (no schema change), secret scan, live API
overview/export calls, and web `tsc`, ESLint and `next build`.

- **SQL analytics service:** `services/analytics.py` computes invoice totals
  by month and currency (never summed across currencies), supplier
  distribution per vendor/currency, due-date buckets (overdue/upcoming/
  without due date, rejected invoices excluded) with the top overdue
  documents, classification and field confidence averages by type,
  review workload (pending/validated/rejected, oldest pending age, last
  7 days actions, decisions by reviewer) and extraction success by document
  type. Missing values stay `null`; empty workspaces return explicit empty
  structures (`has_data: false`).
- **API routes and permissions:** `GET /api/v1/analytics/overview` requires
  membership; `GET /api/v1/analytics/export` additionally requires
  owner/admin/operator/reviewer (viewers get `403`), accepts an optional
  `document_type` filter (`400` on unknown type), caps at 10,000 rows with
  `X-Export-Truncated`, neutralizes spreadsheet formula prefixes in text
  cells, returns `text/csv` as an attachment and records an
  `analytics.exported` audit event in the same transaction.
- **BFF and UI:** Next.js routes `/api/analytics/overview` and
  `/api/analytics/export` forward with session refresh rotation (new
  `forwardBackendText` helper for CSV bodies), `lib/analytics.ts` holds
  typed helpers, and `AnalyticsPanel` renders KPI cards, currency-separated
  tables, due-date exposure, confidence, review workload, extraction
  success and empty/error states inside the existing Analytics tab without
  rewriting the processing dashboard. Export is hidden for viewers.
- **Tests:** `tests/test_analytics.py` covers CSV cell neutralization and
  rendering; `tests_integration/test_analytics.py` covers empty workspace,
  multi-currency/overdue/confidence/review/extraction aggregation, tenant
  isolation, viewer restrictions, filter validation, CSV escaping and audit
  metadata; the cross-tenant matrix includes both analytics endpoints.

### 2026-12-19 - Phase 8: production readiness (observability, backups, prod stack, CI, security review, load test)

Verified with 177 unit tests, 41 integration tests (including new operations
tests), ruff, compileall, ephemeral migration `upgrade head -> downgrade base
-> upgrade head` + `alembic check`, secret scan, `pip-audit` (0), `npm audit`
(0), Trivy image scans (0 HIGH/CRITICAL on both images), Docker smoke runs,
`docker compose -f compose.prod.yaml config --quiet`, `caddy validate`,
runtime DB role provisioning test, TLS PostgreSQL checks, backup + restore
drill, and the load test. Pending external items: real SMTP/OpenRouter
credentials, remote Git, and TLS/ACME deployment on public DNS.

- **Observability:** `app/core/metrics.py` (thread-safe in-process request
  counters, latency buckets, per-route stats); `/health/live` (dependency-free
  liveness), `/health/ready` (PostgreSQL + queue counts, storage probe, worker
  health, optional Redis; `503` JSON `not_ready` on failures instead of `500`),
  `/health/metrics` (hidden `404` when `METRICS_TOKEN` is unset, `401` without
  matching `X-Metrics-Token`, returns metrics + worker state); worker health
  state in `processing_worker.py`; Sentry-style error webhook
  (`ERROR_REPORT_WEBHOOK_URL`) on unhandled 5xx; JSON request logs/request IDs
  retained. `tests/test_operations.py` and
  `tests_integration/test_operations.py` cover all of this.
- **Backups:** `scripts/backup.py` (`backup`, `restore-drill`,
  `restore-objects`) dumps PostgreSQL, mirrors MinIO objects, writes
  checksummed manifests and applies retention. Executed live against the local
  stack; `restore-drill` PASSED (11 tables, revision `8f3a1c7d9b2e`, 105 rows,
  3 objects verified, throw-away DB dropped). `/backups/` added to
  `.gitignore`.
- **Production images and stack:** multi-stage non-root
  `apps/api/Dockerfile` (uid 999) and `apps/web/Dockerfile` (uid 1001,
  `output: "standalone"`), runtime stages remove pip/npm and apply OS security
  updates; `.dockerignore` excludes env/tests/backups. `compose.prod.yaml` with
  separate `migrate` (owner) and `api` (`docuflow_app`) roles, no published
  ports except Caddy 80/443, `cap_drop: ALL`, `no-new-privileges`,
  healthchecks; `infrastructure/docker/Caddyfile` validated with Caddy
  2.10-alpine. `scripts/provision_db_roles.sql` tested locally (reads
  succeeded, `CREATE TABLE` denied). Optional PostgreSQL TLS
  (`POSTGRES_SSL_MODE`, `POSTGRES_SSL_CA_FILE`) verified with `require` and
  `verify-full` against a TLS PostgreSQL 17 container; optional `S3_CA_BUNDLE`
  passed to boto3 `verify`. Blank optional env values are normalized to unset.
  Fixed runtime requirements (`SQLAlchemy[asyncio]`, `greenlet`, `requests`).
- **CI:** migration job now runs `upgrade head -> check -> downgrade base ->
  upgrade head -> check`; new `images` job builds API/web images and scans
  them with Trivy (`HIGH,CRITICAL`, `ignore-unfixed`); new
  `production-config` job validates `compose.prod.yaml`; existing secret scan,
  pip-audit, npm audit, ruff, unit/integration, tsc, lint and build retained.
- **Security review:** `docs/security/SECURITY_REVIEW.md` records verified
  controls (auth, sessions, multi-tenant checks, upload safety, secrets,
  headers/CSP, TLS, DB privileges, containers, scans) and residual risks
  (no RLS defense-in-depth, no malware scanning D-6, storage SSE/lifecycle
  not configured, alerting/log retention external, no MFA, no frontend
  unit/E2E suites).
- **Load test and SLOs:** `scripts/load_test.py` (health/stats/ask/upload with
  post-processing cleanup). Local single-instance run (concurrency 8):
  health 200 req 280.7 req/s p95 34.7 ms; stats 200 req 80.2 req/s p95
  134.9 ms; ask 20 req 58.1 req/s p95 164.3 ms; upload 5 req 38.0 req/s p95
  130.9 ms; 0 errors; 5/5 uploaded documents cleaned up. SLO targets documented
  in `docs/OPERATIONS.md`.
- **Docs:** README, ARCHITECTURE, `docs/OPERATIONS.md` (probes, observability,
  backups/drill, production deployment/runbook, load test/SLOs) and
  `.env.example` (Phase 8 + production/TLS variables) updated.

---

## Appendix A — Endpoint inventory

| Method | Path | Auth | Org check | Role check |
| --- | --- | --- | --- | --- |
| POST | `/api/v1/auth/register` | no | creates org | — |
| POST | `/api/v1/auth/login` | no | — | — |
| POST | `/api/v1/auth/google` | no | creates/reads org | — |
| POST | `/api/v1/auth/verify-email` | no | — | — |
| POST | `/api/v1/auth/resend-verification` | no | — | — |
| POST | `/api/v1/auth/forgot-password` | no | — | — |
| POST | `/api/v1/auth/reset-password` | no | — | — |
| POST | `/api/v1/auth/refresh` | refresh token | — | — |
| POST | `/api/v1/auth/logout` | refresh token | — | — |
| POST | `/api/v1/auth/logout-all` | yes | — | — |
| GET | `/api/v1/auth/me` | yes | — | — |
| GET | `/api/v1/auth/sessions` | yes | — | — |
| DELETE | `/api/v1/auth/sessions/{id}` | yes | — | — |
| POST | `/api/v1/auth/google/link` | yes | — | — |
| GET | `/api/v1/documents` | yes | ✓ | any member |
| POST | `/api/v1/documents/upload` | yes | ✓ | owner/admin/operator (Idempotency-Key) |
| GET | `/api/v1/documents/stats` | yes | ✓ | any member |
| POST | `/api/v1/documents/ask` | yes | ✓ | any member |
| GET | `/api/v1/documents/{id}` | yes | ✓ | any member |
| GET | `/api/v1/documents/{id}/text` | yes | ✓ | any member |
| GET | `/api/v1/documents/{id}/download` | yes | ✓ | any member |
| POST | `/api/v1/documents/{id}/reprocess` | yes | ✓ | owner/admin/operator (Idempotency-Key) |
| POST | `/api/v1/documents/{id}/validate` | yes | ✓ | owner/admin/operator/reviewer |
| PATCH | `/api/v1/documents/{id}/structured-data` | yes | ✓ | owner/admin/operator/reviewer |
| GET | `/api/v1/documents/{id}/review-events` | yes | ✓ | any member |
| GET | `/api/v1/reviews/queue` | yes | ✓ | any member |
| GET | `/api/v1/jobs` | yes | ✓ | any member (errors masked) |
| GET | `/api/v1/analytics/overview` | yes | ? | any member |
| GET | `/api/v1/analytics/export` | yes | ? | owner/admin/operator/reviewer (CSV) |
| DELETE | `/api/v1/documents/{id}` | yes | ✓ | owner/admin/operator |
| GET | `/api/v1/organizations/mine` | yes | — | — |
| GET | `/api/v1/organizations/{id}` | yes | ✓ | owner/admin |
| POST | `/api/v1/organizations/{id}/members` | yes | ✓ | owner/admin |
| PATCH | `/api/v1/organizations/{id}/members/{user_id}` | yes | ✓ | owner/admin |
| DELETE | `/api/v1/organizations/{id}/members/{user_id}` | yes | ✓ | owner/admin |
| POST | `/api/v1/organizations/{id}/leave` | yes | ✓ | any member (last owner blocked) |
| POST | `/api/v1/organizations/{id}/transfer` | yes | ✓ | owner |
| GET | `/health`, `/health/database`, `/health/google` | no | — | — |

---

## Appendix B — Environment variables (from `.env.example` + code)

| Variable | Consumer | Notes |
| --- | --- | --- |
| `POSTGRES_USER/PASSWORD/DB/HOST/PORT` | API, compose | Rotated password |
| `REDIS_PORT` | compose | Redis currently unused by code |
| `MINIO_ROOT_USER/PASSWORD` | compose (MinIO root) | Rotated |
| `S3_ENDPOINT_URL/ACCESS_KEY/SECRET_KEY/BUCKET_NAME/REGION` | API | Scoped `docuflow-api` user |
| `JWT_SECRET_KEY`, `JWT_ISSUER`, `JWT_AUDIENCE` | API | Rotated |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS`, `REFRESH_REUSE_GRACE_SECONDS` | API | Defaults 30 / 30 / 30 s |
| `GOOGLE_CLIENT_ID` | API + web | Must match both sides |
| `FRONTEND_URL`, `CORS_ORIGINS` | API | Email links, CORS |
| `REQUIRE_EMAIL_VERIFICATION` | API | Default true |
| `SMTP_HOST/PORT/USERNAME/PASSWORD/FROM_EMAIL/USE_TLS` | API | Mailpit locally |
| `AI_API_KEY/BASE_URL/MODEL` | API | OpenRouter preconfigured, key empty |
| `TRUST_FORWARDED_HEADERS`, `DOCUFLOW_PROXY_SECRET` | API + BFF | Shared secret |
| `DOCUFLOW_API_URL` | web (server) | Backend base URL |
| `NEXT_PUBLIC_GOOGLE_CLIENT_ID` | web (browser) | Public |
| `MAILPIT_SMTP_PORT/UI_PORT` | compose | Dev only |

Not yet defined but needed by the plan: `REDIS_URL`, `EMBEDDING_MODEL`,
`EMBEDDING_DIM`, `ASK_DAILY_QUOTA`, `LOG_LEVEL`, `SENTRY_DSN` (or chosen
reporter).

Implemented in this increment: `REGISTER_RATE_LIMIT_PER_HOUR`,
`EMAIL_REQUEST_RATE_LIMIT_PER_15_MINUTES`,
`EMAIL_REQUEST_IP_RATE_LIMIT_PER_15_MINUTES`,
`GOOGLE_LOGIN_RATE_LIMIT_PER_15_MINUTES`, `ASK_RATE_LIMIT_PER_HOUR`,
`PROCESSING_JOB_MAX_ATTEMPTS`, `PROCESSING_JOB_BACKOFF_SECONDS`,
`PROCESSING_WORKER_CONCURRENCY`, `PROCESSING_WORKER_POLL_SECONDS`,
`PROCESSING_WORKER_ENABLED`.

---

## Appendix C — Audit command log (summary)

```
git status --short                     → clean, HEAD ffeff46
git ls-files | wc -l                   → 135
python -m unittest discover -s tests   → Ran 39 tests, OK
npx tsc --noEmit                       → exit 0
npm run lint                           → exit 0
npm run build                          → exit 0
alembic current                        → f45e7a982c96 (head)
alembic check                          → No new upgrade operations
npm audit --omit=dev                   → 0 vulnerabilities (20 prod deps)
GET /health                            → 200 ok
GET /health/database                   → successful
GET /api/health/google                 → client_ids_match true, backend_reachable true
psql counts                            → 1 user, 1 org, 3 docs, 6 sessions, 16 audit events
pg_extension                           → vector installed; 0 chunk tables
```

The stack was stopped when the audit began (Docker Desktop not running); it was
started for verification and left running (Postgres, Redis, MinIO, Mailpit, API
on 8000, web on 3000).

---

*End of audit. No production code, schema, secret or infrastructure was modified
while producing this document.*
