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

## Google Sign-In

Authorize the exact frontend origins in Google Cloud Console
(`Authorized JavaScript origins`): `http://localhost:3000` in development and
the production domain. Without this, Google Identity returns an origin error
before the API is called.

## Audit log

Security-relevant events are stored in `audit_events` (`event_type`,
`actor_user_id`, `target_user_id`, `organization_id`, `metadata_json`,
`created_at`). Covered events include registration, login success/failure,
lockout, email verification, password reset, logout, refresh-token reuse and
organization membership changes.

## Workspace switching

The active workspace is a client-side selection persisted by the dashboard;
every API call still sends an explicit `organization_id` and the backend
re-checks membership and role server-side. There is therefore no server-side
"current organization" state to drift between sessions.
