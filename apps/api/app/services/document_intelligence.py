
"""Document classification, language detection and structured extraction.

The pipeline is deterministic by default so it works without an LLM
provider: keyword scoring classifies business documents and a small set
of regular expressions pulls the common fields (number, dates, amounts,
parties). When an AI key is configured, :func:`analyze_document` asks the
model to refine the result and falls back to the deterministic output on
any provider error.
"""

import json
import re
import unicodedata
import urllib.request
from dataclasses import dataclass, field

from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.schemas.document_extraction import (
    normalize_structured_data,
    parse_date,
)

SUPPORTED_DOCUMENT_TYPES = (
    "invoice",
    "purchase_order",
    "quote",
    "receipt",
    "contract",
    "other",
)

SUPPORTED_LANGUAGES = ("fr", "en", "ar")

LLM_TIMEOUT_SECONDS = 30
MAX_ANALYSIS_CHARS = 12_000

# Keyword weights per document type. Filename matches count double: a
# file called "facture-2026.pdf" is a strong signal even when the body
# is short or noisy.
TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "invoice": (
        "facture", "invoice", "invoice no", "invoice number",
        "total ttc", "tva", "vat", "amount due", "bill to",
        "net a payer", "echeance", "payment terms",
        "فاتورة", "الفاتورة", "الضريبة", "المجموع", "الإجمالي",
    ),
    "purchase_order": (
        "bon de commande", "purchase order", "order number",
        "commande n", "po number", "po no", "fournisseur",
        "delivery date", "date de livraison", "ship to",
        "أمر شراء", "طلب شراء",
    ),
    "quote": (
        "devis", "quote", "quotation", "estimate", "offre de prix",
        "proposition commerciale", "valid until", "validite",
        "عرض سعر", "عرض الأسعار",
    ),
    "receipt": (
        "recu", "receipt", "ticket de caisse", "cash receipt",
        "paid", "paiement recu", "thank you for your purchase",
        "montant paye", "إيصال", "سند قبض",
    ),
    "contract": (
        "contrat", "contract", "agreement", "accord", "clause",
        "party", "parties", "signature", "terms and conditions",
        "conditions generales", "effective date", "duree",
        "عقد", "اتفاقية", "الطرفان",
    ),
}

# Common stopwords used as a cheap, dependency-free language detector.
LANGUAGE_MARKERS: dict[str, tuple[str, ...]] = {
    "fr": (
        "le", "la", "les", "des", "une", "est", "pour", "avec",
        "facture", "montant", "total", "date", "client", "tva",
        "et", "du", "au", "sur", "nous", "vous",
    ),
    "en": (
        "the", "and", "invoice", "amount", "total", "date", "customer",
        "supplier", "payment", "terms", "this", "that", "with", "for",
        "of", "to", "is", "are",
    ),
    "ar": (
        "في", "من", "على", "إلى", "هذا", "هذه", "التاريخ", "المجموع",
        "الفاتورة", "المبلغ", "العميل", "الشركة", "و", "أو", "مع",
    ),
}

CURRENCY_SYMBOLS = {
    "€": "EUR",
    "$": "USD",
    "£": "GBP",
    "eur": "EUR",
    "usd": "USD",
    "gbp": "GBP",
    "mad": "MAD",
    "dzd": "DZD",
    "tnd": "TND",
    "sar": "SAR",
    "aed": "AED",
}

DATE_PATTERN = re.compile(
    r"\b("
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}"
    r"|\d{1,2}\s+"
    r"(?:janvier|fevrier|février|mars|avril|mai|juin|juillet|aout|"
    r"août|septembre|octobre|novembre|decembre|décembre|"
    r"january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\s+\d{4}"
    r")\b",
    re.IGNORECASE,
)

NUMBER_PATTERN = re.compile(
    r"\b(?:facture|invoice|devis|quote|bon\s+de\s+commande|"
    r"purchase\s+order|re[cç]u|receipt|contrat|contract|"
    r"فاتورة|الفاتورة|إيصال|ايصال|عقد|اتفاقية|عرض\s+سعر|أمر\s+شراء)\b"
    r"[^\n:：]{0,20}?"
    r"(?:(?:n[°o]\.?|number|رقم)\s*[:#]?\s*|#\s*|:\s*)"
    r"([A-Z0-9][A-Z0-9._/-]{1,30})",
    re.IGNORECASE,
)

