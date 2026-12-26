"""Platform Console contract, lock rules, and authorization smoke tests."""

from __future__ import annotations

import os

import httpx
import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.platform.console_service import WORKSPACE_DELETION_RETENTION_DAYS
from src.platform.locks import ACCESS_TEMPORARILY_DISABLED

API_BASE = os.environ.get("KARYAHR_API_BASE", "http://127.0.0.1:8000")
DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
PLATFORM_EMAIL = os.environ.get("KARYAHR_PLATFORM_ADMIN_EMAIL", "")
PLATFORM_PASSWORD = os.environ.get("KARYAHR_PLATFORM_ADMIN_PASSWORD", "")
PLATFORM_MFA_SECRET = os.environ.get("KARYAHR_PLATFORM_ADMIN_MFA_SECRET", "")
TENANT_SLUG = "acme-india"


def test_access_disabled_message_matches_requirement() -> None:
    assert ACCESS_TEMPORARILY_DISABLED == "Access is temporarily disabled."
    assert WORKSPACE_DELETION_RETENTION_DAYS == 30


def test_openapi_exposes_platform_console_routes() -> None:
    client = TestClient(app)
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    for expected in (
        "/api/v1/platform/console/session",
        "/api/v1/platform/console/overview",
        "/api/v1/platform/console/workspaces",
        "/api/v1/platform/console/workspaces/{tenant_id}",
        "/api/v1/platform/console/activity",
        "/api/v1/platform/console/workspaces/{tenant_id}/disable",
        "/api/v1/platform/console/workspaces/{tenant_id}/enable",
        "/api/v1/platform/console/workspaces/{tenant_id}/owners/{membership_id}/disable",
        "/api/v1/platform/console/workspaces/{tenant_id}/employees/{employee_id}/disable",
        "/api/v1/platform/console/identities/{identity_id}/password-reset",
        "/api/v1/platform/console/workspaces/{tenant_id}/memberships/{membership_id}/roles",
        "/api/v1/platform/console/workspaces/{tenant_id}/export.zip",
        "/api/v1/platform/console/workspaces/{tenant_id}/delete",
    ):
        assert expected in paths


def test_console_rejects_missing_credentials() -> None:
    client = TestClient(app)
    res = client.get("/api/v1/platform/console/overview")
    assert res.status_code == 401


def test_public_signup_rejects_missing_platform_session() -> None:
    client = TestClient(app)
    res = client.post(
        "/api/v1/platform/signup",
        json={
            "company_name": "Public Signup Co",
            "company_slug": "public-signup-co",
            "owner_name": "Visitor Owner",
            "owner_email": "visitor@example.com",
            "password": "Enterprise@2026!",
            "plan_code": "growth",
        },
    )
    assert res.status_code == 401
    assert res.json()["code"] == "UNAUTHORIZED"


def _live_client() -> httpx.Client | None:
    client = httpx.Client(base_url=API_BASE, timeout=20.0)
    try:
        health = client.get("/health")
    except httpx.HTTPError:
        client.close()
        return None
    if health.status_code != 200:
        client.close()
        return None
    return client


def _workspace_login(client: httpx.Client, email: str) -> str:
    from tests.live_login import login_access_token

    return login_access_token(client, email)


def _platform_login(client: httpx.Client) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": PLATFORM_EMAIL, "password": PLATFORM_PASSWORD},
    )
    if response.status_code != 200:
        pytest.skip("Platform owner account is not seeded")
    body = response.json()
    assert body["status"] == "mfa_required", body
    assert body["is_platform_admin"] is True
    from tests.live_login import fresh_totp_code

    verify = client.post(
        "/api/v1/auth/mfa/verify",
        json={
            "mfa_challenge_token": body["mfa_challenge_token"],
            "code": fresh_totp_code(PLATFORM_MFA_SECRET),
        },
    )
    assert verify.status_code == 200, verify.text
    token_body = verify.json()
    assert token_body["status"] == "authenticated"
    assert token_body["session_scope"] == "platform"
    return str(token_body["access_token"])


