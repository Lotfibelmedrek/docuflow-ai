# DocuFlow AI

[![CI](https://github.com/Lotfibelmedrek/docuflow-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Lotfibelmedrek/docuflow-ai/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-docuflow--aiproject.vercel.app-2563eb)](https://docuflow-aiproject.vercel.app)

**Live demo:** https://docuflow-aiproject.vercel.app

**API health:** https://docuflow-api-ti2d.onrender.com/health/live

> Public portfolio demo running on free tiers (Vercel + Render + Neon +
> Backblaze B2). The free Render API sleeps after 15 minutes of inactivity, so
> the first request can take 30–60 seconds to wake up. Use a PDF under 4 MB
> when trying the upload flow.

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

## Highlights

- **Google sign-in** with verified Google ID tokens, JWT sessions with refresh
  rotation and reusable-token detection.
- **Impactful document intake**: PDF/JPEG/PNG upload, PyMuPDF text extraction,
  RapidOCR fallback for scanned pages, PDF safety limits and extraction warnings.
- **AI document understanding**: deterministic classification and field
  extraction, upgraded with an OpenAI-compatible LLM when configured, with
  structured-output validation and graceful fallback.
- **Grounded assistant**: hybrid lexical + vector retrieval, page citations,
  prompt-injection filtering, quotas/rate limits and automatic fallback to
  extractive answers if the LLM provider is unavailable.
- **Review workflow**: approve/reject/correct fields, version history, audit
  trail, role-based access control and CSV analytics export.
- **Production-minded operations**: health/readiness probes, structured JSON
  logs, metrics endpoint, durable processing jobs, secret scanning and CI
  (tests, integration tests, lint, type-check, container scans).

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js App Router, React, TypeScript, BFF route handlers |
| Backend | FastAPI, SQLAlchemy (async), Alembic, Pydantic |
| Database | PostgreSQL + pgvector (Neon in the live demo) |
| Storage | S3-compatible object storage (Backblaze B2 in the live demo) |
| AI assistant | OpenAI-compatible chat completions (Groq `openai/gpt-oss-120b` in the live demo) with extractive fallback |
| Embeddings | Local deterministic hashed embeddings by default; OpenAI-compatible provider optional |
| OCR / extraction | PyMuPDF + RapidOCR (ONNX Runtime) |
| Auth | Google Identity Services + JWT sessions |
| Deployment | Vercel (web), Render Free (Docker API), Neon Free, Backblaze B2 Free |
| CI | GitHub Actions: unit + integration tests, ruff, tsc, ESLint, secret scan, image build + Trivy, compose validation |

## Architecture

```text
Browser
   │ HTTPS
   ▼
Vercel Hobby — apps/web (Next.js, BFF routes /api/*)
   │ HTTPS
   ▼
Render Free — apps/api (FastAPI + in-process OCR/RAG worker)
   ├── Neon Free — PostgreSQL + pgvector
   ├── Backblaze B2 — S3-compatible document storage
   └── Groq API — optional LLM answer generation (OpenAI-compatible)
```

- Browser calls go through Next.js BFF routes; the API verifies membership and
  role on every organization-scoped request.
- Document files stay private behind short-lived signed URLs.
- The in-process worker handles OCR/extraction/embedding jobs; no separate
  worker service is required for the portfolio deployment.

More detail: [ARCHITECTURE.md](ARCHITECTURE.md) and
[docs/DEPLOY_PORTFOLIO.md](docs/DEPLOY_PORTFOLIO.md).

## Screenshots

Add portfolio screenshots under `docs/screenshots/` (login, dashboard with an
uploaded document, assistant answer with sources) and reference them here:

```markdown
![Login](docs/screenshots/login.png)
![Dashboard](docs/screenshots/dashboard.png)
![AI Assistant](docs/screenshots/assistant.png)
```

## Repository layout

```
apps/api        FastAPI + SQLAlchemy + Alembic backend and processing worker
apps/web        Next.js app router frontend with BFF route handlers
docs            Runbook, deployment guide, portfolio notes and operations notes
scripts         Maintenance and CI helper scripts
evaluation      Extraction fixtures and evaluation helpers
compose.yaml    Local PostgreSQL (pgvector), MinIO and Mailpit stack
render.yaml     Render Blueprint for the free portfolio API deployment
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

- `docs/DEPLOY_PORTFOLIO.md` - free portfolio deployment (Vercel + Render +
  Neon + Backblaze B2), limitations and walkthrough
- `docs/PORTFOLIO.md` - ready-to-use project pitch, talking points and demo checklist
- `docs/OPERATIONS.md` - environments, secrets, review workflow, migrations,
  observability, backups/restore drill, production deployment, load test/SLOs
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
