"""Cross-tenant isolation matrix over real HTTP + PostgreSQL."""

import uuid

import httpx
import pytest


def _document_endpoints(document_id):
    return [
        ("GET", f"/api/v1/documents/{document_id}", None),
        ("GET", f"/api/v1/documents/{document_id}/text", None),
        ("GET", f"/api/v1/documents/{document_id}/download", None),
        ("POST", f"/api/v1/documents/{document_id}/validate", {"status": "validated"}),
        (
            "POST",
            f"/api/v1/documents/{document_id}/reprocess",
            None,
        ),
        (
            "PATCH",
            f"/api/v1/documents/{document_id}/structured-data",
            {"structured_data": {"document_number": "X"}},
        ),
        ("GET", f"/api/v1/documents/{document_id}/review-events", None),
        ("DELETE", f"/api/v1/documents/{document_id}", None),
    ]


@pytest.mark.parametrize(
    "method,path_template,body",
    [
        ("GET", "/api/v1/documents", None),
        ("GET", "/api/v1/documents/stats", None),
        ("POST", "/api/v1/documents/ask", {"question": "Any totals?"}),
        ("GET", "/api/v1/reviews/queue", None),
        ("GET", "/api/v1/jobs", None),
        ("GET", "/api/v1/analytics/overview", None),
        ("GET", "/api/v1/analytics/export", None),
    ],
)
async def test_cross_tenant_listing_endpoints_are_forbidden(
    client,
    make_principal,
    method,
    path_template,
    body,
):
    owner = await make_principal()
    outsider = await make_principal()
    payload = body

    if isinstance(payload, dict) and "question" in payload:
        payload = {**payload, "organization_id": str(owner.organization_id)}

    response = await client.request(
        method,
        f"{path_template}?organization_id={owner.organization_id}",
        headers=outsider.headers,
        json=payload,
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "forbidden"


@pytest.mark.parametrize(
    "method,path_template,body",
    _document_endpoints(uuid.UUID(int=0)),
)
async def test_cross_tenant_document_endpoints_are_forbidden(
    client,
    make_principal,
    make_document,
    method,
    path_template,
    body,
):
    owner = await make_principal()
    outsider = await make_principal()
    document = await make_document(owner.organization_id, owner.user_id)
    path = path_template.replace(str(uuid.UUID(int=0)), str(document.id))

    response = await client.request(
        method,
        f"{path}?organization_id={owner.organization_id}",
        headers=outsider.headers,
        json=body,
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "forbidden"


async def test_cross_tenant_upload_is_forbidden(
    client,
    make_principal,
):
    owner = await make_principal()
    outsider = await make_principal()

    response = await client.post(
        f"/api/v1/documents/upload?organization_id={owner.organization_id}",
        headers=outsider.headers,
        files={"file": ("test.pdf", b"%PDF-1.4\n", "application/pdf")},
        data={"organization_id": str(owner.organization_id)},
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "forbidden"


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/api/v1/organizations/{org}", None),
        ("POST", "/api/v1/organizations/{org}/members", {"email": "nobody@example.com", "role": "viewer"}),
        ("PATCH", "/api/v1/organizations/{org}/members/{user}", {"role": "viewer"}),
        ("DELETE", "/api/v1/organizations/{org}/members/{user}", None),
        ("POST", "/api/v1/organizations/{org}/leave", None),
        ("POST", "/api/v1/organizations/{org}/transfer", {"user_id": None}),
    ],
)
async def test_cross_tenant_organization_endpoints_are_forbidden(
    client,
    make_principal,
    method,
    path,
    body,
):
    owner = await make_principal()
    outsider = await make_principal()
    url = path.format(
        org=owner.organization_id,
        user=owner.user_id,
    )
    payload = body

    if payload is not None and "user_id" in payload:
        payload = {"user_id": str(owner.user_id)}

    response = await client.request(
        method,
        url,
        headers=outsider.headers,
        json=payload,
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "forbidden"


async def test_unauthenticated_org_scoped_request_is_rejected(
    client,
    make_principal,
):
    owner = await make_principal()

    response = await client.get(
        f"/api/v1/documents?organization_id={owner.organization_id}"
    )

    assert response.status_code == 401
    assert response.json()["error_code"] == "unauthorized"


async def test_tenant_listing_and_stats_only_show_own_documents(
    client,
    make_principal,
    make_document,
):
    tenant_a = await make_principal()
    tenant_b = await make_principal()
    await make_document(tenant_a.organization_id, tenant_a.user_id)
    await make_document(tenant_a.organization_id, tenant_a.user_id)

    list_a = await client.get(
        f"/api/v1/documents?organization_id={tenant_a.organization_id}",
        headers=tenant_a.headers,
    )
    list_b = await client.get(
        f"/api/v1/documents?organization_id={tenant_b.organization_id}",
        headers=tenant_b.headers,
    )
    stats_b = await client.get(
        f"/api/v1/documents/stats?organization_id={tenant_b.organization_id}",
        headers=tenant_b.headers,
    )
    queue_b = await client.get(
        f"/api/v1/reviews/queue?organization_id={tenant_b.organization_id}",
        headers=tenant_b.headers,
    )
    jobs_b = await client.get(
        f"/api/v1/jobs?organization_id={tenant_b.organization_id}",
        headers=tenant_b.headers,
    )

    assert list_a.status_code == 200
    assert list_a.json()["total"] == 2
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0
    assert stats_b.status_code == 200
    assert stats_b.json()["total"] == 0
    assert queue_b.status_code == 200
    assert queue_b.json()["total"] == 0
    assert jobs_b.status_code == 200
    assert jobs_b.json()["jobs"] == []


async def test_viewer_role_is_read_only_within_own_tenant(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal(role="owner")
    viewer = await make_principal(
        role="viewer",
        organization_id=tenant.organization_id,
    )
    document = await make_document(tenant.organization_id, tenant.user_id)

    read = await client.get(
        f"/api/v1/documents/{document.id}?organization_id={tenant.organization_id}",
        headers=viewer.headers,
    )
    validate = await client.post(
        f"/api/v1/documents/{document.id}/validate?organization_id={tenant.organization_id}",
        headers=viewer.headers,
        json={"status": "validated"},
    )
    delete = await client.delete(
        f"/api/v1/documents/{document.id}?organization_id={tenant.organization_id}",
        headers=viewer.headers,
    )

    assert read.status_code == 200
    assert validate.status_code == 403
    assert delete.status_code == 403


async def test_owner_can_review_edit_and_audit_events(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal(role="owner")
    reviewer = await make_principal(
        role="reviewer",
        organization_id=tenant.organization_id,
    )
    document = await make_document(tenant.organization_id, tenant.user_id)

    edited = await client.patch(
        f"/api/v1/documents/{document.id}/structured-data?organization_id={tenant.organization_id}",
        headers=reviewer.headers,
        json={
            "structured_data": {
                "total_amount": 130.0,
            },
            "expected_version": 0,
        },
    )
    stale = await client.post(
        f"/api/v1/documents/{document.id}/validate?organization_id={tenant.organization_id}",
        headers=reviewer.headers,
        json={"status": "validated", "expected_version": 0},
    )
    approved = await client.post(
        f"/api/v1/documents/{document.id}/validate?organization_id={tenant.organization_id}",
        headers=reviewer.headers,
        json={
            "status": "validated",
            "note": "Checked against source",
            "expected_version": 1,
        },
    )
    events = await client.get(
        f"/api/v1/documents/{document.id}/review-events?organization_id={tenant.organization_id}",
        headers=reviewer.headers,
    )

    assert edited.status_code == 200, edited.text
    assert edited.json()["review_version"] == 1
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "conflict"
    assert approved.status_code == 200
    assert approved.json()["validation_status"] == "validated"
    assert events.status_code == 200
    assert [event["action"] for event in events.json()["events"]] == [
        "approve",
        "edit",
    ]


async def test_document_download_uses_signed_redirect(
    client,
    make_principal,
    make_document,
):
    tenant = await make_principal()
    document = await make_document(tenant.organization_id, tenant.user_id)

    response = await client.get(
        f"/api/v1/documents/{document.id}/download?organization_id={tenant.organization_id}",
        headers=tenant.headers,
        follow_redirects=False,
    )

    assert response.status_code == 307
    location = response.headers["location"]
    assert "X-Amz-Signature=" in location
    assert "X-Amz-Expires=60" in location
    assert "response-content-disposition" in location
    assert "attachment" in location


async def test_http_client_is_httpx_async_client(client):
    assert isinstance(client, httpx.AsyncClient)
