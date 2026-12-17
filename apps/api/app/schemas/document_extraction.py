
"""Typed extraction schemas and cross-field validation.

Every document type has its own Pydantic schema. Extraction output (rules,
LLM or human edits) is validated against the schema before storage; invalid
values raise ``ValidationError`` and are rejected by the API. Findings
(date ordering, subtotal + tax != total, missing currency) are surfaced as
warnings instead of being silently corrected.
"""

import math
import re
from datetime import date, datetime
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

SUPPORTED_DOCUMENT_TYPES = (
    "invoice",
    "purchase_order",
    "quote",
    "receipt",
    "contract",
    "other",
)

SUPPORTED_CURRENCIES = frozenset(
    {
        "EUR",
        "USD",
        "GBP",
        "MAD",
        "DZD",
        "TND",
        "SAR",
        "AED",
        "CHF",
        "CAD",
        "JPY",
        "CNY",
    }
)

MONTHS = {
    "janvier": 1, "january": 1,
    "fevrier": 2, "février": 2, "february": 2,
    "mars": 3, "march": 3,
    "avril": 4, "april": 4,
    "mai": 5, "may": 5,
    "juin": 6, "june": 6,
    "juillet": 7, "july": 7,
    "aout": 8, "août": 8, "august": 8,
    "septembre": 9, "september": 9,
    "octobre": 10, "october": 10,
    "novembre": 11, "november": 11,
    "decembre": 12, "décembre": 12, "december": 12,
}

TEXT_DATE_PATTERN = re.compile(
    r"^(\d{1,2})[\s.-]+([A-Za-zÀ-ÿ]+)[\s.-]+(\d{2,4})$"
)


def parse_date(value: Any) -> date | None:
    """Normalize common date representations to a ``date``."""

    if value is None or value == "":
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    if not isinstance(value, str):
        raise ValueError("Invalid date value")

    text = value.strip()

    if not text:
        return None

    # ISO first (also accepts ISO datetimes from clients).
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass

    numeric = re.match(
        r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})$", text
    )

    if numeric:
        # Day-first (French convention). Month-first is only used when
        # the first component cannot be a day.
        first, second, year_text = numeric.groups()
        year = int(year_text)

        if year < 100:
            year += 2000

        day, month = int(first), int(second)

        if day > 12 and month <= 12:
            pass
        elif month > 12 and day <= 12:
            day, month = month, day
        elif day > 12 and month > 12:
            raise ValueError("Invalid date value")

        try:
            return date(year, month, day)
        except ValueError as exc:
            raise ValueError("Invalid date value") from exc

    words = TEXT_DATE_PATTERN.match(text)

    if words:
        day = int(words.group(1))
        month = MONTHS.get(words.group(2).lower())
        year = int(words.group(3))

        if year < 100:
            year += 2000

        if month is None:
            raise ValueError("Invalid date value")

        try:
            return date(year, month, day)
        except ValueError as exc:
            raise ValueError("Invalid date value") from exc

    raise ValueError("Invalid date value")


def parse_money(value: Any) -> float | None:
    """Normalize ``1 200,00`` / ``€1,200.00`` style amounts to float."""

    if value is None or value == "":
        return None

    if isinstance(value, bool):
        raise ValueError("Invalid amount")

    if isinstance(value, (int, float)):
        amount = float(value)
    elif isinstance(value, str):
        cleaned = (
            value.strip()
            .replace(" ", "")
            .replace("\u00a0", "")
            .replace("\u202f", "")
        )

        for symbol in ("€", "$", "£"):
            cleaned = cleaned.replace(symbol, "")

        cleaned = cleaned.upper()

        for code in sorted(SUPPORTED_CURRENCIES, key=len, reverse=True):
            if cleaned.startswith(code):
                cleaned = cleaned[len(code):]
            if cleaned.endswith(code):
                cleaned = cleaned[: -len(code)]

        if "," in cleaned and "." in cleaned:
            if cleaned.rfind(",") > cleaned.rfind("."):
                cleaned = cleaned.replace(".", "").replace(",", ".")
            else:
                cleaned = cleaned.replace(",", "")
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")

        if not re.match(r"^\d+(\.\d+)?$", cleaned):
            raise ValueError("Invalid amount")

        amount = float(cleaned)
    else:
        raise ValueError("Invalid amount")

    if not math.isfinite(amount):
        raise ValueError("Invalid amount")

    return round(amount, 2)


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None

    return value


