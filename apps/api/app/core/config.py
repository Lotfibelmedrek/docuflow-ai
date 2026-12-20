
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_CONFIG_PARENTS = Path(__file__).resolve().parents
PROJECT_ROOT = (
    _CONFIG_PARENTS[4] if len(_CONFIG_PARENTS) > 4 else _CONFIG_PARENTS[-1]
)


class Settings(BaseSettings):
    # PostgreSQL
    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433
    # Optional TLS for PostgreSQL connections: disable, require, verify-ca or
    # verify-full. verify-ca/verify-full use postgres_ssl_ca_file when set.
    postgres_ssl_mode: str = "disable"
    postgres_ssl_ca_file: str | None = None

    # Google Identity
    google_client_id: str

    # DocuFlow JWT
    jwt_secret_key: SecretStr
    jwt_issuer: str = "docuflow-ai"
    jwt_audience: str = "docuflow-ai-users"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30
    refresh_reuse_grace_seconds: int = 30

    # Email verification and password reset
    frontend_url: str = "http://localhost:3000"
    email_verification_expire_hours: int = 24
    password_reset_expire_minutes: int = 60
    require_email_verification: bool = True

    # SMTP delivery. When smtp_host is empty, emails are logged instead.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str = "no-reply@docuflow.ai"
    smtp_use_tls: bool = True

    # Login protection
    login_max_attempts: int = 5
    login_ip_max_attempts: int = 25
    login_lockout_minutes: int = 15

    metrics_token: SecretStr | None = None
    error_report_webhook_url: str | None = None
    readiness_timeout_seconds: float = 3.0
    redis_url: str | None = None

    # Abuse protection for endpoints that send email or call the LLM.
    # Counters are stored in PostgreSQL (table rate_limit_counters).
    # Set a limit to 0 to disable that specific limit.
    register_rate_limit_per_hour: int = 10
    email_request_rate_limit_per_15_minutes: int = 3
    email_request_ip_rate_limit_per_15_minutes: int = 15
    google_login_rate_limit_per_15_minutes: int = 30
    ask_rate_limit_per_hour: int = 60
    ask_daily_quota_per_organization: int = 500

    # Durable document-processing jobs. Jobs are stored in PostgreSQL and
    # executed by the in-process worker started with the API. A separate
    # worker process can reuse the same job service later.
    processing_job_max_attempts: int = 3
    processing_job_backoff_seconds: int = 30
    processing_worker_concurrency: int = 1
    processing_worker_poll_seconds: float = 2.0
    processing_worker_enabled: bool = True

    # Extraction safety limits: oversized or pathological inputs fail
    # cleanly instead of exhausting memory or worker slots.
    processing_timeout_seconds: int = 120
    pdf_max_pages: int = 100
    pdf_page_max_pixels: int = 25_000_000
    image_max_pixels: int = 20_000_000

    # Comma-separated list of allowed browser origins for the API.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Trust X-Forwarded-For / X-Real-IP only when the direct peer is a
    # loopback or private-network proxy (the Next.js BFF, a reverse
    # proxy, or a container network) and it presents the shared
    # proxy secret below.
    trust_forwarded_headers: bool = True
    docuflow_proxy_secret: SecretStr | None = None

    # Silo / S3 Storage
    s3_endpoint_url: str = "http://127.0.0.1:9000"
    s3_access_key: str
    s3_secret_key: SecretStr
    s3_bucket_name: str = "docuflow-documents"
    s3_region: str = "us-east-1"
    # Optional CA bundle path for HTTPS MinIO/S3 endpoints with a private CA.
    s3_ca_bundle: str | None = None

    # AI Assistant. Without an API key the assistant falls back to
    # extractive search over already-extracted document text.
    ai_api_key: SecretStr | None = None
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"

    # RAG embeddings and retrieval. The default "hashed" provider is a
    # deterministic local feature-hashing fallback (no network/key). Set
    # EMBEDDING_PROVIDER=openai and EMBEDDING_API_KEY for a hosted model;
    # output dimensions must match EMBEDDING_DIM (vector column size).
    embedding_provider: str = "hashed"
    embedding_dim: int = 1024
    embedding_model: str = "BAAI/bge-m3"
    embedding_api_key: SecretStr | None = None
    embedding_base_url: str | None = None
    embedding_timeout_seconds: int = 30
    rag_chunk_chars: int = 900
    rag_chunk_overlap_chars: int = 120
    rag_max_chunks_per_document: int = 200
    rag_max_sources: int = 6
    rag_vector_min_similarity: float = 0.28
    rag_min_score: float = 0.1

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator(
        "smtp_host",
        "smtp_username",
        "smtp_password",
        "ai_api_key",
        "embedding_api_key",
        "embedding_base_url",
        "docuflow_proxy_secret",
        "metrics_token",
        "error_report_webhook_url",
        "redis_url",
        "postgres_ssl_ca_file",
        "s3_ca_bundle",
        mode="before",
    )
    @classmethod
    def _blank_optional_to_none(cls, value: object) -> object:
        """Treat empty environment values (common in compose) as unset."""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("s3_access_key", "s3_secret_key", mode="before")
    @classmethod
    def _strip_s3_credential_whitespace(cls, value: object) -> object:
        """Remove stray surrounding/newline whitespace from pasted keys."""

        if isinstance(value, str):
            return "".join(value.split())
        return value

    @field_validator(
        "s3_endpoint_url",
        "s3_bucket_name",
        "s3_region",
        mode="before",
    )
    @classmethod
    def _strip_s3_setting_whitespace(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("ai_api_key", "embedding_api_key", mode="before")
    @classmethod
    def _strip_ai_secret_whitespace(cls, value: object) -> object:
        """Remove stray surrounding/newline whitespace from pasted API keys."""

        if isinstance(value, str):
            cleaned = "".join(value.split())
            return cleaned or None
        return value

    @field_validator("ai_base_url", "ai_model", mode="before")
    @classmethod
    def _strip_ai_setting_whitespace(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


settings = Settings()
