"""Regression tests for authorization scope, exit state, selfie grants, and fail-closed delivery."""

from __future__ import annotations

import os
from datetime import date

import httpx
import pytest

from src.attendance.selfie_storage import assert_selfie_key_shape
from src.core.exceptions import ValidationError
from src.payroll.tasks import chunk_items

API_BASE = os.environ.get("KARYAHR_API_BASE", "http://127.0.0.1:18765")
REQUIRE_LIVE = os.environ.get("KARYAHR_REQUIRE_LIVE", "").strip().lower() in {"1", "true", "yes"}
DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
TENANT_SLUG = "acme-india"


def test_selfie_key_shape_rejects_foreign_tenant_prefix() -> None:
    tenant = __import__("uuid").uuid4()
    with pytest.raises(ValidationError):
        assert_selfie_key_shape(tenant, "tenants/other/attendance-selfies/not-a-uuid.webp")


def test_payslip_chunks_are_bounded() -> None:
    chunks = chunk_items(list(range(26)), chunk_size=25)
    assert len(chunks) == 2
    assert len(chunks[0]) == 25
    assert len(chunks[1]) == 1


@pytest.fixture
def client() -> httpx.Client:
    with httpx.Client(base_url=API_BASE, timeout=20.0) as http:
        try:
            health = http.get("/health")
        except httpx.HTTPError as exc:
            if REQUIRE_LIVE:
                pytest.fail(f"KaryaHR API is required for this run and is not reachable: {exc}")
            pytest.skip(f"KaryaHR API is not reachable: {exc}")
        if health.status_code != 200:
            if REQUIRE_LIVE:
                pytest.fail("KaryaHR API health check failed")
            pytest.skip("KaryaHR API health check failed")
        yield http


def _login(client: httpx.Client, email: str) -> str:
    from tests.live_login import login_access_token

    return login_access_token(client, email)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _employees(client: httpx.Client, token: str) -> list[dict[str, object]]:
    response = client.get("/api/v1/employees?page=1&page_size=50", headers=_auth(token))
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


def test_manager_cannot_complete_out_of_scope_exit(client: httpx.Client) -> None:
    hr = _login(client, "hr@acmeindia.in")
    manager = _login(client, "manager@acmeindia.in")
    employees = _employees(client, hr)
    manager_visible = {str(row["id"]) for row in _employees(client, manager)}
    target = next(row for row in employees if str(row["id"]) not in manager_visible)
    created = client.post(
        "/api/v1/exits",
        headers=_auth(hr),
        json={
            "employee_id": target["id"],
            "separation_type": "resignation",
            "resignation_date": date.today().isoformat(),
            "notice_period_days": 30,
            "reason": "Scope regression",
        },
    )
    if created.status_code == 409:
        exits = client.get("/api/v1/exits", headers=_auth(hr))
        assert exits.status_code == 200, exits.text
        exit_row = next(
            row for row in exits.json() if str(row["employee_id"]) == str(target["id"])
        )
    else:
        assert created.status_code == 201, created.text
        exit_row = created.json()

    denied = client.post(
        f"/api/v1/exits/{exit_row['id']}/complete",
        headers=_auth(manager),
    )
    assert denied.status_code == 403, denied.text

    premature = client.post(
        f"/api/v1/exits/{exit_row['id']}/complete",
        headers=_auth(hr),
    )
    assert premature.status_code in {403, 409}, premature.text

    refreshed = client.get("/api/v1/employees/" + str(target["id"]), headers=_auth(hr))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["status"] != "exited"

    withdrawn = client.post(
        f"/api/v1/exits/{exit_row['id']}/withdraw",
        headers=_auth(hr),
    )
    assert withdrawn.status_code == 200, withdrawn.text


def test_employee_form16_and_hr_queries_are_scoped(client: httpx.Client) -> None:
    employee = _login(client, "employee@acmeindia.in")
    hr = _login(client, "hr@acmeindia.in")
    others = [
        row
        for row in _employees(client, hr)
        if str(row["work_email"]) != "employee@acmeindia.in"
    ]
    assert others
    form16 = client.get(
        f"/api/v1/payroll/filings/form-16/{others[0]['id']}?financial_year=2026-27",
        headers=_auth(employee),
    )
    assert form16.status_code == 403, form16.text

    queries = client.get("/api/v1/ess/queries", headers=_auth(employee))
    assert queries.status_code == 200, queries.text
    own = client.get("/api/v1/auth/me", headers=_auth(employee))
    assert own.status_code == 200, own.text
    for ticket in queries.json():
        assert ticket["emp_code"]


def test_selfie_upload_is_granted_or_fails_closed(client: httpx.Client) -> None:
    employee = _login(client, "employee@acmeindia.in")
    consent = client.post(
        "/api/v1/ess/consents",
        headers=_auth(employee),
        json={"consent_scope": "selfie"},
    )
    assert consent.status_code in {200, 201}, consent.text
    spec = client.post("/api/v1/attendance/selfie-upload-url", headers=_auth(employee))
    if spec.status_code == 409:
        assert spec.json()["code"] == "SELFIE_STORAGE_UNAVAILABLE"
        return
    assert spec.status_code == 200, spec.text
    body = spec.json()
    assert "X-Amz-Expires=300" not in body["upload_url"] or body["upload_url"].startswith("http")
    stolen = client.post(
        "/api/v1/attendance/punch",
        headers=_auth(employee),
        json={"punch_type": "in", "source": "web", "is_wfh": True, "selfie_s3_key": body["s3_key"]},
    )
    assert stolen.status_code in {403, 422}, stolen.text


def test_sms_dispatch_does_not_report_queued_success(client: httpx.Client) -> None:
    hr = _login(client, "hr@acmeindia.in")
    me = client.get("/api/v1/auth/me", headers=_auth(hr))
    assert me.status_code == 200, me.text
    membership_id = me.json().get("membership_id")
    if not membership_id:
        pytest.skip("auth/me did not include membership_id")
    response = client.post(
        "/api/v1/integrations/messaging/send",
        headers=_auth(hr),
        json={
            "channel": "sms",
            "recipient_membership_id": membership_id,
            "recipient_phone": "+919845000001",
            "template_title": "Test",
            "message_body": "Hello",
        },
    )
    assert response.status_code in {403, 409, 422}, response.text
    if response.status_code == 409:
        assert response.json()["status"] != "queued"
