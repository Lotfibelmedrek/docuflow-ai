
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_user,
    get_membership,
    require_membership_role,
)
from app.api.v1.auth import client_ip
from app.core.database import get_db
from app.core.config import settings
from app.core.permissions import (
    DELETE_DOCUMENT_ROLES,
    PROCESSING_DETAILS_ROLES,
    UPLOAD_DOCUMENT_ROLES,
    VALIDATE_DOCUMENT_ROLES,
    has_any_role,
)
from app.models.document import Document
from app.models.membership import Membership
from app.models.review_event import ReviewEvent
from app.models.user import User
from app.services.audit_service import record_audit_event
from app.services.document_qa import ask_about_documents
from app.services.document_intelligence import (
    SUPPORTED_DOCUMENT_TYPES,
)
from app.schemas.document_extraction import (
    normalize_structured_data,
    schema_for,
)
from app.services.idempotency import (
    SCOPE_DOCUMENT_REPROCESS,
    SCOPE_DOCUMENT_UPLOAD,
    find_idempotent_document,
    normalize_idempotency_key,
    remember_idempotency_key,
)
from app.services.job_service import (
    enqueue_job,
    requeue_document_job,
)
from app.services.storage_service import get_s3_client
from app.services.throttling import (
    RateLimitExceeded,
    enforce_rate_limit,
)


router = APIRouter(prefix="/documents", tags=["Documents"])

MAX_FILE_SIZE = 15 * 1024 * 1024

ALLOWED_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
}


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    organization_id: uuid.UUID


class ValidationRequest(BaseModel):
    status: Literal["validated", "rejected", "unvalidated"]
    note: str | None = Field(default=None, max_length=1000)
    expected_version: int | None = Field(default=None, ge=0)


class StructuredDataRequest(BaseModel):
    document_type: str | None = Field(default=None, max_length=40)
    structured_data: dict[str, Any] = Field(default_factory=dict)
    expected_version: int | None = Field(default=None, ge=0)


def ensure_review_version(
    document: Document,
    expected_version: int | None,
) -> None:
    """Reject optimistic-locking conflicts from concurrent reviewers."""

    if (
        expected_version is not None
        and expected_version != document.review_version
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Document was changed by another reviewer; refresh and retry"
            ),
        )


def serialize_review_event(event: ReviewEvent) -> dict:
    return {
        "id": str(event.id),
        "document_id": str(event.document_id),
        "actor_user_id": (
            str(event.actor_user_id) if event.actor_user_id else None
        ),
        "action": event.action,
        "field_name": event.field_name,
        "previous_value": event.previous_value,
        "new_value": event.new_value,
        "comment": event.comment,
        "created_at": event.created_at.isoformat(),
    }


async def get_organization_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> tuple[Document, Membership]:
    membership = await get_membership(organization_id, user, db)

    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.organization_id == organization_id,
        )
    )

    document = result.scalar_one_or_none()

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    return document, membership


GENERIC_PROCESSING_ERROR = (
    "Processing failed. Retry the document to try again."
)


def serialize_document(
    document: Document,
    *,
    include_error_details: bool = False,
) -> dict:
    """Return the JSON representation of a document.

    Raw extraction errors can contain library internals or storage
    details, so they are only returned to organization administrators.
    """

    processing_error = document.processing_error

    if processing_error and not include_error_details:
        processing_error = GENERIC_PROCESSING_ERROR

    return {
        "id": str(document.id),
        "organization_id": str(document.organization_id),
        "uploaded_by": str(document.uploaded_by) if document.uploaded_by else None,
        "filename": document.filename,
        "content_type": document.content_type,
        "file_size": document.file_size,
        "status": document.status,
        "page_count": document.page_count,
        "word_count": document.word_count,
        "extraction_method": document.extraction_method,
        "text_preview": (
            document.extracted_text[:300]
            if document.extracted_text
            else None
        ),
        "document_type": document.document_type,
        "language": document.language,
        "classification_confidence": document.classification_confidence,
        "structured_data": document.structured_data,
        "extraction_warnings": document.extraction_warnings,
        "field_metadata": document.field_metadata,
        "validation_status": document.validation_status,
        "validated_by": (
            str(document.validated_by) if document.validated_by else None
        ),
        "validated_at": (
            document.validated_at.isoformat()
            if document.validated_at
            else None
        ),
        "review_version": document.review_version,
        "processing_error": processing_error,
        "processed_at": (
            document.processed_at.isoformat()
            if document.processed_at
            else None
        ),
        "created_at": document.created_at.isoformat(),
    }