def test_company_users_cannot_open_platform_console() -> None:
    client = _live_client()
    if client is None:
        pytest.skip("KaryaHR API is not reachable")
    try:
        for email in ("employee@acmeindia.in", "hr@acmeindia.in"):
            token = _workspace_login(client, email)
            res = client.get(
                "/api/v1/platform/console/overview",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code in {401, 403}, res.text
            me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 200, me.text
            assert me.json().get("is_platform_admin") is False
    finally:
        client.close()


def test_platform_owner_console_overview_and_independent_locks() -> None:
    client = _live_client()
    if client is None:
        pytest.skip("KaryaHR API is not reachable")
    try:
        token = _platform_login(client)
        headers = {"Authorization": f"Bearer {token}"}
        session = client.get("/api/v1/platform/console/session", headers=headers)
        assert session.status_code == 200, session.text
        session_body = session.json()
        assert session_body["email"]
        assert session_body["mfa_enabled"] is True

        overview = client.get("/api/v1/platform/console/overview", headers=headers)
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["workspaces_total"] >= 1
        workspace = next(ws for ws in body["workspaces"] if ws["slug"] == TENANT_SLUG)
        tenant_id = workspace["tenant_id"]
        assert workspace["owners"]
        assert "subscription_amount_inr" in workspace

        detail = client.get(f"/api/v1/platform/console/workspaces/{tenant_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        people = detail.json()["people"]
        employee = next(p for p in people if p["email"] == "employee@acmeindia.in")
        owner = next(p for p in people if p["is_owner"])
        assert employee["employee_id"]
        original_status = employee["employee_status"]

        disable_emp = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/employees/{employee['employee_id']}/disable",
            headers=headers,
            json={"reason": "Temporary employee lock"},
        )
        assert disable_emp.status_code == 200, disable_emp.text
        assert disable_emp.json()["access_locked"] is True
        assert disable_emp.json()["employee_status"] == original_status

        emp_login = client.post(
            "/api/v1/auth/login",
            json={
                "email": "employee@acmeindia.in",
                "password": DEMO_PASSWORD,
                "tenant_slug": TENANT_SLUG,
            },
        )
        assert emp_login.status_code == 403, emp_login.text
        assert emp_login.json()["message"] == "Access is temporarily disabled."

        disable_ws = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/disable",
            headers=headers,
            json={"reason": "Temporary workspace lock"},
        )
        assert disable_ws.status_code == 200, disable_ws.text

        enable_ws = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/enable",
            headers=headers,
        )
        assert enable_ws.status_code == 200, enable_ws.text

        still_locked = client.post(
            "/api/v1/auth/login",
            json={
                "email": "employee@acmeindia.in",
                "password": DEMO_PASSWORD,
                "tenant_slug": TENANT_SLUG,
            },
        )
        assert still_locked.status_code == 403, still_locked.text
        assert still_locked.json()["message"] == "Access is temporarily disabled."

        enable_emp = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/employees/{employee['employee_id']}/enable",
            headers=headers,
        )
        assert enable_emp.status_code == 200, enable_emp.text
        restored = client.post(
            "/api/v1/auth/login",
            json={
                "email": "employee@acmeindia.in",
                "password": DEMO_PASSWORD,
                "tenant_slug": TENANT_SLUG,
            },
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == "authenticated"

        disable_owner = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/owners/{owner['membership_id']}/disable",
            headers=headers,
            json={"reason": "Temporary owner lock"},
        )
        assert disable_owner.status_code == 200, disable_owner.text
        enable_owner = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/owners/{owner['membership_id']}/enable",
            headers=headers,
        )
        assert enable_owner.status_code == 200, enable_owner.text

        activity = client.get("/api/v1/platform/console/activity", headers=headers)
        assert activity.status_code == 200, activity.text
        assert isinstance(activity.json(), list)

        hr_token = _workspace_login(client, "hr@acmeindia.in")
        hr_session = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {hr_token}"},
        )
        assert hr_session.status_code == 200
        lock_again = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/disable",
            headers=headers,
            json={"reason": "Session revoke check"},
        )
        assert lock_again.status_code == 200, lock_again.text
        revoked = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {hr_token}"},
        )
        assert revoked.status_code in {401, 403}, revoked.text
        reopen = client.post(
            f"/api/v1/platform/console/workspaces/{tenant_id}/enable",
            headers=headers,
        )
        assert reopen.status_code == 200, reopen.text
    finally:
        client.close()
