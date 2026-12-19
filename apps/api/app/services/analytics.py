"""SQL-level business analytics over extracted document fields.

Every metric is computed from persisted, schema-validated data only:
missing values stay ``null`` instead of being coerced to zero, amounts are
never summed across currencies, and all queries filter by
``organization_id``.
"""

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document

MAX_SUPPLIERS = 20
MAX_OVERDUE_DOCUMENTS = 10
MAX_REVIEWERS = 10
EXPORT_MAX_ROWS = 10_000

CSV_COLUMNS = (
    "document_id",
    "filename",
    "document_type",
    "language",
    "status",
    "validation_status",
    "classification_confidence",
    "document_number",
    "issue_date",
    "due_date",
    "currency",
    "vendor",
    "customer",
    "subtotal",
    "tax_amount",
    "total_amount",
    "line_item_count",
    "extraction_warning_count",
    "created_at",
    "processed_at",
)


def _money(value: Any) -> float | None:
    if value is None:
        return None

    if isinstance(value, Decimal):
        value = float(value)

    if isinstance(value, (int, float)):
        return round(float(value), 2)

    return None


def _ratio(value: Any) -> float | None:
    if value is None:
        return None

    return round(float(value), 3)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None

    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


INVOICE_CTE = """
WITH invoices AS (
    SELECT
        d.id AS document_id,
        d.structured_data,
        CASE
            WHEN d.structured_data->>'issue_date'
                ~ '^[0-9]{4}-(0[1-9]|1[0-2])'
            THEN substring(d.structured_data->>'issue_date' FROM 1 FOR 7)
        END AS month,
        CASE
            WHEN d.structured_data->>'due_date'
                ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN d.structured_data->>'due_date'
        END AS due_date,
        UPPER(NULLIF(BTRIM(d.structured_data->>'currency'), '')) AS currency,
        CASE
            WHEN jsonb_typeof(d.structured_data->'total_amount') = 'number'
            THEN (d.structured_data->>'total_amount')::numeric
        END AS total_amount,
        CASE
            WHEN jsonb_typeof(d.structured_data->'subtotal') = 'number'
            THEN (d.structured_data->>'subtotal')::numeric
        END AS subtotal,
        CASE
            WHEN jsonb_typeof(d.structured_data->'tax_amount') = 'number'
            THEN (d.structured_data->>'tax_amount')::numeric
        END AS tax_amount
    FROM documents d
    WHERE d.organization_id = :organization_id
      AND d.document_type = 'invoice'
      AND d.status = 'processed'
      AND d.validation_status <> 'rejected'
      AND jsonb_typeof(d.structured_data) = 'object'
)
"""


