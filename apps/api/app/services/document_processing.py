import asyncio
import io
import math
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.document import Document
from app.services.audit_service import record_audit_event
from app.services.document_intelligence import (
    analyze_document,
    analyze_document_deterministic,
    locate_field_occurrences,
)
from app.services.rag_index import replace_document_chunks
from app.services.storage_service import get_s3_client

# Cap stored text so a pathological file cannot bloat the database.
MAX_EXTRACTED_CHARS = 200_000
# OCR-render at most this many pages; native text is always extracted.
MAX_OCR_PAGES = 50
PDF_OCR_DPI = 200
# Below this many characters a page is treated as scanned (no real text
# layer) and routed to OCR instead.
MIN_NATIVE_TEXT_PER_PAGE = 40
MAX_IMAGE_DIMENSION = 16_000


class ProcessingLimitError(ValueError):
    """A safe, user-presentable extraction limit violation."""


@dataclass
class ExtractionResult:
    text: str
    page_count: int
    # "native" | "ocr" | "mixed"
    method: str
    # Per-page extracted text (transient, used for field provenance).
    pages: list[str] = field(default_factory=list)


_ocr_engine = None
_ocr_lock = threading.Lock()


def _get_ocr_engine():
    """Lazily build the RapidOCR engine once per process."""
    global _ocr_engine

    if _ocr_engine is None:
        with _ocr_lock:
            if _ocr_engine is None:
                from rapidocr_onnxruntime import RapidOCR

                _ocr_engine = RapidOCR()

    return _ocr_engine


def _ocr_numpy_image(image) -> str:
    result, _elapse = _get_ocr_engine()(image)

    if not result:
        return ""

    def sort_key(item):
        box = item[0]
        top = min(point[1] for point in box)
        left = min(point[0] for point in box)
        return (round(top / 12), left)

    return " ".join(item[1] for item in sorted(result, key=sort_key)).strip()


def extract_image_text(content: bytes) -> str:
    """Run OCR over raw JPEG/PNG bytes and return the recognized text."""

    import numpy as np
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size

            if (
                width <= 0
                or height <= 0
                or width > MAX_IMAGE_DIMENSION
                or height > MAX_IMAGE_DIMENSION
                or width * height > settings.image_max_pixels
            ):
                raise ProcessingLimitError(
                    "Image dimensions exceed processing limits"
                )

            # Apply EXIF orientation before OCR; phone photos otherwise
            # arrive rotated and OCR quality collapses.
            image = ImageOps.exif_transpose(image)
            array = np.array(image.convert("RGB"))
    except ProcessingLimitError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ProcessingLimitError(
            "Image dimensions exceed processing limits"
        ) from exc

    return _ocr_numpy_image(array)


def extract_pdf_text(content: bytes) -> ExtractionResult:
    """Extract PDF text natively, falling back to OCR per scanned page."""

    import pymupdf

    parts: list[str] = []
    page_texts: list[str] = []
    used_native = False
    used_ocr = False

    with pymupdf.open(stream=content, filetype="pdf") as doc:
        page_count = doc.page_count

        if page_count > max(1, settings.pdf_max_pages):
            raise ProcessingLimitError(
                f"PDF exceeds the {settings.pdf_max_pages}-page limit"
            )

        for index in range(page_count):
            page = doc[index]
            native_text = page.get_text().strip()

            if len(native_text) >= MIN_NATIVE_TEXT_PER_PAGE:
                page_text = native_text
                used_native = True
            elif index < MAX_OCR_PAGES:
                width = page.rect.width
                height = page.rect.height
                scale = PDF_OCR_DPI / 72
                pixels = width * height * scale * scale

                if (
                    width <= 0
                    or height <= 0
                    or not math.isfinite(pixels)
                    or pixels > settings.pdf_page_max_pixels
                ):
                    raise ProcessingLimitError(
                        f"Page {index + 1} exceeds the OCR size limit"
                    )

                rendered = page.get_pixmap(dpi=PDF_OCR_DPI).tobytes("png")
                page_text = extract_image_text(rendered)
                used_ocr = True
            else:
                page_text = native_text

            page_texts.append(page_text)

            if page_text:
                parts.append(page_text)

    if used_native and used_ocr:
        method = "mixed"
    elif used_ocr:
        method = "ocr"
    else:
        method = "native"

    text = "\n\n".join(parts)

    return ExtractionResult(
        text=text[:MAX_EXTRACTED_CHARS],
        page_count=page_count,
        method=method,
        pages=page_texts,
    )


def extract_document_text(content: bytes, content_type: str) -> ExtractionResult:
    """Dispatching extraction used by the background worker."""

    normalized = (content_type or "").lower()

    if normalized == "application/pdf":
        return extract_pdf_text(content)

    if normalized in {"image/jpeg", "image/png"}:
        text = extract_image_text(content)

        return ExtractionResult(
            text=text[:MAX_EXTRACTED_CHARS],
            page_count=1,
            method="ocr",
            pages=[text[:MAX_EXTRACTED_CHARS]],
        )

    raise ValueError(f"Unsupported content type: {content_type!r}")


