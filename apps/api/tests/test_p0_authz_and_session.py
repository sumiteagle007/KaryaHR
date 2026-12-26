"""Live PostgreSQL P0 authorization and session regression tests.

These tests call the running KaryaHR API against the seeded acme-india workspace.
They skip when the API health endpoint is unavailable.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import redis

from tests.live_login import login_access_token

API_BASE = os.environ.get("KARYAHR_API_BASE", "http://127.0.0.1:18765")
REQUIRE_LIVE = os.environ.get("KARYAHR_REQUIRE_LIVE", "").strip().lower() in {"1", "true", "yes"}
DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
EMPLOYEE_EMAIL = "employee@acmeindia.in"
HR_EMAIL = "hr@acmeindia.in"
MANAGER_EMAIL = "manager@acmeindia.in"
TENANT_SLUG = "acme-india"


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
    return login_access_token(client, email)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_employee_cannot_see_other_attendance_reports_search_or_dashboard(
    client: httpx.Client,
) -> None:
    emp_token = _login(client, EMPLOYEE_EMAIL)
    hr_token = _login(client, HR_EMAIL)

    hr_dash = client.get("/api/v1/reports/dashboard", headers=_auth(hr_token))
    assert hr_dash.status_code == 200, hr_dash.text
    assert hr_dash.json()["total_headcount"] >= 2

    emp_dash = client.get("/api/v1/reports/dashboard", headers=_auth(emp_token))
    assert emp_dash.status_code == 200, emp_dash.text
    assert emp_dash.json()["total_headcount"] == 1

    today = date.today()
    start = (today - timedelta(days=14)).isoformat()
    end = today.isoformat()
    hr_att = client.get(
        f"/api/v1/attendance/daily?start_date={start}&end_date={end}",
        headers=_auth(hr_token),
    )
    emp_att = client.get(
        f"/api/v1/attendance/daily?start_date={start}&end_date={end}",
        headers=_auth(emp_token),
    )
    assert hr_att.status_code == 200, hr_att.text
    assert emp_att.status_code == 200, emp_att.text
    hr_emp_ids = {row["employee_id"] for row in hr_att.json()}
    emp_emp_ids = {row["employee_id"] for row in emp_att.json()}
    assert len(hr_emp_ids) <= 1
    assert len(emp_emp_ids) <= 1
    assert hr_emp_ids.isdisjoint(emp_emp_ids) or not hr_emp_ids or not emp_emp_ids

    hr_team = client.get(
        f"/api/v1/attendance/daily?start_date={start}&end_date={end}&scope=team",
        headers=_auth(hr_token),
    )
    emp_team = client.get(
        f"/api/v1/attendance/daily?start_date={start}&end_date={end}&scope=team",
        headers=_auth(emp_token),
    )
    assert hr_team.status_code == 200, hr_team.text
    assert emp_team.status_code == 403, emp_team.text
    team_ids = {row["employee_id"] for row in hr_team.json()}
    assert emp_emp_ids <= team_ids or not emp_emp_ids
    if hr_team.json():
        sample = hr_team.json()[0]
        assert "first_in_utc" in sample
        assert "last_out_utc" in sample
        assert "is_night_shift" in sample
        filtered = client.get(
            f"/api/v1/attendance/daily?start_date={start}&end_date={end}&scope=team"
            f"&employee_id={sample['employee_id']}&shift_kind=day",
            headers=_auth(hr_token),
        )
        assert filtered.status_code == 200, filtered.text
        assert {row["employee_id"] for row in filtered.json()} <= {sample["employee_id"]}
        night = client.get(
            f"/api/v1/attendance/daily?start_date={start}&end_date={end}&scope=team&shift_kind=night",
            headers=_auth(hr_token),
        )
        assert night.status_code == 200, night.text
        assert all(row["is_night_shift"] for row in night.json())

    emp_members = client.get("/api/v1/attendance/team-members", headers=_auth(emp_token))
    hr_members = client.get("/api/v1/attendance/team-members", headers=_auth(hr_token))
    assert emp_members.status_code == 403, emp_members.text
    assert hr_members.status_code == 200, hr_members.text
    assert all(row["employee_id"] not in hr_emp_ids for row in hr_members.json()) or not hr_emp_ids

    emp_export = client.get(
        f"/api/v1/attendance/daily/export?start_date={start}&end_date={end}",
        headers=_auth(emp_token),
    )
    manager_token = _login(client, MANAGER_EMAIL)
    manager_export = client.get(
        f"/api/v1/attendance/daily/export?start_date={start}&end_date={end}",
        headers=_auth(manager_token),
    )
    hr_export = client.get(
        f"/api/v1/attendance/daily/export?start_date={start}&end_date={end}",
        headers=_auth(hr_token),
    )
    assert emp_export.status_code == 403, emp_export.text
    assert manager_export.status_code == 200, manager_export.text
    assert hr_export.status_code == 200, hr_export.text
    assert manager_export.content[:2] == b"PK"
    assert hr_export.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    hr_leave = client.get("/api/v1/reports/leave_utilization", headers=_auth(hr_token))
    emp_leave = client.get("/api/v1/reports/leave_utilization", headers=_auth(emp_token))
    assert hr_leave.status_code == 200, hr_leave.text
    assert emp_leave.status_code == 200, emp_leave.text
    hr_codes = {row["emp_code"] for row in hr_leave.json()["rows"]}
    emp_codes = {row["emp_code"] for row in emp_leave.json()["rows"]}
    assert emp_codes
    if len(hr_codes) > 1:
        assert len(emp_codes) == 1
        assert emp_codes < hr_codes

    hr_headcount = client.get("/api/v1/reports/headcount_workforce", headers=_auth(hr_token))
    emp_headcount = client.get("/api/v1/reports/headcount_workforce", headers=_auth(emp_token))
    assert hr_headcount.status_code == 200
    assert emp_headcount.status_code == 200
    assert emp_headcount.json()["total_rows"] == 1
    assert hr_headcount.json()["total_rows"] >= emp_headcount.json()["total_rows"]

    search = client.get("/api/v1/reports/search?q=acme", headers=_auth(emp_token))
    assert search.status_code == 200, search.text
    employee_hits = [h for h in search.json()["hits"] if h["kind"] == "employee"]
    assert len(employee_hits) <= 1


def test_employee_cannot_cancel_another_employees_leave(client: httpx.Client) -> None:
    hr_token = _login(client, HR_EMAIL)
    emp_token = _login(client, EMPLOYEE_EMAIL)

    types = client.get("/api/v1/leave/types", headers=_auth(hr_token))
    assert types.status_code == 200, types.text
    leave_type_id = next(t["id"] for t in types.json() if t["code"] == "CL")

    me = client.get("/api/v1/auth/me", headers=_auth(hr_token))
    assert me.status_code == 200, me.text
    hr_employee_id = me.json().get("employee_id") or me.json().get("linked_employee_id")
    if not hr_employee_id:
        employees = client.get("/api/v1/employees?page=1&page_size=20", headers=_auth(hr_token))
        assert employees.status_code == 200, employees.text
        hr_employee_id = next(
            row["id"] for row in employees.json()["items"] if row["work_email"] == HR_EMAIL
        )

    start = date.today() + timedelta(days=21)
    while start.weekday() >= 5:
        start += timedelta(days=1)

    mine = client.get("/api/v1/leave/requests", headers=_auth(hr_token))
    assert mine.status_code == 200, mine.text
    pending = [r for r in mine.json() if r["status"] == "pending"]
    if pending:
        request_id = pending[0]["id"]
    else:
        created = client.post(
            "/api/v1/leave/requests",
            headers=_auth(hr_token),
            json={
                "leave_type_id": leave_type_id,
                "start_date": start.isoformat(),
                "end_date": start.isoformat(),
                "reason": "P0 scope regression coverage",
            },
        )
        if created.status_code == 409:
            credited = client.post(
                "/api/v1/leave/adjustments",
                headers=_auth(hr_token),
                json={
                    "employee_id": hr_employee_id,
                    "leave_type_id": leave_type_id,
                    "leave_year": start.year,
                    "delta_days": "2.00",
                    "reason": "P0 regression leave credit",
                },
            )
            assert credited.status_code == 200, credited.text
            created = client.post(
                "/api/v1/leave/requests",
                headers=_auth(hr_token),
                json={
                    "leave_type_id": leave_type_id,
                    "start_date": start.isoformat(),
                    "end_date": start.isoformat(),
                    "reason": "P0 scope regression coverage",
                },
            )
        assert created.status_code == 201, created.text
        request_id = created.json()["id"]

    forbidden = client.post(
        f"/api/v1/leave/requests/{request_id}/cancel",
        headers=_auth(emp_token),
    )
    assert forbidden.status_code == 403, forbidden.text

    still_there = client.get("/api/v1/leave/requests", headers=_auth(hr_token))
    assert still_there.status_code == 200
    match = next(r for r in still_there.json() if r["id"] == request_id)
    assert match["status"] == "pending"


def test_employee_cannot_reply_to_another_employees_hr_query(client: httpx.Client) -> None:
    hr_token = _login(client, HR_EMAIL)
    emp_token = _login(client, EMPLOYEE_EMAIL)

    created = client.post(
        "/api/v1/ess/queries",
        headers=_auth(hr_token),
        json={
            "category": "policy",
            "subject": "P0 ticket ownership check",
            "message": "Please confirm this ticket stays private.",
        },
    )
    assert created.status_code == 201, created.text
    query_id = created.json()["id"]

    forbidden = client.post(
        f"/api/v1/ess/queries/{query_id}/reply",
        headers=_auth(emp_token),
        json={"message": "Trying to reply on someone else's ticket."},
    )
    assert forbidden.status_code == 403, forbidden.text

    own_reply = client.post(
        f"/api/v1/ess/queries/{query_id}/reply",
        headers=_auth(hr_token),
        json={"message": "Owner follow-up is allowed."},
    )
    assert own_reply.status_code == 200, own_reply.text


def _latest_reset_code(email: str) -> str:
    outbox = Path(os.environ.get("MAIL_OUTBOX_PATH", "/tmp/karyahr-mail-outbox.jsonl"))
    assert outbox.exists(), f"Password reset outbox is missing: {outbox}"
    code: str | None = None
    for line in outbox.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record.get("to") != email or record.get("subject") != "Your KaryaHR password reset code":
            continue
        match = re.search(r"Reset code: (\S+)", str(record.get("text_body") or ""))
        if match:
            code = match.group(1)
    assert code, "Password reset email did not contain a reset code"
    return code


def test_refresh_cookie_dies_after_password_reset(client: httpx.Client) -> None:
    login = client.post(
        "/api/v1/auth/login",
        json={"email": EMPLOYEE_EMAIL, "password": DEMO_PASSWORD, "tenant_slug": TENANT_SLUG},
    )
    assert login.status_code == 200, login.text
    assert login.json()["status"] == "authenticated"
    refresh_cookie = login.cookies.get("karyahr_refresh_token")
    assert refresh_cookie

    forgot = client.post("/api/v1/auth/forgot-password", json={"email": EMPLOYEE_EMAIL})
    assert forgot.status_code == 200, forgot.text
    assert forgot.json().get("debug_reset_token") is None
    debug_token = _latest_reset_code(EMPLOYEE_EMAIL)

    new_password = "KaryaReset#2026Tmp"
    reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "email": EMPLOYEE_EMAIL,
            "reset_token": debug_token,
            "new_password": new_password,
        },
    )
    assert reset.status_code == 200, reset.text

    try:
        refreshed = client.post("/api/v1/auth/refresh")
        assert refreshed.status_code == 401, refreshed.text
    finally:
        redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")).delete(
            f"auth_rl:forgot_pw:127.0.0.1:{EMPLOYEE_EMAIL}"
        )
        restore_forgot = client.post("/api/v1/auth/forgot-password", json={"email": EMPLOYEE_EMAIL})
        assert restore_forgot.status_code == 200, restore_forgot.text
        assert restore_forgot.json().get("debug_reset_token") is None
        restore_token = _latest_reset_code(EMPLOYEE_EMAIL)
        restored = client.post(
            "/api/v1/auth/reset-password",
            json={
                "email": EMPLOYEE_EMAIL,
                "reset_token": restore_token,
                "new_password": DEMO_PASSWORD,
            },
        )
        assert restored.status_code == 200, restored.text
        relogin = client.post(
            "/api/v1/auth/login",
            json={"email": EMPLOYEE_EMAIL, "password": DEMO_PASSWORD, "tenant_slug": TENANT_SLUG},
        )
        assert relogin.status_code == 200, relogin.text
        assert relogin.json()["status"] == "authenticated"