AMOUNT_PATTERN = re.compile(
    r"(?P<symbol>€|\$|£)[^\S\r\n]*(?P<before>\d[\d.,]*(?:[^\S\r\n]\d[\d.,]*)*)"
    r"|(?P<after>\d[\d.,]*(?:[^\S\r\n]\d[\d.,]*)*)[^\S\r\n]*"
    r"(?P<code>EUR|USD|GBP|MAD|DZD|TND|SAR|AED|€|\$|£)",
    re.IGNORECASE,
)

TAX_PATTERN = re.compile(
    r"(?:tva|vat|taxe?|gst|الضريبة)\b[^\n\d]{0,15}"
    r"(\d[\d.,]*(?:[^\S\r\n]\d[\d.,]*)*)[^\S\r\n]*"
    r"(%|€|\$|EUR|USD|MAD|DZD|TND|SAR|AED)?",
    re.IGNORECASE,
)

SUBTOTAL_PATTERN = re.compile(
    r"(?:total\s+ht|sous[- ]total|sub[-\s]?total|montant\s+ht)\b"
    r"[^\n\d]{0,12}",
    re.IGNORECASE,
)

VENDOR_PATTERN = re.compile(
    r"^(?:fournisseur|supplier|vendor|vendeur|emetteur|émetteur|"
    r"المورد|البائع)\s*[:\-]\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)

CUSTOMER_PATTERN = re.compile(
    r"^(?:client|customer|acheteur|bill\s+to|facture\s+a|"
    r"facturé\s+à|facture\s+à|العميل|المشتري)\s*[:\-]\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)

DUE_DATE_LABEL = re.compile(
    r"(?:due\s+date|date\s+d[’']?[ée]ch[ée]ance|[ée]ch[ée]ance|"
    r"valid\s+until|valable\s+jusqu[’']au|date\s+de\s+livraison)",
    re.IGNORECASE,
)

# Confidence attributed to deterministic rule matches. These estimate
# match reliability, not ground truth.
RULE_FIELD_CONFIDENCE: dict[str, float] = {
    "document_number": 0.85,
    "issue_date": 0.8,
    "due_date": 0.8,
    "subtotal": 0.85,
    "total_amount": 0.9,
    "currency": 0.9,
    "tax_rate": 0.8,
    "tax_amount": 0.75,
    "vendor": 0.85,
    "customer": 0.85,
}


@dataclass
class DocumentAnalysis:
    document_type: str = "other"
    language: str | None = None
    confidence: float = 0.0
    structured_data: dict = field(default_factory=dict)
    extraction_warnings: list[dict] = field(default_factory=list)
    field_metadata: dict[str, dict] = field(default_factory=dict)
    # "deterministic" | "llm"
    source: str = "deterministic"

    def to_dict(self) -> dict:
        return {
            "document_type": self.document_type,
            "language": self.language,
            "classification_confidence": self.confidence,
            "structured_data": self.structured_data,
            "extraction_warnings": self.extraction_warnings,
            "field_metadata": self.field_metadata,
            "analysis_source": self.source,
        }


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value)
    without_marks = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    return without_marks.lower()


def detect_language(text: str) -> str | None:
    """Return ``fr``, ``en`` or ``ar`` for the dominant text language."""

    if not text or not text.strip():
        return None

    normalized = _normalize(text)
    words = re.findall(r"[^\W\d_]+", normalized, re.UNICODE)

    if not words:
        return None

    # Arabic uses a contiguous script, so a character ratio is far more
    # reliable than token markers.
    arabic_chars = len(re.findall(r"[\u0600-\u06FF]", text))

    if arabic_chars / max(1, len(text)) >= 0.15:
        return "ar"

    scores = {language: 0 for language in ("fr", "en")}
    markers = {
        language: set(LANGUAGE_MARKERS[language]) for language in scores
    }

    for word in words:
        for language, vocabulary in markers.items():
            if word in vocabulary:
                scores[language] += 1

    best_language, best_score = max(scores.items(), key=lambda item: item[1])

    if best_score == 0:
        return None

    return best_language


CLASSIFICATION_HEADER_CHARS = 2_000


def _count_keyword(haystack: str, keyword: str) -> int:
    """Count whole-word occurrences (avoids ``date`` in ``candidate``)."""

    if not keyword:
        return 0

    if re.search(r"[a-z]", keyword):
        pattern = (
            r"(?<![a-z0-9])"
            + re.escape(keyword)
            + r"(?![a-z0-9])"
        )

        return len(re.findall(pattern, haystack))

    return haystack.count(keyword)


def classify_document(filename: str, text: str) -> tuple[str, float]:
    """Score keyword evidence and return ``(document_type, confidence)``.

    Only the document header is inspected: business documents state
    their nature in the first lines, while long reports may mention
    unrelated words ("invoice") deep in their content.
    """

    haystack = _normalize(
        f"{filename or ''}\n{(text or '')[:CLASSIFICATION_HEADER_CHARS]}"
    )

    if not haystack.strip():
        return "other", 0.0

    normalized_filename = _normalize(filename or "")
    scores: dict[str, float] = {}

    for document_type, keywords in TYPE_KEYWORDS.items():
        score = 0.0

        for keyword in keywords:
            normalized_keyword = _normalize(keyword)

            if not normalized_keyword:
                continue

            occurrences = _count_keyword(haystack, normalized_keyword)

            if occurrences:
                score += min(occurrences, 3) * (
                    2.0
                    if _count_keyword(
                        normalized_filename,
                        normalized_keyword,
                    )
                    else 1.0
                )

        if score:
            scores[document_type] = score

    if not scores:
        return "other", 0.0

    best_type, best_score = max(scores.items(), key=lambda item: item[1])

    # A single generic word ("durée", "date") in the header is not
    # enough evidence: require at least two weighted hits.
    if best_score < 2:
        return "other", 0.0

    total = sum(scores.values())
    confidence = round(min(0.99, 0.5 + 0.5 * (best_score / total)), 2)

    return best_type, confidence


def _parse_amount(raw: str) -> float | None:
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("\u202f", "")

    if not cleaned:
        return None

    # Decimal separators: keep the last one, drop the others.
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")

    cleaned = re.sub(r"[^0-9.]", "", cleaned)

    try:
        value = float(cleaned)
    except ValueError:
        return None

    # Ignore absurd or percentage-like values.
    if value <= 0 or value > 1_000_000_000:
        return None

    return round(value, 2)


def _first_amount(text: str) -> tuple[float | None, str | None]:
    best: tuple[float | None, str | None] = (None, None)

    for match in AMOUNT_PATTERN.finditer(text):
        raw = match.group("before") or match.group("after")

        if not raw:
            continue

        amount = _parse_amount(raw)

        if amount is None:
            continue

        symbol = match.group("symbol") or match.group("code") or ""
        currency = CURRENCY_SYMBOLS.get(symbol.lower())

        # Prefer the largest amount: totals usually dominate line items.
        if best[0] is None or amount > best[0]:
            best = (amount, currency)

    return best


def _line_value(pattern: re.Pattern, text: str) -> str | None:
    match = pattern.search(text)

    if not match:
        return None

    value = match.group(1).strip()

    return value[:120] or None


def extract_structured_fields(
    text: str,
    document_type: str,
) -> dict:
    """Pull the common business fields available in the raw text."""

    if not text or document_type == "other":
        return {}

    data: dict = {}

    number_match = NUMBER_PATTERN.search(text)

    if number_match:
        data["document_number"] = number_match.group(1).strip(".,;:")

    dates = DATE_PATTERN.findall(text)

    if dates:
        if document_type == "contract":
            data["effective_date"] = dates[0]
        elif document_type in {"invoice", "quote", "receipt", "purchase_order"}:
            # The first date is generally the issue date.
            data["issue_date"] = dates[0]

    due_label = DUE_DATE_LABEL.search(text)

    if due_label:
        following = text[due_label.end() : due_label.end() + 50]
        due_match = DATE_PATTERN.search(following)

        if due_match:
            if document_type == "quote":
                data["valid_until"] = due_match.group(1)
            elif document_type == "purchase_order":
                data["delivery_date"] = due_match.group(1)
            else:
                data["due_date"] = due_match.group(1)

    subtotal_label = SUBTOTAL_PATTERN.search(text)

    if subtotal_label and document_type in {"invoice", "quote", "receipt"}:
        following = text[
            subtotal_label.end() : subtotal_label.end() + 40
        ]
        subtotal_match = AMOUNT_PATTERN.search(following)

        if subtotal_match:
            raw = subtotal_match.group("before") or subtotal_match.group(
                "after"
            )
            subtotal_amount = _parse_amount(raw) if raw else None

            if subtotal_amount is not None:
                data["subtotal"] = subtotal_amount

    total, currency = _first_amount(text)

    if total is not None:
        data["total_amount"] = total

    if currency:
        data["currency"] = currency

    tax_match = TAX_PATTERN.search(text)

    if tax_match:
        tax_value = _parse_amount(tax_match.group(1))
        unit = (tax_match.group(2) or "").strip()

        if tax_value is not None:
            if unit == "%":
                if document_type in {"invoice", "quote"}:
                    data["tax_rate"] = tax_value
            elif unit:
                if document_type in {"invoice", "quote", "receipt"}:
                    data["tax_amount"] = tax_value
            elif tax_value < 100 and document_type in {"invoice", "quote"}:
                data["tax_rate"] = tax_value
            elif document_type in {"invoice", "quote", "receipt"}:
                data["tax_amount"] = tax_value

    vendor = _line_value(VENDOR_PATTERN, text)

    if vendor:
        data["vendor"] = vendor

    customer = _line_value(CUSTOMER_PATTERN, text)

    if customer:
        data["customer"] = customer

    return data


def _rule_field_metadata(fields: dict) -> dict[str, dict]:
    return {
        field_name: {
            "source": "rule",
            "confidence": RULE_FIELD_CONFIDENCE.get(field_name, 0.75),
        }
        for field_name in fields
    }


def analyze_document_deterministic(
    filename: str,
    text: str,
) -> DocumentAnalysis:
    document_type, confidence = classify_document(filename, text)
    raw_fields = extract_structured_fields(text, document_type)

    try:
        structured, warnings = normalize_structured_data(
            document_type,
            raw_fields,
        )
    except Exception:
        # Deterministic extraction is trusted, but never let an
        # unexpected value break the processing pipeline.
        structured, warnings = {}, []

    return DocumentAnalysis(
        document_type=document_type,
        language=detect_language(text),
        confidence=confidence,
        structured_data=structured,
        extraction_warnings=warnings,
        field_metadata=_rule_field_metadata(structured),
        source="deterministic",
    )


DATE_FIELD_NAMES = frozenset(
    {
        "issue_date",
        "due_date",
        "valid_until",
        "delivery_date",
        "effective_date",
        "termination_date",
    }
)

AMOUNT_TOKEN_PATTERN = re.compile(
    r"(?<![\w.,/-])"
    r"\d[\d.,]*(?:[^\S\r\n]\d[\d.,]*)*"
    r"(?![\w.,/-])"
)


def _field_occurrence(
    field_name: str,
    value,
    page_text: str,
) -> str | None:
    """Return the token on the page that supports ``field_name=value``."""

    if not page_text or value is None:
        return None

    if isinstance(value, str):
        if field_name in DATE_FIELD_NAMES:
            try:
                target_date = parse_date(value)
            except ValueError:
                target_date = None

            if target_date is not None:
                for match in DATE_PATTERN.finditer(page_text):
                    token = match.group(1)

                    try:
                        if parse_date(token) == target_date:
                            return token
                    except ValueError:
                        continue

        pattern = (
            r"(?<!\w)"
            + re.escape(value)
            + r"(?!\w)"
        )
        match = re.search(pattern, page_text, re.IGNORECASE)

        if match:
            return match.group(0)

        return None

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        target = float(value)

        for match in AMOUNT_TOKEN_PATTERN.finditer(page_text):
            token = match.group(0).rstrip("., ")

            if not token:
                continue

            parsed = _parse_amount(token)

            if parsed is not None and abs(parsed - target) < 0.015:
                return token

            normalized = (
                token.replace(" ", "")
                .replace("\u00a0", "")
                .replace("\u202f", "")
                .replace(",", ".")
            )

            try:
                if abs(float(normalized) - target) < 0.015:
                    return token
            except ValueError:
                continue

        return None

    return None


def locate_field_occurrences(
    structured_data: dict | None,
    pages: list[str] | None,
) -> dict[str, tuple[int, str]]:
    """Map each simple field to its first ``(1-based page, token)`` match."""

    if not structured_data or not pages:
        return {}

    found: dict[str, tuple[int, str]] = {}

    for field_name, value in structured_data.items():
        if isinstance(value, (dict, list)):
            continue

        for page_index, page_text in enumerate(pages, start=1):
            token = _field_occurrence(field_name, value, page_text or "")

            if token:
                found[field_name] = (page_index, token)
                break

    return found


def _build_llm_prompt(filename: str, text: str) -> str:
    truncated = text[:MAX_ANALYSIS_CHARS]

    return (
        "Classify this business document and extract its key fields.\n"
        f"Filename: {filename}\n"
        "Allowed types: invoice, purchase_order, quote, receipt, "
        "contract, other.\n"
        "Allowed languages: fr, en, ar.\n"
        "Reply with a single JSON object using these keys: "
        '"document_type", "language", "confidence" (0-1), '
        '"structured_data" (object with any of: document_number, '
        "issue_date, due_date, total_amount, currency, tax_amount, "
        "vendor, customer). Do not add commentary.\n"
        "Document text:\n"
        f"{truncated}"
    )


def _call_llm(filename: str, text: str) -> dict:
    api_key = settings.ai_api_key.get_secret_value()
    payload = {
        "model": settings.ai_model,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a document analysis engine. You only "
                    "return valid JSON."
                ),
            },
            {
                "role": "user",
                "content": _build_llm_prompt(filename, text),
            },
        ],
    }

    request = urllib.request.Request(
        f"{settings.ai_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "DocuFlow-AI/0.2 (+https://github.com/Lotfibelmedrek/docuflow-ai)",
        },
        method="POST",
    )

    with urllib.request.urlopen(
        request, timeout=LLM_TIMEOUT_SECONDS
    ) as response:
        body = json.loads(response.read().decode("utf-8"))

    content = body["choices"][0]["message"]["content"]

    return json.loads(content)


