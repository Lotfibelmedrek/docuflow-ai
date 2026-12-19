"""Integration tests for business analytics endpoints and CSV export."""

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.audit_event import AuditEvent


async def _overview(client, principal):
    response = await client.get(
        f"/api/v1/analytics/overview?organization_id={principal.organization_id}",
        headers=principal.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_overview_empty_workspace_returns_no_invented_values(
    client,
    make_principal,
):
    tenant = await make_principal()

    data = await _overview(client, tenant)

    assert data["organization_id"] == str(tenant.organization_id)
    assert data["has_data"] is False
    assert data["invoice_totals_by_month_currency"] == []
    assert data["invoice_document_count"] == 0
    assert data["supplier_distribution"] == []
    assert data["due_dates"]["overdue"]["document_count"] == 0
    assert data["due_dates"]["upcoming"]["document_count"] == 0
    assert data["due_dates"]["without_due_date"]["document_count"] == 0
    assert data["due_dates"]["overdue_documents"] == []
    assert data["confidence"]["average_classification_confidence"] is None
    assert data["confidence"]["average_field_confidence"] is None
    assert data["confidence"]["by_document_type"] == []
    assert data["review_workload"]["pending"] == 0
    assert data["review_workload"]["actions_last_7_days"] == {}
    assert data["review_workload"]["decisions_by_reviewer"] == []
    assert data["extraction_by_type"] == []


async def test_overview_aggregates_invoice_supplier_due_confidence_and_review(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal(role="owner")
    outsider = await make_principal(role="owner")
    org = tenant.organization_id
    user = tenant.user_id

    doc_a = await make_document(
        org,
        user,
        filename="facture-a.pdf",
        document_type="invoice",
        classification_confidence=0.9,
        structured_data={
            "document_number": "FAC-A",
            "issue_date": "2026-01-15",
            "due_date": "2020-01-01",
            "currency": "eur",
            "vendor": "Alpha SAS",
            "subtotal": 100.0,
            "tax_amount": 20.0,
            "total_amount": 120.0,
        },
        field_metadata={
            "total_amount": {"source": "rule", "confidence": 0.8},
            "vendor": {"source": "rule", "confidence": 0.6},
        },
    )
    await make_document(
        org,
        user,
        filename="facture-b.pdf",
        document_type="invoice",
        classification_confidence=0.5,
        structured_data={
            "document_number": "FAC-B",
            "issue_date": "2026-01-20",
            "due_date": "2099-01-01",
            "currency": "EUR",
            "vendor": "Alpha SAS",
            "subtotal": 50.0,
            "tax_amount": 10.0,
            "total_amount": 60.0,
        },
        field_metadata={
            "vendor": {"source": "llm", "confidence": 0.4},
        },
    )
    await make_document(
        org,
        user,
        filename="facture-c.pdf",
        document_type="invoice",
        classification_confidence=0.7,
        structured_data={
            "document_number": "FAC-C",
            "issue_date": "2026-02-05",
            "currency": "USD",
            "vendor": "Beta SARL",
            "total_amount": 200.0,
        },
    )
    doc_d = await make_document(
        org,
        user,
        filename="facture-d.pdf",
        document_type="invoice",
        classification_confidence=0.3,
        structured_data={
            "document_number": "FAC-D",
            "issue_date": "2026-02-10",
            "currency": "EUR",
            "vendor": "Gamma",
            "total_amount": 999.0,
        },
    )
    await make_document(
        org,
        user,
        filename="facture-e.pdf",
        document_type="invoice",
        classification_confidence=None,
        structured_data={"vendor": "NoTotal"},
    )
    await make_document(
        org,
        user,
        filename="contrat.pdf",
        document_type="contract",
        classification_confidence=0.7,
        structured_data={"document_number": "CT-1"},
    )
    await make_document(
        org,
        user,
        filename="broken.pdf",
        status="failed",
        document_type="invoice",
        classification_confidence=None,
        structured_data=None,
    )
    await make_document(
        outsider.organization_id,
        outsider.user_id,
        filename="other-tenant.pdf",
        document_type="invoice",
        classification_confidence=0.99,
        structured_data={
            "issue_date": "2026-01-01",
            "currency": "EUR",
            "vendor": "Other Tenant",
            "total_amount": 5000.0,
        },
    )

    approved = await client.post(
        f"/api/v1/documents/{doc_a.id}/validate?organization_id={org}",
        headers=tenant.headers,
        json={"status": "validated", "expected_version": 0},
    )
    rejected = await client.post(
        f"/api/v1/documents/{doc_d.id}/validate?organization_id={org}",
        headers=tenant.headers,
        json={
            "status": "rejected",
            "note": "Wrong extraction",
            "expected_version": 0,
        },
    )
    assert approved.status_code == 200, approved.text
    assert rejected.status_code == 200, rejected.text

    data = await _overview(client, tenant)

    assert data["has_data"] is True
    assert data["invoice_document_count"] == 3
    assert data["invoice_totals_by_month_currency"] == [
        {
            "month": "2026-01",
            "currency": "EUR",
            "document_count": 2,
            "total_amount": 180.0,
            "subtotal": 150.0,
            "subtotal_count": 2,
            "tax_amount": 30.0,
        },
        {
            "month": "2026-02",
            "currency": "USD",
            "document_count": 1,
            "total_amount": 200.0,
            "subtotal": None,
            "subtotal_count": 0,
            "tax_amount": None,
        },
    ]
    assert data["supplier_distribution"] == [
        {
            "vendor": "Alpha SAS",
            "currency": "EUR",
            "document_count": 2,
            "total_amount": 180.0,
        },
        {
            "vendor": "Beta SARL",
            "currency": "USD",
            "document_count": 1,
            "total_amount": 200.0,
        },
        {
            "vendor": "NoTotal",
            "currency": None,
            "document_count": 1,
            "total_amount": None,
        },
    ]

    due = data["due_dates"]
    assert due["overdue"] == {
        "document_count": 1,
        "by_currency": [
            {
                "currency": "EUR",
                "document_count": 1,
                "total_amount": 120.0,
            }
        ],
    }
    assert due["upcoming"] == {
        "document_count": 1,
        "by_currency": [
            {
                "currency": "EUR",
                "document_count": 1,
                "total_amount": 60.0,
            }
        ],
    }
    assert due["without_due_date"] == {
        "document_count": 1,
        "by_currency": [
            {
                "currency": "USD",
                "document_count": 1,
                "total_amount": 200.0,
            }
        ],
    }
    assert len(due["overdue_documents"]) == 1
    overdue_doc = due["overdue_documents"][0]
    assert overdue_doc["id"] == str(doc_a.id)
    assert overdue_doc["document_number"] == "FAC-A"
    assert overdue_doc["vendor"] == "Alpha SAS"
    assert overdue_doc["days_overdue"] > 0
    assert overdue_doc["total_amount"] == 120.0

    confidence = data["confidence"]
    assert confidence["average_classification_confidence"] == 0.62
    assert confidence["classification_confidence_count"] == 5
    assert confidence["average_field_confidence"] == 0.6
    assert confidence["field_confidence_count"] == 3

    by_type = {
        row["document_type"]: row
        for row in confidence["by_document_type"]
    }
    assert by_type["invoice"]["processed_count"] == 5
    assert by_type["invoice"]["average_classification_confidence"] == 0.6
    assert by_type["invoice"]["average_field_confidence"] == 0.6
    assert by_type["invoice"]["field_count"] == 3
    assert by_type["contract"]["average_classification_confidence"] == 0.7
    assert by_type["contract"]["average_field_confidence"] is None

    workload = data["review_workload"]
    assert workload["pending"] == 4
    assert workload["validated"] == 1
    assert workload["rejected"] == 1
    assert workload["total_processed"] == 6
    assert workload["oldest_pending_created_at"] is not None
    assert workload["oldest_pending_age_hours"] >= 0
    assert workload["actions_last_7_days"] == {
        "approve": 1,
        "reject": 1,
    }
    assert len(workload["decisions_by_reviewer"]) == 1
    assert workload["decisions_by_reviewer"][0]["decision_count"] == 2

    extraction = {
        row["document_type"]: row
        for row in data["extraction_by_type"]
    }
    assert extraction["invoice"] == {
        "document_type": "invoice",
        "total": 6,
        "processed": 5,
        "failed": 1,
        "in_progress": 0,
        "success_rate": 83.3,
        "average_classification_confidence": 0.6,
    }
    assert extraction["contract"] == {
        "document_type": "contract",
        "total": 1,
        "processed": 1,
        "failed": 0,
        "in_progress": 0,
        "success_rate": 100.0,
        "average_classification_confidence": 0.7,
    }

    outsider_data = await _overview(client, outsider)
    assert outsider_data["invoice_document_count"] == 1
    assert outsider_data["supplier_distribution"][0]["vendor"] == "Other Tenant"
    assert "Alpha SAS" not in str(outsider_data)


async def test_overview_tracks_in_progress_and_due_date_buckets(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal()
    org = tenant.organization_id
    user = tenant.user_id

    await make_document(
        org,
        user,
        filename="queued.pdf",
        status="uploaded",
        document_type=None,
        classification_confidence=None,
        structured_data=None,
    )
    await make_document(
        org,
        user,
        filename="processing.pdf",
        status="processing",
        document_type=None,
        classification_confidence=None,
        structured_data=None,
    )
    await make_document(
        org,
        user,
        filename="invalid-json-date.pdf",
        document_type="invoice",
        classification_confidence=0.5,
        structured_data={
            "due_date": "not-a-date",
            "currency": "EUR",
            "total_amount": 10.0,
        },
    )

    data = await _overview(client, tenant)

    extraction = {
        row["document_type"]: row
        for row in data["extraction_by_type"]
    }
    assert extraction["unclassified"] == {
        "document_type": "unclassified",
        "total": 2,
        "processed": 0,
        "failed": 0,
        "in_progress": 2,
        "success_rate": None,
        "average_classification_confidence": None,
    }
    assert data["due_dates"]["without_due_date"]["document_count"] == 1
    assert data["due_dates"]["overdue"]["document_count"] == 0
    assert data["due_dates"]["upcoming"]["document_count"] == 0


async def test_csv_export_requires_role_is_scoped_and_audited(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal(role="owner")
    viewer = await make_principal(
        role="viewer",
        organization_id=tenant.organization_id,
    )
    outsider = await make_principal(role="owner")
    org = tenant.organization_id

    invoice = await make_document(
        org,
        tenant.user_id,
        filename="facture-export.csv",
        document_type="invoice",
        classification_confidence=0.9,
        validation_status="validated",
        structured_data={
            "document_number": "FAC-EXP-1",
            "issue_date": "2026-03-12",
            "due_date": "2026-04-12",
            "currency": "EUR",
            "vendor": '=HYPERLINK("http://evil.example")',
            "customer": "Horizon",
            "total_amount": 120.0,
            "line_items": [{"description": "Prestation"}],
        },
        extraction_warnings=[{"code": "missing_currency"}],
    )
    contract = await make_document(
        org,
        tenant.user_id,
        filename="contrat-export.pdf",
        document_type="contract",
        classification_confidence=0.8,
        structured_data={"document_number": "CT-EXP-1"},
    )
    await make_document(
        outsider.organization_id,
        outsider.user_id,
        filename="secret-other.pdf",
        document_type="invoice",
        structured_data={
            "document_number": "SECRET-OTHER",
            "vendor": "Secret Other Vendor",
            "total_amount": 777.0,
        },
    )

    viewer_overview = await client.get(
        f"/api/v1/analytics/overview?organization_id={org}",
        headers=viewer.headers,
    )
    viewer_export = await client.get(
        f"/api/v1/analytics/export?organization_id={org}",
        headers=viewer.headers,
    )
    outsider_export = await client.get(
        f"/api/v1/analytics/export?organization_id={org}",
        headers=outsider.headers,
    )
    invalid_filter = await client.get(
        (
            f"/api/v1/analytics/export?organization_id={org}"
            "&document_type=unknown-type"
        ),
        headers=tenant.headers,
    )

    assert viewer_overview.status_code == 200
    assert viewer_export.status_code == 403
    assert viewer_export.json()["error_code"] == "forbidden"
    assert outsider_export.status_code == 403
    assert outsider_export.json()["error_code"] == "forbidden"
    assert invalid_filter.status_code == 400
    assert invalid_filter.json()["error_code"] == "bad_request"

    exported = await client.get(
        f"/api/v1/analytics/export?organization_id={org}",
        headers=tenant.headers,
    )

    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=\"docuflow-analytics-" in exported.headers[
        "content-disposition"
    ]
    assert exported.headers["x-export-rows"] == "2"
    assert exported.headers["x-export-truncated"] == "false"

    body = exported.content.decode("utf-8")
    lines = body.strip().split("\r\n")
    assert lines[0].startswith("document_id,filename,document_type")
    assert len(lines) == 3
    assert str(invoice.id) in body
    assert "FAC-EXP-1" in body
    assert "\"'=HYPERLINK(\"\"http://evil.example\"\")\"" in body
    assert str(contract.id) in body
    assert "SECRET-OTHER" not in body
    assert "Secret Other Vendor" not in body

    filtered = await client.get(
        (
            f"/api/v1/analytics/export?organization_id={org}"
            "&document_type=invoice"
        ),
        headers=tenant.headers,
    )

    assert filtered.status_code == 200
    assert filtered.headers["x-export-rows"] == "1"
    filtered_body = filtered.content.decode("utf-8")
    assert "FAC-EXP-1" in filtered_body
    assert "CT-EXP-1" not in filtered_body
    assert "Secret Other Vendor" not in filtered_body

    async with AsyncSessionLocal() as db:
        events = (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type == "analytics.exported")
                .order_by(AuditEvent.created_at.asc())
            )
        ).scalars().all()

    assert len(events) == 2
    assert events[0].organization_id == org
    assert events[0].actor_user_id == tenant.user_id
    assert events[0].metadata_json["row_count"] == 2
    assert events[0].metadata_json["document_type"] is None
    assert events[1].metadata_json["row_count"] == 1
    assert events[1].metadata_json["document_type"] == "invoice"