async def invoice_totals_by_month_currency(
    db: AsyncSession,
    organization_id: uuid.UUID,
) -> list[dict]:
    rows = (
        await db.execute(
            text(
                INVOICE_CTE
                + """
                SELECT
                    month,
                    currency,
                    COUNT(*) FILTER (
                        WHERE total_amount IS NOT NULL
                    ) AS document_count,
                    SUM(total_amount) AS total_amount,
                    COUNT(*) FILTER (
                        WHERE subtotal IS NOT NULL
                    ) AS subtotal_count,
                    SUM(subtotal) AS subtotal,
                    SUM(tax_amount) AS tax_amount
                FROM invoices
                WHERE total_amount IS NOT NULL
                GROUP BY month, currency
                ORDER BY month NULLS LAST, currency NULLS LAST
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().all()

    return [
        {
            "month": row["month"],
            "currency": row["currency"],
            "document_count": int(row["document_count"] or 0),
            "total_amount": _money(row["total_amount"]),
            "subtotal": _money(row["subtotal"]),
            "subtotal_count": int(row["subtotal_count"] or 0),
            "tax_amount": _money(row["tax_amount"]),
        }
        for row in rows
    ]


async def supplier_distribution(
    db: AsyncSession,
    organization_id: uuid.UUID,
    limit: int = MAX_SUPPLIERS,
) -> list[dict]:
    rows = (
        await db.execute(
            text(
                INVOICE_CTE
                + """
                SELECT
                    BTRIM(structured_data->>'vendor') AS vendor,
                    currency,
                    COUNT(*) AS document_count,
                    SUM(total_amount) AS total_amount
                FROM invoices
                WHERE NULLIF(BTRIM(structured_data->>'vendor'), '') IS NOT NULL
                GROUP BY 1, 2
                ORDER BY document_count DESC,
                         total_amount DESC NULLS LAST,
                         vendor ASC,
                         currency ASC NULLS LAST
                LIMIT :limit
                """
            ),
            {"organization_id": organization_id, "limit": limit},
        )
    ).mappings().all()

    return [
        {
            "vendor": row["vendor"],
            "currency": row["currency"],
            "document_count": int(row["document_count"] or 0),
            "total_amount": _money(row["total_amount"]),
        }
        for row in rows
    ]


async def invoice_due_metrics(
    db: AsyncSession,
    organization_id: uuid.UUID,
    today: date | None = None,
) -> dict:
    today = today or datetime.now(timezone.utc).date()
    today_iso = today.isoformat()

    bucket_rows = (
        await db.execute(
            text(
                INVOICE_CTE
                + """
                SELECT
                    CASE
                        WHEN due_date IS NULL THEN 'without_due_date'
                        WHEN due_date <= :today THEN 'overdue'
                        ELSE 'upcoming'
                    END AS bucket,
                    currency,
                    COUNT(*) AS document_count,
                    SUM(total_amount) AS total_amount
                FROM invoices
                WHERE total_amount IS NOT NULL
                GROUP BY 1, 2
                ORDER BY 1, 2 NULLS LAST
                """
            ),
            {
                "organization_id": organization_id,
                "today": today_iso,
            },
        )
    ).mappings().all()

    buckets: dict[str, dict] = {
        "overdue": {"document_count": 0, "by_currency": []},
        "upcoming": {"document_count": 0, "by_currency": []},
        "without_due_date": {"document_count": 0, "by_currency": []},
    }

    for row in bucket_rows:
        bucket_name = str(row["bucket"])
        bucket = buckets[bucket_name]
        count = int(row["document_count"] or 0)
        bucket["document_count"] += count
        bucket["by_currency"].append(
            {
                "currency": row["currency"],
                "document_count": count,
                "total_amount": _money(row["total_amount"]),
            }
        )

    overdue_rows = (
        await db.execute(
            text(
                INVOICE_CTE
                + """
                SELECT
                    invoices.document_id AS id,
                    d.filename,
                    NULLIF(
                        BTRIM(invoices.structured_data->>'document_number'),
                        ''
                    ) AS document_number,
                    NULLIF(
                        BTRIM(invoices.structured_data->>'vendor'), ''
                    ) AS vendor,
                    invoices.due_date,
                    invoices.currency,
                    invoices.total_amount,
                    d.validation_status
                FROM invoices
                JOIN documents d ON d.id = invoices.document_id
                WHERE invoices.due_date IS NOT NULL
                  AND invoices.due_date <= :today
                  AND invoices.total_amount IS NOT NULL
                  AND d.validation_status <> 'rejected'
                ORDER BY invoices.due_date ASC,
                         invoices.total_amount DESC,
                         d.filename ASC
                LIMIT :limit
                """
            ),
            {
                "organization_id": organization_id,
                "today": today_iso,
                "limit": MAX_OVERDUE_DOCUMENTS,
            },
        )
    ).mappings().all()

    overdue_documents = []
    dated_rows = []

    for row in overdue_rows:
        due = _parse_iso_date(row["due_date"])

        if due is None:
            continue

        days_overdue = max(0, (today - due).days)
        dated_rows.append((days_overdue, row))

    dated_rows.sort(
        key=lambda item: (
            -item[0],
            item[1]["filename"],
            str(item[1]["id"]),
        )
    )

    overdue_documents = []

    for days_overdue, row in dated_rows[:MAX_OVERDUE_DOCUMENTS]:
        overdue_documents.append(
            {
                "id": str(row["id"]),
                "filename": row["filename"],
                "document_number": row["document_number"],
                "vendor": row["vendor"],
                "due_date": row["due_date"],
                "currency": row["currency"],
                "total_amount": _money(row["total_amount"]),
                "validation_status": row["validation_status"],
                "days_overdue": days_overdue,
            }
        )

    return {
        "as_of": today_iso,
        **buckets,
        "overdue_documents": overdue_documents,
    }


async def confidence_metrics(
    db: AsyncSession,
    organization_id: uuid.UUID,
) -> dict:
    classification_rows = (
        await db.execute(
            text(
                """
                SELECT
                    COALESCE(document_type, 'unclassified') AS document_type,
                    COUNT(*) AS processed_count,
                    AVG(classification_confidence)
                        FILTER (
                            WHERE classification_confidence IS NOT NULL
                        ) AS avg_classification_confidence
                FROM documents
                WHERE organization_id = :organization_id
                  AND status = 'processed'
                GROUP BY 1
                ORDER BY 1
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().all()

    field_rows = (
        await db.execute(
            text(
                """
                SELECT
                    COALESCE(d.document_type, 'unclassified') AS document_type,
                    AVG(fc.confidence) AS avg_field_confidence,
                    COUNT(fc.confidence) AS field_count
                FROM documents d
                LEFT JOIN LATERAL (
                    SELECT (entry.value->>'confidence')::numeric
                        AS confidence
                    FROM jsonb_each(
                        CASE
                            WHEN jsonb_typeof(d.field_metadata) = 'object'
                            THEN d.field_metadata
                            ELSE '{}'::jsonb
                        END
                    ) AS entry
                    WHERE jsonb_typeof(entry.value) = 'object'
                      AND jsonb_typeof(entry.value->'confidence') = 'number'
                ) AS fc ON true
                WHERE d.organization_id = :organization_id
                  AND d.status = 'processed'
                GROUP BY 1
                ORDER BY 1
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().all()

    field_by_type = {
        str(row["document_type"]): {
            "average_field_confidence": _ratio(
                row["avg_field_confidence"]
            ),
            "field_count": int(row["field_count"] or 0),
        }
        for row in field_rows
    }

    by_type = []

    for row in classification_rows:
        document_type = str(row["document_type"])
        field_stats = field_by_type.get(document_type, {})
        by_type.append(
            {
                "document_type": document_type,
                "processed_count": int(row["processed_count"] or 0),
                "average_classification_confidence": _ratio(
                    row["avg_classification_confidence"]
                ),
                "average_field_confidence": field_stats.get(
                    "average_field_confidence"
                ),
                "field_count": field_stats.get("field_count", 0),
            }
        )

    weighted_rows = (
        await db.execute(
            text(
                """
                SELECT
                    AVG(classification_confidence)
                        FILTER (
                            WHERE classification_confidence IS NOT NULL
                        ) AS avg_classification_confidence,
                    COUNT(classification_confidence)
                        AS confidence_count
                FROM documents
                WHERE organization_id = :organization_id
                  AND status = 'processed'
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().one()

    overall_field = (
        await db.execute(
            text(
                """
                SELECT
                    AVG(fc.confidence) AS avg_field_confidence,
                    COUNT(fc.confidence) AS field_count
                FROM documents d
                LEFT JOIN LATERAL (
                    SELECT (entry.value->>'confidence')::numeric
                        AS confidence
                    FROM jsonb_each(
                        CASE
                            WHEN jsonb_typeof(d.field_metadata) = 'object'
                            THEN d.field_metadata
                            ELSE '{}'::jsonb
                        END
                    ) AS entry
                    WHERE jsonb_typeof(entry.value) = 'object'
                      AND jsonb_typeof(entry.value->'confidence') = 'number'
                ) AS fc ON true
                WHERE d.organization_id = :organization_id
                  AND d.status = 'processed'
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().one()

    return {
        "average_classification_confidence": _ratio(
            weighted_rows["avg_classification_confidence"]
        ),
        "classification_confidence_count": int(
            weighted_rows["confidence_count"] or 0
        ),
        "average_field_confidence": _ratio(
            overall_field["avg_field_confidence"]
        ),
        "field_confidence_count": int(
            overall_field["field_count"] or 0
        ),
        "by_document_type": by_type,
    }


async def review_workload(
    db: AsyncSession,
    organization_id: uuid.UUID,
) -> dict:
    status_rows = (
        await db.execute(
            text(
                """
                SELECT validation_status, COUNT(*) AS document_count
                FROM documents
                WHERE organization_id = :organization_id
                  AND status = 'processed'
                GROUP BY validation_status
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().all()

    counts = {"unvalidated": 0, "validated": 0, "rejected": 0}
    for row in status_rows:
        key = str(row["validation_status"])
        if key in counts:
            counts[key] = int(row["document_count"] or 0)

    oldest_pending = (
        await db.execute(
            text(
                """
                SELECT MIN(created_at) AS oldest_created_at
                FROM documents
                WHERE organization_id = :organization_id
                  AND status = 'processed'
                  AND validation_status = 'unvalidated'
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().one()["oldest_created_at"]

    since = datetime.now(timezone.utc) - timedelta(days=7)

    recent_action_rows = (
        await db.execute(
            text(
                """
                SELECT action, COUNT(*) AS event_count
                FROM review_events
                WHERE organization_id = :organization_id
                  AND created_at >= :since
                GROUP BY action
                ORDER BY action
                """
            ),
            {"organization_id": organization_id, "since": since},
        )
    ).mappings().all()

    reviewer_rows = (
        await db.execute(
            text(
                """
                SELECT
                    u.id,
                    u.full_name,
                    COUNT(*) AS decision_count
                FROM review_events re
                JOIN users u ON u.id = re.actor_user_id
                WHERE re.organization_id = :organization_id
                  AND re.action IN ('approve', 'reject')
                GROUP BY u.id, u.full_name
                ORDER BY decision_count DESC, u.full_name ASC
                LIMIT :limit
                """
            ),
            {
                "organization_id": organization_id,
                "limit": MAX_REVIEWERS,
            },
        )
    ).mappings().all()

    now = datetime.now(timezone.utc)
    oldest_age_hours = None

    if oldest_pending is not None:
        oldest_age_hours = round(
            max(0.0, (now - oldest_pending).total_seconds() / 3600),
            2,
        )

    return {
        "pending": counts["unvalidated"],
        "validated": counts["validated"],
        "rejected": counts["rejected"],
        "total_processed": sum(counts.values()),
        "oldest_pending_created_at": _iso(oldest_pending),
        "oldest_pending_age_hours": oldest_age_hours,
        "actions_last_7_days": {
            str(row["action"]): int(row["event_count"] or 0)
            for row in recent_action_rows
        },
        "decisions_by_reviewer": [
            {
                "user_id": str(row["id"]),
                "full_name": row["full_name"],
                "decision_count": int(row["decision_count"] or 0),
            }
            for row in reviewer_rows
        ],
    }


async def extraction_success_by_type(
    db: AsyncSession,
    organization_id: uuid.UUID,
) -> list[dict]:
    rows = (
        await db.execute(
            text(
                """
                SELECT
                    COALESCE(document_type, 'unclassified') AS document_type,
                    COUNT(*) AS total_count,
                    COUNT(*) FILTER (
                        WHERE status = 'processed'
                    ) AS processed_count,
                    COUNT(*) FILTER (
                        WHERE status = 'failed'
                    ) AS failed_count,
                    COUNT(*) FILTER (
                        WHERE status IN ('uploaded', 'processing')
                    ) AS in_progress_count,
                    AVG(classification_confidence)
                        FILTER (
                            WHERE status = 'processed'
                              AND classification_confidence IS NOT NULL
                        ) AS avg_classification_confidence
                FROM documents
                WHERE organization_id = :organization_id
                GROUP BY 1
                ORDER BY 1
                """
            ),
            {"organization_id": organization_id},
        )
    ).mappings().all()

    results = []

    for row in rows:
        processed = int(row["processed_count"] or 0)
        failed = int(row["failed_count"] or 0)
        completed = processed + failed

        results.append(
            {
                "document_type": str(row["document_type"]),
                "total": int(row["total_count"] or 0),
                "processed": processed,
                "failed": failed,
                "in_progress": int(row["in_progress_count"] or 0),
                "success_rate": (
                    round(processed * 100 / completed, 1)
                    if completed
                    else None
                ),
                "average_classification_confidence": _ratio(
                    row["avg_classification_confidence"]
                ),
            }
        )

    return results


async def build_analytics_overview(
    db: AsyncSession,
    organization_id: uuid.UUID,
) -> dict:
    totals = await invoice_totals_by_month_currency(db, organization_id)
    suppliers = await supplier_distribution(db, organization_id)
    due = await invoice_due_metrics(db, organization_id)
    confidence = await confidence_metrics(db, organization_id)
    workload = await review_workload(db, organization_id)
    extraction = await extraction_success_by_type(db, organization_id)

    invoice_document_count = sum(
        row["document_count"] for row in totals
    )

    return {
        "organization_id": str(organization_id),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "has_data": bool(extraction),
        "invoice_totals_by_month_currency": totals,
        "invoice_document_count": invoice_document_count,
        "supplier_distribution": suppliers,
        "due_dates": due,
        "confidence": confidence,
        "review_workload": workload,
        "extraction_by_type": extraction,
    }


def _csv_cell(value: Any) -> Any:
    if value is None:
        return ""

    if isinstance(value, (int, float, Decimal)):
        return value

    text_value = str(value)

    # Neutralize spreadsheet formula injection in exported text cells.
    if text_value and text_value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text_value

    return text_value


def render_documents_csv(rows: list[Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)

    for row in rows:
        structured = (
            row.structured_data
            if isinstance(row.structured_data, dict)
            else {}
        )
        line_items = structured.get("line_items")
        warnings = row.extraction_warnings

        writer.writerow(
            [
                _csv_cell(str(row.id)),
                _csv_cell(row.filename),
                _csv_cell(row.document_type),
                _csv_cell(row.language),
                _csv_cell(row.status),
                _csv_cell(row.validation_status),
                _csv_cell(row.classification_confidence),
                _csv_cell(structured.get("document_number")),
                _csv_cell(structured.get("issue_date")),
                _csv_cell(structured.get("due_date")),
                _csv_cell(structured.get("currency")),
                _csv_cell(structured.get("vendor")),
                _csv_cell(structured.get("customer")),
                _csv_cell(structured.get("subtotal")),
                _csv_cell(structured.get("tax_amount")),
                _csv_cell(structured.get("total_amount")),
                _csv_cell(
                    len(line_items)
                    if isinstance(line_items, list)
                    else 0
                ),
                _csv_cell(
                    len(warnings) if isinstance(warnings, list) else 0
                ),
                _csv_cell(_iso(row.created_at)),
                _csv_cell(_iso(row.processed_at)),
            ]
        )

    return buffer.getvalue()


async def build_analytics_csv(
    db: AsyncSession,
    organization_id: uuid.UUID,
    document_type: str | None = None,
) -> tuple[str, int, bool]:
    filters = [Document.organization_id == organization_id]

    if document_type is not None:
        filters.append(Document.document_type == document_type)

    rows = (
        await db.execute(
            select(
                Document.id,
                Document.filename,
                Document.document_type,
                Document.language,
                Document.status,
                Document.validation_status,
                Document.classification_confidence,
                Document.structured_data,
                Document.extraction_warnings,
                Document.created_at,
                Document.processed_at,
            )
            .where(*filters)
            .order_by(Document.created_at.desc(), Document.id.asc())
            .limit(EXPORT_MAX_ROWS + 1)
        )
    ).all()

    truncated = len(rows) > EXPORT_MAX_ROWS

    if truncated:
        rows = rows[:EXPORT_MAX_ROWS]

    return render_documents_csv(list(rows)), len(rows), truncated
