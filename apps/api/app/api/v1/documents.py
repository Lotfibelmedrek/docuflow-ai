
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_current_user,
    get_membership,
    require_membership_role,
)
from app.core.database import get_db
from app.core.config import settings
from app.core.permissions import (
    DELETE_DOCUMENT_ROLES,
    UPLOAD_DOCUMENT_ROLES,
)
from app.models.document import Document
from app.models.user import User
from app.services.document_processing import process_document
from app.services.document_qa import ask_about_documents
from app.services.storage_service import get_s3_client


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


async def get_organization_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> Document:
    await get_membership(organization_id, user, db)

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

    return document


def serialize_document(document: Document) -> dict:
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
        "processing_error": document.processing_error,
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


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_document(
    background_tasks: BackgroundTasks,
    organization_id: uuid.UUID = Form(...),
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        UPLOAD_DOCUMENT_ROLES,
        "upload documents",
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
        await db.commit()
        await db.refresh(document)

        background_tasks.add_task(process_document, document.id)

        return serialize_document(document)

    except Exception as exc:
        await db.rollback()

        if client is not None:
            try:
                await run_in_threadpool(
                    client.delete_object,
                    Bucket=settings.s3_bucket_name,
                    Key=storage_key,
                )
            except Exception:
                pass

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

    return {
        "organization_id": str(organization_id),
        "total": total,
        "by_status": {
            "uploaded": int(uploaded or 0),
            "processing": int(processing or 0),
            "processed": processed,
            "failed": int(failed or 0),
        },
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


@router.get("")
async def list_documents(
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_membership(organization_id, user, db)

    result = await db.execute(
        select(Document)
        .where(Document.organization_id == organization_id)
        .order_by(Document.created_at.desc())
    )

    documents = result.scalars().all()

    return {
        "total": len(documents),
        "documents": [serialize_document(doc) for doc in documents],
    }


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    document = await get_organization_document(
        document_id, organization_id, user, db
    )

    return serialize_document(document)


@router.get("/{document_id}/text")
async def get_document_text(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    document = await get_organization_document(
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


@router.post(
    "/{document_id}/reprocess",
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        UPLOAD_DOCUMENT_ROLES,
        "reprocess documents",
    )

    document = await get_organization_document(
        document_id, organization_id, user, db
    )

    document.status = "uploaded"
    document.processing_error = None
    await db.commit()
    await db.refresh(document)

    background_tasks.add_task(process_document, document.id)

    return serialize_document(document)


@router.get("/{document_id}/download")
async def download_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    document = await get_organization_document(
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
                "ResponseContentDisposition": (
                    f'attachment; filename="{document.filename}"'
                ),
            },
            ExpiresIn=60,
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document storage is temporarily unavailable",
        )

    return RedirectResponse(url=url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.delete("/{document_id}")
async def delete_document(
    document_id: uuid.UUID,
    organization_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    membership = await get_membership(organization_id, user, db)

    require_membership_role(
        membership,
        DELETE_DOCUMENT_ROLES,
        "delete documents",
    )

    document = await get_organization_document(
        document_id, organization_id, user, db
    )

    client = get_s3_client()

    try:
        await run_in_threadpool(
            client.delete_object,
            Bucket=settings.s3_bucket_name,
            Key=document.storage_key,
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