def attach_field_provenance(
    analysis,
    pages: list[str],
    content: bytes,
    content_type: str,
) -> None:
    """Add 1-based page index and, for native PDFs, a bbox per field.

    Coordinates are in PyMuPDF points (origin top-left of the page). Fields
    whose source token cannot be located on any page keep no page entry.
    """

    matches = locate_field_occurrences(analysis.structured_data, pages)

    if not matches:
        return

    pdf = None

    try:
        if (content_type or "").lower() == "application/pdf":
            import pymupdf

            pdf = pymupdf.open(stream=content, filetype="pdf")

        for field_name, (page_number, token) in matches.items():
            metadata = analysis.field_metadata.get(field_name)

            if metadata is None:
                continue

            metadata = dict(metadata)
            metadata["page"] = page_number

            if pdf is not None and 1 <= page_number <= pdf.page_count:
                rects = pdf[page_number - 1].search_for(token)

                if rects:
                    rect = rects[0]
                    metadata["bbox"] = [
                        round(rect.x0, 2),
                        round(rect.y0, 2),
                        round(rect.x1, 2),
                        round(rect.y1, 2),
                    ]

            analysis.field_metadata[field_name] = metadata
    except Exception:
        # Provenance is best-effort and must never fail processing.
        return
    finally:
        if pdf is not None:
            pdf.close()


def _download_document_bytes(storage_key: str) -> bytes:
    client = get_s3_client()

    response = client.get_object(
        Bucket=settings.s3_bucket_name,
        Key=storage_key,
    )

    return response["Body"].read()


async def load_and_extract_document(
    storage_key: str,
    content_type: str,
) -> tuple[bytes, ExtractionResult]:
    """Download the stored object and extract text (run in worker threads)."""

    data = await run_in_threadpool(_download_document_bytes, storage_key)
    extracted = await run_in_threadpool(
        extract_document_text,
        data,
        content_type,
    )
    return data, extracted


def processing_error_message(exc: BaseException) -> str:
    """Translate an extraction exception into a stored, presentable error."""

    if isinstance(exc, ProcessingLimitError):
        return str(exc)[:300]

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return (
            "Processing exceeded the "
            f"{settings.processing_timeout_seconds}s time limit"
        )

    return f"{type(exc).__name__}: {exc}"[:1000]


async def process_document(document_id: uuid.UUID) -> None:
    """Extract a document's text and move it uploaded -> processed/failed."""

    async with AsyncSessionLocal() as db:
        document = await db.get(Document, document_id)

        if document is None:
            return

        document.status = "processing"
        document.processing_error = None
        await db.commit()

        storage_key = document.storage_key
        content_type = document.content_type
        organization_id = document.organization_id
        uploaded_by = document.uploaded_by

    error_message: str | None = None

    try:
        content, result = await asyncio.wait_for(
            load_and_extract_document(storage_key, content_type),
            timeout=max(1, settings.processing_timeout_seconds),
        )
    except Exception as exc:
        error_message = processing_error_message(exc)

    if error_message is not None:
        async with AsyncSessionLocal() as db:
            document = await db.get(Document, document_id)

            if document is None:
                return

            document.status = "failed"
            document.processing_error = error_message
            document.extraction_method = None
            document.processed_at = datetime.now(timezone.utc)

            await record_audit_event(
                db,
                "document.processing_failed",
                actor_user_id=uploaded_by,
                organization_id=organization_id,
                metadata={
                    "document_id": str(document_id),
                    "error": error_message,
                },
            )
            await db.commit()

        return

    async with AsyncSessionLocal() as db:
        document = await db.get(Document, document_id)

        if document is None:
            return

        document.status = "processed"
        document.extracted_text = result.text
        document.page_count = result.page_count
        document.word_count = len(result.text.split())
        document.extraction_method = result.method
        document.processing_error = None
        document.processed_at = datetime.now(timezone.utc)

        # Classification and structured fields are best-effort: a
        # provider outage must not turn a successful extraction into a
        # failed document.
        try:
            analysis = await analyze_document(
                document.filename,
                result.text,
            )
        except Exception:
            analysis = analyze_document_deterministic(
                document.filename,
                result.text,
            )

        attach_field_provenance(
            analysis,
            result.pages,
            content,
            content_type,
        )

        document.document_type = analysis.document_type
        document.language = analysis.language
        document.classification_confidence = analysis.confidence
        document.structured_data = analysis.structured_data or None
        document.extraction_warnings = (
            analysis.extraction_warnings or None
        )
        document.field_metadata = analysis.field_metadata or None
        document.validation_status = "unvalidated"
        document.validated_by = None
        document.validated_at = None

        chunks_indexed = await replace_document_chunks(
            db,
            document,
            result.pages,
            text=result.text,
            page_count=result.page_count,
        )

        await record_audit_event(
            db,
            "document.processed",
            actor_user_id=uploaded_by,
            organization_id=organization_id,
            metadata={
                "document_id": str(document_id),
                "page_count": result.page_count,
                "word_count": document.word_count,
                "method": result.method,
                "document_type": analysis.document_type,
                "language": analysis.language,
                "analysis_source": analysis.source,
                "chunks_indexed": chunks_indexed,
            },
        )
        await db.commit()


async def schedule_pending_documents(limit: int = 100) -> int:
    """Reschedule documents left behind by a previous process.

    ``uploaded`` documents were never picked up and ``processing`` ones
    were interrupted mid-flight (single-process server), so both are
    safe to re-run at startup.
    """

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Document.id)
            .where(Document.status.in_(["uploaded", "processing"]))
            .order_by(Document.created_at)
            .limit(limit)
        )
        document_ids = result.scalars().all()

    for document_id in document_ids:
        asyncio.create_task(process_document(document_id))

    return len(document_ids)
