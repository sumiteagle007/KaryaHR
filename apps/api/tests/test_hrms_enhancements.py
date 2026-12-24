"""Unit tests for employee codes, reporting rules, assets, breaks, and team attendance."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from src.attendance.breaks import _duration_seconds
from src.core.exceptions import ConflictError, ValidationError
from src.employees.validation import normalize_emp_code, validate_no_reporting_cycle

API_BASE = os.environ.get("KARYAHR_API_BASE", "http://127.0.0.1:8000")
DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "KaryaUAT#2026")
TENANT_SLUG = "acme-india"


def test_emp_code_normalization_and_invalid_values() -> None:
    assert normalize_emp_code(" emp-001 ") == "EMP-001"
    with pytest.raises(ValidationError):
        normalize_emp_code("A")
    with pytest.raises(ValidationError):
        normalize_emp_code("EMP 001")


async def test_reporting_manager_is_not_required() -> None:
    import uuid

    from src.employees.hierarchy import assert_reporting_manager

    await assert_reporting_manager(
        session=None,  # type: ignore[arg-type]
        tenant_id=uuid.uuid4(),
        employee_id=None,
        manager_id=None,
        role_codes=["employee"],
        required=False,
    )


def test_reporting_cycle_is_rejected() -> None:
    e1, e2, e3 = __import__("uuid").uuid4(), __import__("uuid").uuid4(), __import__("uuid").uuid4()
    emp_map = {e1: None, e2: e1, e3: e2}
    with pytest.raises(ConflictError):
        validate_no_reporting_cycle(e1, e3, emp_map)
    validate_no_reporting_cycle(e3, e1, emp_map)


def test_break_duration_and_midnight_close() -> None:
    started = datetime(2026, 12, 24, 23, 50, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)
    midnight = datetime(2026, 12, 25, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)
    assert _duration_seconds(started, midnight) == 10 * 60
    assert _duration_seconds(started, started) == 0


def test_asset_serial_pattern() -> None:
    import re

    serial_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,119}$")
    assert serial_re.fullmatch("SN-BLR-2026-041")
    assert not serial_re.fullmatch("x")
    assert not serial_re.fullmatch("serial with spaces")


@pytest.fixture
def live_client() -> httpx.Client:
    with httpx.Client(base_url=API_BASE, timeout=20.0) as http:
        try:
            health = http.get("/health")
        except httpx.HTTPError as exc:
            pytest.skip(f"KaryaHR API is not reachable: {exc}")
        if health.status_code != 200:
            pytest.skip("KaryaHR API health check failed")
        yield http


def _login(client: httpx.Client, email: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": DEMO_PASSWORD, "tenant_slug": TENANT_SLUG},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "authenticated", body
    return str(body["access_token"])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_live_org_chart_breaks_and_assets(live_client: httpx.Client) -> None:
    hr = _login(live_client, "hr@acmeindia.in")
    chart = live_client.get("/api/v1/employees/org-chart", headers=_auth(hr))
    assert chart.status_code == 200, chart.text
    assert isinstance(chart.json(), list)

    types = live_client.get("/api/v1/onboarding/asset-types", headers=_auth(hr))
    assert types.status_code == 200, types.text
    names = {row["name"] for row in types.json()}
    assert {"Laptop", "Monitor", "Mobile", "ID Card", "Accessories"} <= names

    today = live_client.get("/api/v1/attendance/breaks/today", headers=_auth(hr))
    assert today.status_code == 200, today.text
    started = live_client.post("/api/v1/attendance/breaks/start", headers=_auth(hr))
    if started.status_code == 201:
        ended = live_client.post("/api/v1/attendance/breaks/end", headers=_auth(hr))
        assert ended.status_code == 200, ended.text
    else:
        assert started.status_code == 409, started.text

    team = live_client.get("/api/v1/attendance/team-today", headers=_auth(hr))
    assert team.status_code == 200, team.text
    assert "present_count" in team.json()