class Party(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    tax_id: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=300)


class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=300)
    quantity: float | None = Field(default=None, ge=0)
    unit_price: float | None = Field(default=None, ge=0)
    line_total: float | None = Field(default=None, ge=0)

    @field_validator("quantity", "unit_price", "line_total", mode="before")
    @classmethod
    def _clean_numbers(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        if isinstance(value, str):
            normalized = parse_money(value)

            return normalized

        return value


class BaseDocumentFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_number: str | None = Field(default=None, max_length=100)
    issue_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    vendor: str | None = Field(default=None, max_length=200)
    customer: str | None = Field(default=None, max_length=200)
    line_items: list[LineItem] | None = None

    @field_validator(
        "issue_date",
        "due_date",
        mode="before",
    )
    @classmethod
    def _parse_dates(cls, value: Any) -> Any:
        return parse_date(_blank_to_none(value))

    @field_validator(
        "document_number",
        "vendor",
        "customer",
        mode="before",
    )
    @classmethod
    def _clean_text(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        return value.strip() if isinstance(value, str) else value

    @field_validator("currency", mode="before")
    @classmethod
    def _clean_currency(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        if value is None:
            return None

        if not isinstance(value, str):
            raise ValueError("Invalid currency")

        code = value.strip().upper()

        if code not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Unsupported currency: {value!r}")

        return code

    @field_validator("line_items", mode="before")
    @classmethod
    def _empty_line_items(cls, value: Any) -> Any:
        if value == []:
            return None

        return value


class InvoiceFields(BaseDocumentFields):
    subtotal: float | None = Field(default=None, ge=0)
    tax_amount: float | None = Field(default=None, ge=0)
    tax_rate: float | None = Field(default=None, ge=0, le=100)
    total_amount: float | None = Field(default=None, ge=0)
    purchase_order_ref: str | None = Field(default=None, max_length=100)

    @field_validator(
        "subtotal",
        "tax_amount",
        "tax_rate",
        "total_amount",
        mode="before",
    )
    @classmethod
    def _money(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        if value is None:
            return None

        return parse_money(value)


class QuoteFields(BaseDocumentFields):
    subtotal: float | None = Field(default=None, ge=0)
    tax_amount: float | None = Field(default=None, ge=0)
    tax_rate: float | None = Field(default=None, ge=0, le=100)
    total_amount: float | None = Field(default=None, ge=0)
    valid_until: date | None = None

    @field_validator(
        "subtotal",
        "tax_amount",
        "tax_rate",
        "total_amount",
        mode="before",
    )
    @classmethod
    def _money(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        if value is None:
            return None

        return parse_money(value)

    @field_validator("valid_until", mode="before")
    @classmethod
    def _valid_until(cls, value: Any) -> Any:
        return parse_date(_blank_to_none(value))


class PurchaseOrderFields(BaseDocumentFields):
    total_amount: float | None = Field(default=None, ge=0)
    delivery_date: date | None = None

    @field_validator("total_amount", mode="before")
    @classmethod
    def _money(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        return None if value is None else parse_money(value)

    @field_validator("delivery_date", mode="before")
    @classmethod
    def _delivery_date(cls, value: Any) -> Any:
        return parse_date(_blank_to_none(value))


class ReceiptFields(BaseDocumentFields):
    subtotal: float | None = Field(default=None, ge=0)
    tax_amount: float | None = Field(default=None, ge=0)
    total_amount: float | None = Field(default=None, ge=0)
    payment_method: str | None = Field(default=None, max_length=40)

    @field_validator(
        "subtotal",
        "tax_amount",
        "total_amount",
        mode="before",
    )
    @classmethod
    def _money(cls, value: Any) -> Any:
        value = _blank_to_none(value)

        return None if value is None else parse_money(value)


class ContractFields(BaseDocumentFields):
    effective_date: date | None = None
    termination_date: date | None = None
    duration: str | None = Field(default=None, max_length=80)
    parties: list[Party] | None = None

    @field_validator(
        "effective_date",
        "termination_date",
        mode="before",
    )
    @classmethod
    def _contract_dates(cls, value: Any) -> Any:
        return parse_date(_blank_to_none(value))

    @field_validator("parties", mode="before")
    @classmethod
    def _empty_parties(cls, value: Any) -> Any:
        if value == []:
            return None

        return value


class OtherFields(BaseDocumentFields):
    pass


DOCUMENT_FIELD_MODELS: dict[str, type[BaseDocumentFields]] = {
    "invoice": InvoiceFields,
    "purchase_order": PurchaseOrderFields,
    "quote": QuoteFields,
    "receipt": ReceiptFields,
    "contract": ContractFields,
    "other": OtherFields,
}


def schema_for(document_type: str) -> type[BaseDocumentFields]:
    return DOCUMENT_FIELD_MODELS.get(
        document_type,
        OtherFields,
    )


def _money_fields(document_type: str) -> tuple[str, ...]:
    if document_type in {"contract", "other"}:
        return ()

    return ("subtotal", "tax_amount", "total_amount")


def _finding(
    code: str,
    message: str,
    *,
    fields: list[str],
    severity: str = "warning",
) -> dict:
    return {
        "code": code,
        "severity": severity,
        "fields": fields,
        "message": message,
    }


def _finite(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)

    return None


def _validate_findings(
    document_type: str,
    values: dict,
) -> list[dict]:
    findings: list[dict] = []
    data = schema_for(document_type).model_validate(values)
    dumped = data.model_dump(exclude_none=True)

    money_names = _money_fields(document_type)
    present_money = [
        name for name in money_names if _finite(dumped.get(name)) is not None
    ]

    if present_money and not dumped.get("currency"):
        findings.append(
            _finding(
                "missing_currency",
                "Amounts are present but no currency was identified.",
                fields=present_money,
            )
        )

    if (
        document_type in {"invoice", "quote", "receipt", "purchase_order"}
        and "total_amount" not in dumped
    ):
        findings.append(
            _finding(
                "missing_total_amount",
                "The total amount is required for a reliable review.",
                fields=["total_amount"],
            )
        )

    subtotal = _finite(dumped.get("subtotal"))
    tax = _finite(dumped.get("tax_amount"))
    total = _finite(dumped.get("total_amount"))

    if (
        subtotal is not None
        and tax is not None
        and total is not None
        and abs(subtotal + tax - total) > 0.01
    ):
        findings.append(
            _finding(
                "amount_mismatch",
                (
                    f"subtotal ({subtotal:.2f}) + tax ({tax:.2f}) "
                    f"does not equal total ({total:.2f})."
                ),
                fields=["subtotal", "tax_amount", "total_amount"],
            )
        )

    line_items = dumped.get("line_items")

    if isinstance(line_items, list) and line_items:
        line_totals = [
            item.get("line_total")
            for item in line_items
            if isinstance(item, dict)
        ]

        if all(isinstance(value, (int, float)) for value in line_totals):
            items_sum = round(sum(float(v) for v in line_totals), 2)
            reference = subtotal if subtotal is not None else total

            if reference is not None and abs(items_sum - reference) > 0.01:
                findings.append(
                    _finding(
                        "line_items_total_mismatch",
                        (
                            f"Line item totals sum to {items_sum:.2f} "
                            f"but the document shows {reference:.2f}."
                        ),
                        fields=["line_items", "subtotal", "total_amount"],
                    )
                )

    date_pairs = [
        ("issue_date", "due_date"),
        ("issue_date", "valid_until"),
        ("effective_date", "termination_date"),
    ]

    for start_name, end_name in date_pairs:
        start, end = dumped.get(start_name), dumped.get(end_name)

        if (
            isinstance(start, date)
            and isinstance(end, date)
            and start > end
        ):
            findings.append(
                _finding(
                    "date_order",
                    (
                        f"{start_name} ({start.isoformat()}) is after "
                        f"{end_name} ({end.isoformat()})."
                    ),
                    fields=[start_name, end_name],
                )
            )

    return findings


def normalize_structured_data(
    document_type: str,
    raw: dict | None,
) -> tuple[dict, list[dict]]:
    """Validate ``raw`` against the type schema and return normalized JSON.

    Raises ``ValidationError`` when the payload contains unknown fields or
    invalid values. ``None`` values are dropped rather than invented.
    """

    if raw is None:
        raw = {}

    model = schema_for(document_type)
    parsed = model.model_validate(raw)
    normalized = parsed.model_dump(mode="json", exclude_none=True)
    findings = _validate_findings(document_type, raw)

    return normalized, findings
