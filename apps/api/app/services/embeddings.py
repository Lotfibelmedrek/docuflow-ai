"""Embedding providers for document chunks and assistant queries.

The default provider is a deterministic local feature-hashing vectorizer
(no network, no API key). A hosted OpenAI-compatible embeddings endpoint
can be enabled with ``EMBEDDING_PROVIDER=openai`` and
``EMBEDDING_API_KEY`` (or the shared ``AI_API_KEY``). Provider failures
fall back to the deterministic provider so indexing and retrieval never
fail hard.
"""

import hashlib
import json
import logging
import math
import re
import unicodedata
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from starlette.concurrency import run_in_threadpool

from app.core.config import settings


logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
HASHED_MODEL = "docuflow-hash-v1"
REMOTE_BATCH_SIZE = 32
REMOTE_PROVIDER_ALIASES = {
    "openai",
    "openai-compatible",
    "openai_compatible",
    "hosted",
    "api",
}


class EmbeddingProviderError(RuntimeError):
    """A hosted provider failed or returned an invalid response."""


@dataclass
class EmbeddingBatch:
    vectors: list[list[float]]
    provider: str
    model: str
    degraded: bool = False


def normalize_search_text(value: str) -> str:
    """Casefold, strip diacritics and return space-separated tokens."""

    decomposed = unicodedata.normalize("NFD", value or "")
    stripped = "".join(
        character
        for character in decomposed
        if unicodedata.category(character) != "Mn"
    )
    return " ".join(TOKEN_RE.findall(stripped.casefold()))


class EmbeddingProvider(Protocol):
    name: str
    model: str
    dimension: int

    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class HashedEmbeddingProvider:
    """Deterministic signed feature hashing over tokens and bigrams."""

    def __init__(self, dimension: int) -> None:
        self.name = "hashed"
        self.model = HASHED_MODEL
        self.dimension = dimension

    def _embed_one(self, text: str) -> list[float]:
        tokens = normalize_search_text(text).split()
        vector = [0.0] * self.dimension

        if not tokens:
            return vector

        features: dict[str, float] = {}

        for token in tokens:
            features[token] = features.get(token, 0.0) + 1.0

        for left, right in zip(tokens, tokens[1:]):
            bigram = f"{left} {right}"
            features[bigram] = features.get(bigram, 0.0) + 0.5

        for feature, weight in features.items():
            digest = hashlib.blake2b(
                feature.encode("utf-8"),
                digest_size=8,
            ).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            magnitude = weight * (1.0 + math.log1p(weight))
            vector[index] += sign * magnitude

        norm = math.sqrt(sum(value * value for value in vector))

        if norm <= 0:
            return vector

        return [
            round(value / norm, 6)
            for value in vector
        ]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]


class RemoteEmbeddingProvider:
    """OpenAI-compatible embeddings endpoint."""

    def __init__(
        self,
        *,
        name: str,
        model: str,
        base_url: str,
        api_key: str,
        dimension: int,
        timeout_seconds: int,
    ) -> None:
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.dimension = dimension
        self.timeout_seconds = timeout_seconds

    def _request_batch(self, texts: list[str]) -> list[list[float]]:
        payload = {
            "model": self.model,
            "input": texts,
        }
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "DocuFlow-AI/0.2 (+https://github.com/Lotfibelmedrek/docuflow-ai)",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise EmbeddingProviderError(
                "Embedding provider request failed"
            ) from exc

        items = body.get("data") if isinstance(body, dict) else None

        if not isinstance(items, list) or len(items) != len(texts):
            raise EmbeddingProviderError(
                "Embedding provider returned an unexpected payload"
            )

        try:
            ordered = sorted(items, key=lambda item: int(item["index"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingProviderError(
                "Embedding provider returned malformed entries"
            ) from exc

        vectors: list[list[float]] = []

        for item in ordered:
            raw_vector = item.get("embedding")

            if not isinstance(raw_vector, list) or len(raw_vector) != self.dimension:
                raise EmbeddingProviderError(
                    "Embedding dimension does not match EMBEDDING_DIM"
                )

            vector: list[float] = []

            for value in raw_vector:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise EmbeddingProviderError(
                        "Embedding provider returned non-numeric values"
                    )

                number = float(value)

                if not math.isfinite(number):
                    raise EmbeddingProviderError(
                        "Embedding provider returned non-finite values"
                    )

                vector.append(number)

            vectors.append(vector)

        return vectors

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        batch_size = max(1, REMOTE_BATCH_SIZE)

        for start in range(0, len(texts), batch_size):
            batch = texts[start:start + batch_size]
            vectors.extend(
                await run_in_threadpool(self._request_batch, batch)
            )

        return vectors


def _configured_dimension() -> int:
    dimension = int(settings.embedding_dim)
    return dimension if dimension > 0 else 1024


def get_embedding_provider() -> EmbeddingProvider:
    """Build the configured provider, falling back to local hashing."""

    dimension = _configured_dimension()
    mode = (settings.embedding_provider or "hashed").strip().lower()
    api_key = (
        settings.embedding_api_key.get_secret_value()
        if settings.embedding_api_key
        else (
            settings.ai_api_key.get_secret_value()
            if settings.ai_api_key
            else ""
        )
    )

    if mode in REMOTE_PROVIDER_ALIASES and api_key:
        base_url = (
            settings.embedding_base_url
            or settings.ai_base_url
            or "https://api.openai.com/v1"
        )
        return RemoteEmbeddingProvider(
            name="openai" if mode == "openai" else "remote",
            model=settings.embedding_model,
            base_url=base_url,
            api_key=api_key,
            dimension=dimension,
            timeout_seconds=max(1, settings.embedding_timeout_seconds),
        )

    return HashedEmbeddingProvider(dimension)


def _validate_vectors(
    vectors: list[list[float]],
    expected_count: int,
    dimension: int,
) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise EmbeddingProviderError(
            "Embedding provider returned the wrong number of vectors"
        )

    for vector in vectors:
        if len(vector) != dimension:
            raise EmbeddingProviderError(
                "Embedding dimension does not match EMBEDDING_DIM"
            )
        if any(not math.isfinite(float(value)) for value in vector):
            raise EmbeddingProviderError(
                "Embedding provider returned non-finite values"
            )

    return vectors


async def embed_texts_safe(
    texts: list[str],
    provider: EmbeddingProvider | None = None,
) -> EmbeddingBatch:
    """Embed texts with the configured provider, falling back locally."""

    if not texts:
        active = provider or get_embedding_provider()
        return EmbeddingBatch(
            vectors=[],
            provider=active.name,
            model=active.model,
        )

    active = provider or get_embedding_provider()

    try:
        vectors = await active.embed_texts(texts)
        vectors = _validate_vectors(
            vectors,
            len(texts),
            active.dimension,
        )
        return EmbeddingBatch(
            vectors=vectors,
            provider=active.name,
            model=active.model,
        )
    except Exception:
        logger.warning(
            "embedding provider failed; using deterministic fallback",
            extra={"provider": active.name},
        )

    fallback = HashedEmbeddingProvider(_configured_dimension())
    vectors = await fallback.embed_texts(texts)

    return EmbeddingBatch(
        vectors=vectors,
        provider=fallback.name,
        model=fallback.model,
        degraded=True,
    )