def validate_file_signature(content: bytes, content_type: str) -> bool:
    if content_type == "application/pdf":
        return content.startswith(b"%PDF-")

    if content_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")

    if content_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")

    return False


def content_disposition(filename: str) -> str:
    """Build an injection-safe ``Content-Disposition`` header value.

    Quotes, backslashes, semicolons and control characters are removed so
    a crafted filename cannot terminate the header or inject another one.
    Non-ASCII names are also provided through RFC 5987 ``filename*``.
    """

    cleaned = "".join(
        character
        for character in filename
        if character.isprintable()
        and character not in '"\\;\r\n'
    ).strip()

    if not cleaned:
        cleaned = "document"

    ascii_fallback = (
        cleaned.encode("ascii", "ignore")
        .decode("ascii")
        .strip()
        or "document"
    )

    return (
        f'attachment; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{quote(cleaned, safe='')}"
    )


async def _delete_stored_object(client, storage_key: str) -> None:
    if client is None:
        return

    try:
        await run_in_threadpool(
            client.delete_object,
            Bucket=settings.s3_bucket_name,
            Key=storage_key,
        )
    except Exception:
        pass


def parse_idempotency_header(value: str | None) -> str | None:
    try:
        return normalize_idempotency_key(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    response: Response,
    organization_id: uuid.UUID = Form(...),
    file: UploadFile = File(...),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        UPLOAD_DOCUMENT_ROLES,
        "upload documents",
    )

    idempotency_key = parse_idempotency_header(idempotency_key)
    include_error_details = has_any_role(
        membership.role,
        PROCESSING_DETAILS_ROLES,
    )

    if idempotency_key is not None:
        existing = await find_idempotent_document(
            db,
            organization_id,
            SCOPE_DOCUMENT_UPLOAD,
            idempotency_key,
        )

        if existing is not None:
            response.status_code = status.HTTP_200_OK
            response.headers["Idempotency-Replayed"] = "true"
            return serialize_document(
                existing,
                include_error_details=include_error_details,
            )

    content_type = (file.content_type or "").lower()

    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only PDF, JPEG and PNG files are supported",
        )

    original_filename = (file.filename or "document").replace("\\", "/")
    filename = PurePosixPath(original_filename).name

    if not filename or len(filename) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename",
        )

    extension = ALLOWED_TYPES[content_type]

    if not filename.lower().endswith(extension):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File extension does not match its content type",
        )

    content = await file.read(MAX_FILE_SIZE + 1)

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded file is empty",
        )

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Maximum file size is 15 MB",
        )

    if not validate_file_signature(content, content_type):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file content does not match its declared type",
        )

    document_id = uuid.uuid4()
    storage_key = f"{organization_id}/{document_id}{extension}"

    client = None

    try:
        client = get_s3_client()

        await run_in_threadpool(
            client.put_object,
            Bucket=settings.s3_bucket_name,
            Key=storage_key,
            Body=content,
            ContentType=content_type,
        )

        document = Document(
            id=document_id,
            organization_id=organization_id,
            uploaded_by=user.id,
            filename=filename,
            storage_key=storage_key,
            content_type=content_type,
            file_size=len(content),
            status="uploaded",
        )

        db.add(document)
        await db.flush()

        await record_audit_event(
            db,
            "document.uploaded",
            actor_user_id=user.id,
            organization_id=organization_id,
            metadata={
                "document_id": str(document_id),
                "filename": filename,
                "content_type": content_type,
                "file_size": len(content),
                "ip_address": client_ip(request),
            },
        )

        await enqueue_job(
            db,
            document_id=document.id,
            organization_id=organization_id,
        )

        if idempotency_key is not None:
            remember_idempotency_key(
                db,
                organization_id=organization_id,
                scope=SCOPE_DOCUMENT_UPLOAD,
                key=idempotency_key,
                document_id=document.id,
                created_by=user.id,
            )
            await db.flush()

        await db.commit()
        await db.refresh(document)

        return serialize_document(document)

    except IntegrityError as exc:
        await db.rollback()
        await _delete_stored_object(client, storage_key)

        if idempotency_key is not None:
            existing = await find_idempotent_document(
                db,
                organization_id,
                SCOPE_DOCUMENT_UPLOAD,
                idempotency_key,
            )

            if existing is not None:
                response.status_code = status.HTTP_200_OK
                response.headers["Idempotency-Replayed"] = "true"
                return serialize_document(
                    existing,
                    include_error_details=include_error_details,
                )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document upload failed",
        ) from exc

    except Exception as exc:
        await db.rollback()
        await _delete_stored_object(client, storage_key)

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document upload failed",
        ) from exc


