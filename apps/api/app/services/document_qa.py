import json
import re
import unicodedata
import urllib.request
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.models.document import Document

# Cap how many processed documents are searched per question and how
# much context is sent to an LLM.
MAX_DOCUMENTS_SEARCHED = 200
MAX_SOURCES = 6
MAX_SOURCES_PER_DOCUMENT = 2
MAX_LLM_CONTEXT_CHARS = 12_000
LLM_TIMEOUT_SECONDS = 30

STOPWORDS = {
    # English
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for",
    "with", "is", "are", "was", "were", "what", "which", "who",
    "whom", "this", "that", "these", "those", "it", "its", "as",
    "at", "by", "from", "about", "tell", "me", "give", "show",
    "find", "does", "do", "did", "has", "have", "can", "you",
    # French
    "le", "la", "les", "un", "une", "des", "de", "du", "au", "aux",
    "et", "ou", "en", "dans", "sur", "pour", "avec", "est", "sont",
    "qui", "quoi", "quel", "quelle", "quels", "quelles", "ce",
    "cette", "ces", "il", "elle", "ils", "elles", "se", "sa",
    "son", "ses", "leur", "leurs", "a", "y", "par", "plus",
    "donne", "donner", "trouve", "trouver", "montre", "dire",
    "dis", "comment", "combien", "quand", "quel", "cote",
}


def _normalize_token(token: str) -> str:
    decomposed = unicodedata.normalize("NFD", token)
    return "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )


def tokenize(text: str) -> list[str]:
    return [
        _normalize_token(match)
        for match in re.findall(r"[^\W_]+", text.lower(), re.UNICODE)
    ]


def query_terms(question: str) -> list[str]:
    terms: list[str] = []

    for token in tokenize(question):
        if len(token) < 3 or token in STOPWORDS:
            continue

        if token not in terms:
            terms.append(token)

    return terms


def split_passages(text: str) -> list[str]:
    """Split extracted text into comparable, citable passages."""

    chunks = re.split(r"(?<=[.!?])\s+|\n+", text)
    passages: list[str] = []
    buffer = ""

    for chunk in chunks:
        chunk = chunk.strip()

        if not chunk:
            continue

        if len(chunk) < 40:
            buffer = f"{buffer} {chunk}".strip()

            if len(buffer) >= 40:
                passages.append(buffer)
                buffer = ""
        else:
            if buffer:
                # Keep short headings attached to the following
                # sentence instead of emitting (and later dropping)
                # them as standalone fragments.
                chunk = f"{buffer} {chunk}"
                buffer = ""

            passages.append(chunk[:600])

    if buffer:
        passages.append(buffer)

    return [passage for passage in passages if len(passage) >= 25]


@dataclass
class Source:
    document_id: str
    filename: str
    excerpt: str
    score: float

    def to_dict(self) -> dict:
        return {
            "document_id": self.document_id,
            "filename": self.filename,
            "excerpt": self.excerpt,
            "score": self.score,
        }


def find_relevant_passages(
    documents: list[tuple[str, str, str]],
    question: str,
    max_sources: int = MAX_SOURCES,
) -> list[Source]:
    """Rank passages from (document_id, filename, text) by term overlap."""

    terms = set(query_terms(question))

    if not terms:
        return []

    ranked: list[Source] = []
    seen: set[str] = set()

    for document_id, filename, text in documents:
        per_document = 0

        scored: list[tuple[float, str]] = []

        for passage in split_passages(text):
            passage_terms = set(tokenize(passage))
            # Exact matches plus a light prefix rule so singular and
            # plural forms match ("experience" ~ "experiences").
            matched = {
                term
                for term in terms
                if term in passage_terms
                or (
                    len(term) >= 5
                    and any(
                        token.startswith(term)
                        or (
                            term.startswith(token)
                            and len(token) >= len(term) - 1
                        )
                        for token in passage_terms
                        if len(token) >= 4
                    )
                )
            }

            if not matched:
                continue

            score = round(len(matched) / len(terms), 3)
            scored.append((score, passage))

        scored.sort(key=lambda item: -item[0])

        for score, passage in scored:
            if per_document >= MAX_SOURCES_PER_DOCUMENT:
                break

            key = passage.lower()

            if key in seen:
                continue

            seen.add(key)
            per_document += 1
            ranked.append(
                Source(
                    document_id=document_id,
                    filename=filename,
                    excerpt=passage,
                    score=score,
                )
            )

    ranked.sort(key=lambda source: (-source.score, source.filename))
    return ranked[:max_sources]


def compose_extractive_answer(sources: list[Source]) -> str:
    if not sources:
        return (
            "No relevant passages were found in this workspace's "
            "documents. Try rephrasing the question with keywords "
            "that appear in the documents."
        )

    return "\n\n".join(source.excerpt for source in sources[:3])


def _call_llm(question: str, sources: list[Source]) -> str:
    api_key = settings.ai_api_key.get_secret_value()

    context_parts: list[str] = []
    total_chars = 0

    for source in sources:
        part = f"[{source.filename}]\n{source.excerpt}"
        total_chars += len(part)

        if total_chars > MAX_LLM_CONTEXT_CHARS:
            break

        context_parts.append(part)

    payload = {
        "model": settings.ai_model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You answer questions about the user's documents. "
                    "Use only the sources provided. Answer in the same "
                    "language as the question. If the sources do not "
                    "contain the answer, say so explicitly. Be concise "
                    "and factual; do not invent details."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Question: {question}\n\nSources:\n"
                    + "\n\n".join(context_parts)
                ),
            },
        ],
    }

    request = urllib.request.Request(
        f"{settings.ai_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urllib.request.urlopen(
        request, timeout=LLM_TIMEOUT_SECONDS
    ) as response:
        data = json.loads(response.read().decode("utf-8"))

    return data["choices"][0]["message"]["content"]


async def ask_about_documents(
    db: AsyncSession,
    organization_id: uuid.UUID,
    question: str,
) -> dict:
    """Answer a question over the workspace's extracted document text."""

    result = await db.execute(
        select(Document)
        .where(
            Document.organization_id == organization_id,
            Document.status == "processed",
            Document.extracted_text.is_not(None),
            Document.extracted_text != "",
        )
        .order_by(Document.created_at.desc())
        .limit(MAX_DOCUMENTS_SEARCHED)
    )
    documents = result.scalars().all()

    corpus = [
        (str(document.id), document.filename, document.extracted_text or "")
        for document in documents
    ]

    sources = find_relevant_passages(corpus, question)

    mode = "extractive"
    model: str | None = None
    answer: str | None = None

    if sources and settings.ai_api_key:
        try:
            answer = await run_in_threadpool(
                _call_llm,
                question,
                sources,
            )
            mode = "llm"
            model = settings.ai_model
        except Exception:
            # Any provider failure (network, auth, shape) falls back
            # to extractive passages rather than failing the request.
            answer = None
            mode = "extractive"

    if answer is None:
        answer = compose_extractive_answer(sources)

    return {
        "answer": answer,
        "mode": mode,
        "model": model,
        "sources": [source.to_dict() for source in sources],
    }