def _merge_llm_result(
    baseline: DocumentAnalysis,
    llm_result: dict,
) -> DocumentAnalysis:
    document_type = str(
        llm_result.get("document_type", baseline.document_type)
    )

    if document_type not in SUPPORTED_DOCUMENT_TYPES:
        document_type = baseline.document_type

    language = llm_result.get("language", baseline.language)

    if language not in SUPPORTED_LANGUAGES:
        language = baseline.language

    try:
        confidence = float(
            llm_result.get("confidence", baseline.confidence)
        )
    except (TypeError, ValueError):
        confidence = baseline.confidence

    structured = llm_result.get("structured_data")

    if not isinstance(structured, dict):
        structured = {}

    merged = {**baseline.structured_data, **structured}

    try:
        normalized, warnings = normalize_structured_data(
            document_type,
            merged,
        )
    except Exception:
        # The provider produced fields that fail the type schema:
        # keep the validated deterministic extraction untouched.
        return baseline

    metadata = {
        field_name: dict(value)
        for field_name, value in baseline.field_metadata.items()
        if field_name in normalized
    }

    for field_name in structured:
        if field_name in normalized:
            metadata[field_name] = {
                "source": "llm",
                "confidence": 0.8,
            }

    return DocumentAnalysis(
        document_type=document_type,
        language=language,
        confidence=round(max(0.0, min(1.0, confidence)), 2),
        structured_data=normalized,
        extraction_warnings=warnings,
        field_metadata=metadata,
        source="llm",
    )