@router.post("/ask")
async def ask_documents(
    data: AskRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_membership(data.organization_id, user, db)

    rate_limits = (
        (
            "documents.ask.user",
            str(user.id),
            settings.ask_rate_limit_per_hour,
            60 * 60,
            "Too many assistant requests. Please try again later.",
        ),
        (
            "documents.ask.organization",
            str(data.organization_id),
            settings.ask_daily_quota_per_organization,
            24 * 60 * 60,
            "The daily assistant quota for this workspace was reached.",
        ),
    )

    for bucket, key, limit, window_seconds, message in rate_limits:
        try:
            await enforce_rate_limit(
                db,
                bucket=bucket,
                key=key,
                limit=limit,
                window_seconds=window_seconds,
            )
        except RateLimitExceeded as exc:
            # Persist the incremented counter before rejecting so repeated
            # over-quota requests cannot reset the fixed window.
            await db.commit()

            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=message,
                headers={
                    "Retry-After": str(exc.retry_after_seconds),
                },
            ) from exc

    await db.commit()

    return await ask_about_documents(
        db,
        data.organization_id,
        data.question.strip(),
    )


@router.get("/stats")
async def get_document_stats(
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_membership(organization_id, user, db)

    def count_status(value: str):
        return func.sum(case((Document.status == value, 1), else_=0))

    def count_method(value: str):
        return func.sum(
            case((Document.extraction_method == value, 1), else_=0)
        )

    row = (
        await db.execute(
            select(
                func.count(Document.id),
                count_status("uploaded"),
                count_status("processing"),
                count_status("processed"),
                count_status("failed"),
                func.coalesce(func.sum(Document.page_count), 0),
                func.coalesce(func.sum(Document.word_count), 0),
                func.coalesce(func.sum(Document.file_size), 0),
                count_method("ocr"),
                count_method("native"),
                count_method("mixed"),
                func.avg(
                    case(
                        (
                            Document.status == "processed",
                            func.extract(
                                "epoch",
                                Document.processed_at - Document.created_at,
                            ),
                        )
                    )
                ),
            ).where(Document.organization_id == organization_id)
        )
    ).one()

    (
        total,
        uploaded,
        processing,
        processed,
        failed,
        total_pages,
        total_words,
        total_size_bytes,
        ocr_count,
        native_count,
        mixed_count,
        avg_processing_seconds,
    ) = row

    total = int(total or 0)
    processed = int(processed or 0)

    recent_result = await db.execute(
        select(Document)
        .where(Document.organization_id == organization_id)
        .order_by(
            func.coalesce(Document.processed_at, Document.created_at).desc()
        )
        .limit(5)
    )
    recent_documents = recent_result.scalars().all()

    # Median is preferred over the mean for processing time: a single
    # document that waited in the queue (e.g. backfilled at startup)
    # would otherwise dominate the average.
    median_processing_seconds = (
        await db.execute(
            select(
                func.percentile_cont(0.5).within_group(
                    func.extract(
                        "epoch",
                        Document.processed_at - Document.created_at,
                    )
                )
            ).where(
                Document.organization_id == organization_id,
                Document.status == "processed",
                Document.processed_at.is_not(None),
            )
        )
    ).scalar()

    start_day = (datetime.now(timezone.utc) - timedelta(days=29)).date()
    start_datetime = datetime.combine(
        start_day,
        datetime.min.time(),
        tzinfo=timezone.utc,
    )

    uploaded_by_day: dict[str, int] = {}
    processed_by_day: dict[str, int] = {}

    for column, target in (
        (Document.created_at, uploaded_by_day),
        (Document.processed_at, processed_by_day),
    ):
        rows = (
            await db.execute(
                select(func.date(column), func.count(Document.id))
                .where(
                    Document.organization_id == organization_id,
                    column >= start_datetime,
                )
                .group_by(func.date(column))
            )
        ).all()
        for day, count in rows:
            target[str(day)] = int(count)

    daily_activity = []
    for offset in range(30):
        day = start_day + timedelta(days=offset)
        key = day.isoformat()
        daily_activity.append(
            {
                "date": key,
                "uploaded": uploaded_by_day.get(key, 0),
                "processed": processed_by_day.get(key, 0),
            }
        )

    top_result = await db.execute(
        select(Document)
        .where(
            Document.organization_id == organization_id,
            Document.word_count.is_not(None),
        )
        .order_by(Document.word_count.desc())
        .limit(5)
    )
    top_documents = top_result.scalars().all()

    type_rows = (
        await db.execute(
            select(Document.document_type, func.count(Document.id))
            .where(Document.organization_id == organization_id)
            .group_by(Document.document_type)
        )
    ).all()
    by_document_type = {
        str(document_type or "unclassified"): int(count)
        for document_type, count in type_rows
    }

    validation_rows = (
        await db.execute(
            select(
                Document.validation_status,
                func.count(Document.id),
            )
            .where(Document.organization_id == organization_id)
            .group_by(Document.validation_status)
        )
    ).all()
    by_validation_status = {
        status: 0 for status in VALIDATION_STATUSES
    }
    for validation_status_value, count in validation_rows:
        by_validation_status[str(validation_status_value)] = int(count)

    return {
        "organization_id": str(organization_id),
        "total": total,
        "by_status": {
            "uploaded": int(uploaded or 0),
            "processing": int(processing or 0),
            "processed": processed,
            "failed": int(failed or 0),
        },
        "by_document_type": by_document_type,
        "by_validation_status": by_validation_status,
        "processed_percentage": (
            round(processed * 100 / total, 1) if total else 0.0
        ),
        "total_pages": int(total_pages or 0),
        "total_words": int(total_words or 0),
        "total_size_bytes": int(total_size_bytes or 0),
        "ocr_count": int(ocr_count or 0),
        "native_count": int(native_count or 0),
        "mixed_count": int(mixed_count or 0),
        "avg_processing_seconds": (
            round(float(avg_processing_seconds), 2)
            if avg_processing_seconds is not None
            else None
        ),
        "median_processing_seconds": (
            round(float(median_processing_seconds), 2)
            if median_processing_seconds is not None
            else None
        ),
        "daily_activity": daily_activity,
        "top_documents_by_words": [
            {
                "id": str(document.id),
                "filename": document.filename,
                "status": document.status,
                "word_count": document.word_count or 0,
                "page_count": document.page_count or 0,
            }
            for document in top_documents
        ],
        "recent_documents": [
            {
                "id": str(document.id),
                "filename": document.filename,
                "status": document.status,
                "created_at": document.created_at.isoformat(),
                "processed_at": (
                    document.processed_at.isoformat()
                    if document.processed_at
                    else None
                ),
            }
            for document in recent_documents
        ],
    }


DOCUMENT_STATUSES = {
    "uploaded",
    "processing",
    "processed",
    "failed",
}

VALIDATION_STATUSES = {"unvalidated", "validated", "rejected"}

MAX_PAGE_SIZE = 100

SORTABLE_COLUMNS = {
    "created_at": Document.created_at,
    "processed_at": Document.processed_at,
    "filename": Document.filename,
    "file_size": Document.file_size,
    "status": Document.status,
    "document_type": Document.document_type,
    "validation_status": Document.validation_status,
}


def escape_like(value: str) -> str:
    """Escape LIKE wildcards so user input matches literally."""

    return (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def document_summary_columns():
    """Columns needed by the UI, without loading the full extracted text."""

    return (
        Document.id,
        Document.organization_id,
        Document.uploaded_by,
        Document.filename,
        Document.content_type,
        Document.file_size,
        Document.status,
        Document.page_count,
        Document.word_count,
        Document.extraction_method,
        func.substr(Document.extracted_text, 1, 300).label(
            "text_preview"
        ),
        Document.document_type,
        Document.language,
        Document.classification_confidence,
        Document.structured_data,
        Document.extraction_warnings,
        Document.field_metadata,
        Document.validation_status,
        Document.validated_by,
        Document.validated_at,
        Document.review_version,
        Document.processing_error,
        Document.processed_at,
        Document.created_at,
    )


def serialize_document_row(
    row,
    *,
    include_error_details: bool = False,
) -> dict:
    processing_error = row.processing_error

    if processing_error and not include_error_details:
        processing_error = GENERIC_PROCESSING_ERROR

    return {
        "id": str(row.id),
        "organization_id": str(row.organization_id),
        "uploaded_by": (
            str(row.uploaded_by) if row.uploaded_by else None
        ),
        "filename": row.filename,
        "content_type": row.content_type,
        "file_size": row.file_size,
        "status": row.status,
        "page_count": row.page_count,
        "word_count": row.word_count,
        "extraction_method": row.extraction_method,
        "text_preview": row.text_preview,
        "document_type": row.document_type,
        "language": row.language,
        "classification_confidence": row.classification_confidence,
        "structured_data": row.structured_data,
        "extraction_warnings": row.extraction_warnings,
        "field_metadata": row.field_metadata,
        "validation_status": row.validation_status,
        "validated_by": (
            str(row.validated_by) if row.validated_by else None
        ),
        "validated_at": (
            row.validated_at.isoformat()
            if row.validated_at
            else None
        ),
        "review_version": row.review_version,
        "processing_error": processing_error,
        "processed_at": (
            row.processed_at.isoformat()
            if row.processed_at
            else None
        ),
        "created_at": row.created_at.isoformat(),
    }


@router.get("")
async def list_documents(
    organization_id: uuid.UUID,
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, alias="q", max_length=120),
    document_type: str | None = Query(default=None, max_length=40),
    validation_status: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=25, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="created_at:desc", max_length=40),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List documents with server-side pagination, filtering and sorting."""

    membership = await get_membership(organization_id, user, db)

    filters = [Document.organization_id == organization_id]

    if status_filter is not None:
        if status_filter not in DOCUMENT_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown document status filter",
            )

        filters.append(Document.status == status_filter)

    if document_type is not None:
        if document_type not in SUPPORTED_DOCUMENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown document type filter",
            )

        filters.append(Document.document_type == document_type)

    if validation_status is not None:
        if validation_status not in VALIDATION_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown validation status filter",
            )

        filters.append(
            Document.validation_status == validation_status
        )

    if search and search.strip():
        pattern = f"%{escape_like(search.strip())}%"
        filters.append(
            Document.filename.ilike(pattern, escape="\\")
        )

    field, separator, direction = sort.partition(":")
    column = SORTABLE_COLUMNS.get(field)

    if column is None or separator != ":" or direction not in (
        "asc",
        "desc",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid sort expression",
        )

    ordering = column.desc() if direction == "desc" else column.asc()

    total = await db.scalar(
        select(func.count())
        .select_from(Document)
        .where(*filters)
    )

    result = await db.execute(
        select(*document_summary_columns())
        .where(*filters)
        .order_by(ordering, Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )

    include_details = has_any_role(
        membership.role,
        PROCESSING_DETAILS_ROLES,
    )

    return {
        "total": int(total or 0),
        "limit": limit,
        "offset": offset,
        "documents": [
            serialize_document_row(
                row,
                include_error_details=include_details,
            )
            for row in result.all()
        ],
    }


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    result = await db.execute(
        select(*document_summary_columns()).where(
            Document.id == document_id,
            Document.organization_id == organization_id,
        )
    )

    row = result.one_or_none()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )

    return serialize_document_row(
        row,
        include_error_details=has_any_role(
            membership.role,
            PROCESSING_DETAILS_ROLES,
        ),
    )


@router.post("/{document_id}/validate")
async def validate_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    data: ValidationRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Record a human review decision for a processed document."""

    document, membership = await get_organization_document(
        document_id,
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        VALIDATE_DOCUMENT_ROLES,
        "review documents",
    )

    if data.status != "unvalidated" and document.status != "processed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only processed documents can be validated",
        )

    ensure_review_version(document, data.expected_version)

    note = data.note.strip() if data.note else None

    if data.status == "rejected" and not note:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A reason is required when rejecting a document",
        )

    previous_status = document.validation_status
    document.validation_status = data.status

    if data.status == "unvalidated":
        document.validated_by = None
        document.validated_at = None
    else:
        document.validated_by = user.id
        document.validated_at = datetime.now(timezone.utc)

    document.review_version += 1

    action = {
        "validated": "approve",
        "rejected": "reject",
        "unvalidated": "reset",
    }[data.status]

    db.add(
        ReviewEvent(
            organization_id=organization_id,
            document_id=document.id,
            actor_user_id=user.id,
            action=action,
            previous_value=previous_status,
            new_value=data.status,
            comment=note,
        )
    )

    await record_audit_event(
        db,
        "document.validation_changed",
        actor_user_id=user.id,
        organization_id=organization_id,
        metadata={
            "document_id": str(document.id),
            "status": data.status,
            "validation_note": note,
            "review_version": document.review_version,
            "ip_address": client_ip(request),
        },
    )

    await db.commit()
    await db.refresh(document)

    return serialize_document(
        document,
        include_error_details=has_any_role(
            membership.role,
            PROCESSING_DETAILS_ROLES,
        ),
    )


