
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Document(Base):
    __tablename__ = "documents"

    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded', 'processing', 'processed', 'failed')",
            name="valid_document_status",
        ),
        Index("ix_documents_organization_created", "organization_id", "created_at"),
        Index(
            "ix_documents_organization_type",
            "organization_id",
            "document_type",
        ),
        Index(
            "ix_documents_organization_validation",
            "organization_id",
            "validation_status",
        ),
        CheckConstraint(
            "validation_status IN ('unvalidated', 'validated', 'rejected')",
            name="valid_document_validation_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="uploaded",
    )

    # Filled by the background extraction pipeline (see
    # app.services.document_processing). All nullable: a document that
    # has not been processed yet simply has no values.
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    word_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extraction_method: Mapped[str | None] = mapped_column(
        String(20), nullable=True
    )
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Document intelligence (see app.services.document_intelligence).
    # Classification and structured fields are best-effort: a document
    # whose extraction succeeded is still usable without them.
    document_type: Mapped[str | None] = mapped_column(
        String(40), nullable=True
    )
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    classification_confidence: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    structured_data: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True
    )

    # Human validation workflow, independent from extraction status.
    # "unvalidated" (default) -> "validated" | "rejected".
    validation_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="unvalidated",
        server_default="unvalidated",
    )
    validated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    validated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Optimistic locking for human review: every validation decision or
    # structured-data edit increments this value and records a ReviewEvent.
    review_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Cross-field validation findings (list of dicts) and per-field
    # provenance/confidence metadata (field -> {source, confidence}).
    extraction_warnings: Mapped[list | None] = mapped_column(
        JSONB, nullable=True
    )
    field_metadata: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    organization = relationship("Organization")
    uploader = relationship("User", foreign_keys=[uploaded_by])