async def analyze_document(
    filename: str,
    text: str,
    *,
    use_llm: bool | None = None,
) -> DocumentAnalysis:
    """Analyze a document, using the LLM when configured and reachable."""

    baseline = analyze_document_deterministic(filename, text)

    if use_llm is None:
        use_llm = bool(settings.ai_api_key)

    if not use_llm or not text.strip():
        return baseline

    try:
        llm_result = await run_in_threadpool(_call_llm, filename, text)
    except Exception:
        # Provider outage, invalid JSON or timeout: the deterministic
        # result is always usable.
        return baseline

    if not isinstance(llm_result, dict):
        return baseline

    return _merge_llm_result(baseline, llm_result)


async def backfill_document_intelligence(
    db,
    *,
    limit: int = 100,
) -> int:
    """Classify processed documents saved before this feature existed.

    Deterministic only: backfill runs at startup and must never depend on
    an external provider.
    """

    from sqlalchemy import select

    from app.models.document import Document

    result = await db.execute(
        select(Document)
        .where(
            Document.status == "processed",
            Document.document_type.is_(None),
            Document.extracted_text.is_not(None),
        )
        .order_by(Document.created_at.asc())
        .limit(limit)
    )
    documents = result.scalars().all()

    for document in documents:
        analysis = analyze_document_deterministic(
            document.filename,
            document.extracted_text or "",
        )
        document.document_type = analysis.document_type
        document.language = analysis.language
        document.classification_confidence = analysis.confidence
        document.structured_data = analysis.structured_data or None
        document.extraction_warnings = (
            analysis.extraction_warnings or None
        )
        document.field_metadata = analysis.field_metadata or None

    if documents:
        await db.commit()

    return len(documents)