@router.patch("/{document_id}/structured-data")
async def update_structured_data(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    data: StructuredDataRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Correct the extracted fields after a human review."""

    document, membership = await get_organization_document(
        document_id,
        organization_id,
        user,
        db,
    )

    require_membership_role(
        membership,
        VALIDATE_DOCUMENT_ROLES,
        "review documents",
    )

    ensure_review_version(document, data.expected_version)

    if data.document_type is not None:
        if data.document_type not in SUPPORTED_DOCUMENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown document type",
            )

    previous_structured = dict(document.structured_data or {})
    previous_type = document.document_type
    review_events: list[ReviewEvent] = []

    target_type = (
        data.document_type or document.document_type or "other"
    )

    if data.structured_data or data.document_type is not None:
        if data.structured_data:
            try:
                serialized = json.dumps(data.structured_data)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="structured_data must be JSON serializable",
                ) from exc

            if len(serialized) > 20_000:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="structured_data is too large",
                )

        allowed_fields = set(schema_for(target_type).model_fields)
        existing = {
            field_name: value
            for field_name, value in (document.structured_data or {}).items()
            if field_name in allowed_fields
        }
        merged_raw = {**existing, **data.structured_data}

        try:
            normalized, warnings = normalize_structured_data(
                target_type,
                merged_raw,
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=[
                    {
                        "loc": [str(part) for part in error["loc"]],
                        "msg": error["msg"],
                        "type": error["type"],
                    }
                    for error in exc.errors()
                ],
            ) from exc

        document.structured_data = normalized or None
        document.extraction_warnings = warnings or None

        metadata = {
            field_name: dict(value)
            for field_name, value in (document.field_metadata or {}).items()
            if field_name in normalized
        }

        for field_name in data.structured_data:
            if field_name in normalized:
                metadata[field_name] = {
                    "source": "human",
                    "confidence": 1.0,
                }
            else:
                metadata.pop(field_name, None)

            review_events.append(
                ReviewEvent(
                    organization_id=organization_id,
                    document_id=document.id,
                    actor_user_id=user.id,
                    action="edit",
                    field_name=field_name,
                    previous_value=previous_structured.get(field_name),
                    new_value=normalized.get(field_name),
                )
            )

        document.field_metadata = metadata or None

    if data.document_type is not None:
        document.document_type = target_type

        if previous_type != target_type:
            review_events.append(
                ReviewEvent(
                    organization_id=organization_id,
                    document_id=document.id,
                    actor_user_id=user.id,
                    action="edit",
                    field_name="document_type",
                    previous_value=previous_type,
                    new_value=target_type,
                )
            )

    if review_events:
        document.review_version += 1

        for event in review_events:
            db.add(event)

    await record_audit_event(
        db,
        "document.structured_data_updated",
        actor_user_id=user.id,
        organization_id=organization_id,
        metadata={
            "document_id": str(document.id),
            "document_type": document.document_type,
            "fields": sorted(data.structured_data.keys()),
            "review_version": document.review_version,
            "ip_address": client_ip(request),
        },
    )

    await db.commit()
    await db.refresh(document)

    return serialize_document(
        document,
        include_error_details=has_any_role(
            membership.role,
            PROCESSING_DETAILS_ROLES,
        ),
    )


@router.get("/{document_id}/text")
async def get_document_text(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    document, _membership = await get_organization_document(
        document_id, organization_id, user, db
    )

    return {
        "id": str(document.id),
        "status": document.status,
        "page_count": document.page_count,
        "word_count": document.word_count,
        "extraction_method": document.extraction_method,
        "text": document.extracted_text or "",
    }


@router.get("/{document_id}/review-events")
async def list_review_events(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the human review history of a document, newest first."""

    await get_organization_document(
        document_id, organization_id, user, db
    )

    rows = (
        await db.execute(
            select(ReviewEvent)
            .where(
                ReviewEvent.document_id == document_id,
                ReviewEvent.organization_id == organization_id,
            )
            .order_by(
                ReviewEvent.created_at.desc(),
                ReviewEvent.id.desc(),
            )
            .limit(limit)
        )
    ).scalars().all()

    return {
        "document_id": str(document_id),
        "events": [serialize_review_event(event) for event in rows],
    }


@router.post(
    "/{document_id}/reprocess",
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        UPLOAD_DOCUMENT_ROLES,
        "reprocess documents",
    )

    document, _ = await get_organization_document(
        document_id, organization_id, user, db
    )

    idempotency_key = parse_idempotency_header(idempotency_key)
    include_error_details = has_any_role(
        membership.role,
        PROCESSING_DETAILS_ROLES,
    )

    if idempotency_key is not None:
        existing = await find_idempotent_document(
            db,
            organization_id,
            SCOPE_DOCUMENT_REPROCESS,
            idempotency_key,
        )

        if existing is not None:
            if existing.id != document.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Idempotency-Key was already used for another "
                        "document"
                    ),
                )

            await db.refresh(existing)
            response.headers["Idempotency-Replayed"] = "true"
            return serialize_document(
                existing,
                include_error_details=include_error_details,
            )

    if document.validation_status != "unvalidated":
        db.add(
            ReviewEvent(
                organization_id=organization_id,
                document_id=document.id,
                actor_user_id=user.id,
                action="reset",
                previous_value=document.validation_status,
                new_value="unvalidated",
                comment="Document reprocessed",
            )
        )

    document.status = "uploaded"
    document.processing_error = None
    document.validation_status = "unvalidated"
    document.validated_by = None
    document.validated_at = None
    document.review_version += 1

    await requeue_document_job(
        db,
        document_id=document.id,
        organization_id=organization_id,
    )

    await record_audit_event(
        db,
        "document.reprocess_requested",
        actor_user_id=user.id,
        organization_id=organization_id,
        metadata={
            "document_id": str(document.id),
            "review_version": document.review_version,
            "ip_address": client_ip(request),
        },
    )

    if idempotency_key is not None:
        remember_idempotency_key(
            db,
            organization_id=organization_id,
            scope=SCOPE_DOCUMENT_REPROCESS,
            key=idempotency_key,
            document_id=document.id,
            created_by=user.id,
        )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()

        if idempotency_key is not None:
            existing = await find_idempotent_document(
                db,
                organization_id,
                SCOPE_DOCUMENT_REPROCESS,
                idempotency_key,
            )

            if existing is not None:
                if existing.id != document_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "Idempotency-Key was already used for another "
                            "document"
                        ),
                    ) from exc

                response.headers["Idempotency-Replayed"] = "true"
                return serialize_document(
                    existing,
                    include_error_details=include_error_details,
                )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Reprocess request failed",
        ) from exc

    await db.refresh(document)

    return serialize_document(
        document,
        include_error_details=include_error_details,
    )


