# DocuFlow AI

DocuFlow AI is a multi-tenant document intelligence workspace. Teams upload
PDF, JPEG and PNG documents; the API extracts text (PyMuPDF, with OCR for
scans), classifies them, extracts validated business fields, and lets reviewers
approve, reject or correct them with a full history. An assistant answers
questions grounded in the workspace's documents using hybrid retrieval
(PostgreSQL full-text search + pgvector embeddings), page citations and
prompt-injection defenses. Business analytics aggregate extracted invoice
totals by month and currency, supplier distribution, due-date exposure,
confidence, review workload and extraction success by type, with CSV export
for reviewer roles.

## Repository layout

```
apps/api        FastAPI + SQLAlchemy + Alembic backend and processing worker
apps/web        Next.js app router frontend with BFF route handlers
docs            Runbook and operational notes
scripts         Maintenance and CI helper scripts
evaluation      Extraction fixtures and evaluation helpers
compose.yaml    Local PostgreSQL (pgvector), MinIO and Mailpit stack
```

## Quick start (local)

1. Copy `.env.example` to `.env` and fill local secrets.
2. Start infrastructure: `docker compose up -d`.
3. Backend:

   ```powershell
   cd apps/api
   .\.venv\Scripts\python.exe -m alembic upgrade head
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

4. Frontend:

   ```powershell
   cd apps/web
   npm install
   npm run dev
   ```

5. Run backend tests:
   `cd apps/api; .\.venv\Scripts\python.exe -m unittest discover -s tests`.
   Integration tests use an ephemeral PostgreSQL database and require the
   compose stack to be running:
   `.\.venv\Scripts\python.exe -m pytest -q tests_integration`.
6. Run frontend checks: `npx tsc --noEmit`, `npm run lint`, `npm run build`.

## Documentation

- `docs/OPERATIONS.md` - environments, secrets, review workflow, migrations,
  observability, backups/restore drill, production deployment, load test/SLOs
- `docs/DEPLOY_PORTFOLIO.md` - free portfolio deployment (Vercel + Render +
  Neon + Backblaze B2), limitations and walkthrough
- `ARCHITECTURE.md` - components, data model, operations topology, security boundaries
- `docs/security/SECURITY_REVIEW.md` - Phase 8 security review and residual risks
- `DOCUFLOW_ENGINEERING_ROADMAP.md` - delivery plan and verification log
- `.env.example` - configuration reference (never commit real `.env`)

## Production and operations commands

```powershell
# Backup + verify (see docs/OPERATIONS.md for prerequisites and restore)
apps\api\.venv\Scripts\python.exe scripts\backup.py backup --keep 14
apps\api\.venv\Scripts\python.exe scripts\backup.py restore-drill --backup backups\docuflow-backup-<timestamp>

# Provision MinIO bucket + least-privilege API user (idempotent; local or --env-file .env.production)
apps\api\.venv\Scripts\python.exe scripts\provision_minio.py

# Smoke load test (health, stats, ask, upload with cleanup)
apps\api\.venv\Scripts\python.exe scripts\load_test.py --session-file session.json --organization-id <org-id> --scenarios health,stats,ask,upload --upload-file fixture.pdf

# Production-like stack (validated config; requires production secrets)
docker compose --env-file .env.production -f compose.prod.yaml config --quiet
docker compose --env-file .env.production -f compose.prod.yaml up -d db minio
apps\api\.venv\Scripts\python.exe scripts\provision_minio.py --env-file .env.production
docker compose --env-file .env.production -f compose.prod.yaml up -d --build
```

Probes: `/health/live` (liveness), `/health/ready` (dependencies + worker),
`/health/metrics` (requires `X-Metrics-Token: $METRICS_TOKEN`).

## Security rules

- Never commit real secrets; CI runs a secret scan, dependency audit and lint.
- Browser calls go through Next.js BFF routes; the API verifies membership and
  role on every organization-scoped request.
- Storage files stay private behind short-lived signed URLs.
