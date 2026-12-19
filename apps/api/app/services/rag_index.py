"""Chunk extraction text and persist embedding-backed document chunks."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.embeddings import (
    EmbeddingProvider,
    embed_texts_safe,
    normalize_search_text,
)

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass
class TextChunk:
    content: str
    page_number: int | None
    token_count: int


def clean_page_text(text: str) -> str:
    """Remove control characters while preserving readable line breaks."""

    cleaned = []

    for character in (text or "").replace("\x00", ""):
        if character in "\n\t":
            cleaned.append(character)
            continue

        if character == "\r":
            cleaned.append("\n")
            continue

        if unicodedata.category(character).startswith("C"):
            continue

        cleaned.append(character)

    return "".join(cleaned).strip()


def split_text_chunks(
    text: str,
    *,
    max_chars: int = 900,
    overlap_chars: int = 120,
) -> list[str]:
    """Split a page into overlapping windows at readable boundaries."""

    cleaned = clean_page_text(text)
    max_chars = max(20, int(max_chars))
    overlap_chars = max(0, min(int(overlap_chars), max_chars // 2))

    if not cleaned:
        return []

    if len(cleaned) <= max_chars:
        return [cleaned]

    pieces: list[str] = []
    length = len(cleaned)
    start = 0

    while start < length:
        end = min(length, start + max_chars)

        if end < length:
            window = cleaned[start:end]
            boundary = max(
                window.rfind("\n\n"),
                window.rfind("\n"),
                window.rfind(". "),
                window.rfind(" "),
            )

            if boundary >= max_chars // 3:
                end = start + boundary + 1

        piece = cleaned[start:end].strip()

        if piece:
            pieces.append(piece)

        if end >= length:
            break

        next_start = max(start + 1, end - overlap_chars)

        # Do not start the next chunk in the middle of a word.
        if (
            0 < next_start < length
            and cleaned[next_start - 1].isalnum()
            and cleaned[next_start].isalnum()
        ):
            space = cleaned.find(" ", next_start, min(end, next_start + 40))

            if space != -1:
                next_start = space + 1

        start = min(next_start, end) if next_start < end else next_start

        if start <= end and overlap_chars == 0:
            start = end

    return pieces


def _count_tokens(text: str) -> int:
    return len(TOKEN_RE.findall(text))


def build_chunks(
    pages: list[str] | None,
    *,
    text: str = "",
    page_count: int | None = None,
    max_chars: int | None = None,
    overlap_chars: int | None = None,
    max_chunks: int | None = None,
) -> list[TextChunk]:
    """Build page-aware chunks from per-page text or whole document text."""

    chunk_chars = (
        settings.rag_chunk_chars if max_chars is None else max_chars
    )
    overlap = (
        settings.rag_chunk_overlap_chars
        if overlap_chars is None
        else overlap_chars
    )
    chunk_limit = (
        settings.rag_max_chunks_per_document
        if max_chunks is None
        else max_chunks
    )

    chunks: list[TextChunk] = []

    if pages:
        sources: list[tuple[int | None, str]] = [
            (index + 1, page_text)
            for index, page_text in enumerate(pages)
            if clean_page_text(page_text)
        ]
    else:
        inferred_page = 1 if page_count == 1 else None
        sources = [(inferred_page, text)] if clean_page_text(text) else []

    for page_number, page_text in sources:
        for piece in split_text_chunks(
            page_text,
            max_chars=chunk_chars,
            overlap_chars=overlap,
        ):
            if not normalize_search_text(piece):
                continue

            chunks.append(
                TextChunk(
                    content=piece,
                    page_number=page_number,
                    token_count=_count_tokens(piece),
                )
            )

            if chunk_limit > 0 and len(chunks) >= chunk_limit:
                return chunks

    return chunks


async def replace_document_chunks(
    db: AsyncSession,
    document: Document,
    pages: list[str] | None = None,
    *,
    text: str | None = None,
    page_count: int | None = None,
    provider: EmbeddingProvider | None = None,
) -> int:
    """Idempotently replace all chunks for a document and embed them."""

    effective_text = (
        text
        if text is not None
        else (document.extracted_text or "")
    )
    effective_page_count = (
        page_count if page_count is not None else document.page_count
    )

    chunks = build_chunks(
        pages,
        text=effective_text,
        page_count=effective_page_count,
    )

    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.document_id == document.id,
            DocumentChunk.organization_id == document.organization_id,
        )
    )

    if not chunks:
        return 0

    batch = await embed_texts_safe(
        [chunk.content for chunk in chunks],
        provider=provider,
    )
    now = datetime.now(timezone.utc)
    rows: list[DocumentChunk] = []

    for index, chunk in enumerate(chunks):
        vector = batch.vectors[index] if index < len(batch.vectors) else None

        if vector is not None and not any(
            abs(float(value)) > 1e-12 for value in vector
        ):
            # A zero vector has an undefined cosine distance.
            vector = None

        rows.append(
            DocumentChunk(
                organization_id=document.organization_id,
                document_id=document.id,
                chunk_index=index,
                page_number=chunk.page_number,
                content=chunk.content,
                normalized_content=normalize_search_text(chunk.content),
                token_count=chunk.token_count,
                embedding=vector,
                embedding_provider=batch.provider,
                embedding_model=batch.model,
                created_at=now,
            )
        )

    db.add_all(rows)
    await db.flush()

    return len(rows)


async def backfill_document_chunks(
    db: AsyncSession,
    *,
    limit: int = 50,
    provider: EmbeddingProvider | None = None,
) -> int:
    """Index processed documents that do not have chunks yet."""

    result = await db.execute(
        select(Document)
        .where(
            Document.status == "processed",
            Document.extracted_text.is_not(None),
            Document.extracted_text != "",
            ~exists(
                select(DocumentChunk.id).where(
                    DocumentChunk.document_id == Document.id,
                    DocumentChunk.organization_id == Document.organization_id,
                )
            ),
        )
        .order_by(Document.created_at.asc(), Document.id.asc())
        .limit(limit)
    )
    documents = result.scalars().all()

    for document in documents:
        await replace_document_chunks(
            db,
            document,
            pages=None,
            text=document.extracted_text or "",
            page_count=document.page_count,
            provider=provider,
        )

    if documents:
        await db.commit()

    return len(documents)