@router.get("/{document_id}/download")
async def download_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    document, _membership = await get_organization_document(
        document_id, organization_id, user, db
    )

    client = get_s3_client()

    try:
        url = await run_in_threadpool(
            client.generate_presigned_url,
            "get_object",
            Params={
                "Bucket": settings.s3_bucket_name,
                "Key": document.storage_key,
                "ResponseContentDisposition": content_disposition(
                    document.filename
                ),
            },
            ExpiresIn=60,
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document storage is temporarily unavailable",
        )

    await record_audit_event(
        db,
        "document.downloaded",
        actor_user_id=user.id,
        organization_id=organization_id,
        metadata={
            "document_id": str(document.id),
            "ip_address": client_ip(request),
        },
    )

    await db.commit()

    return RedirectResponse(url=url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.delete("/{document_id}")
async def delete_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        DELETE_DOCUMENT_ROLES,
        "delete documents",
    )

    document, _ = await get_organization_document(
        document_id, organization_id, user, db
    )

    client = get_s3_client()

    try:
        await run_in_threadpool(
            client.delete_object,
            Bucket=settings.s3_bucket_name,
            Key=document.storage_key,
        )

        await record_audit_event(
            db,
            "document.deleted",
            actor_user_id=user.id,
            organization_id=organization_id,
            metadata={
                "document_id": str(document.id),
                "filename": document.filename,
                "ip_address": client_ip(request),
            },
        )

        await db.delete(document)
        await db.commit()

        return {"message": "Document deleted successfully"}

    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document deletion failed",
        )
