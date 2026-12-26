"""Live checks that onboarding tasks and assets stay inside the caller's employee scope."""

from __future__ import annotations

import asyncio
import os
import uuid

import asyncpg
import httpx
import pytest

API_BASE = os.environ.get("KARYAHR_API_BASE", "http://127.0.0.1:18765")
REQUIRE_LIVE = os.environ.get("KARYAHR_REQUIRE_LIVE", "").strip().lower() in {"1", "true", "yes"}
DEMO_PASSWORD = os.environ.get("UAT_DEMO_CREDENTIAL", "")
TENANT_SLUG = "acme-india"
TASK_PREFIX = "ScopeCheck"


def _migration_dsn() -> str:
    raw = os.environ.get(
        "MIGRATION_DATABASE_URL",
        "postgresql+asyncpg://karyahr_migrator:karyahr_migrator_dev_secret@127.0.0.1:5432/karyahr",
    )
    return raw.replace("postgresql+asyncpg://", "postgresql://", 1)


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


async def _seed_tasks() -> dict[str, str]:
    conn = await asyncpg.connect(_migration_dsn())
    try:
        tenant_id = await conn.fetchval("SELECT id FROM tenants WHERE slug = $1", TENANT_SLUG)
        assert tenant_id is not None
        employee = await conn.fetchrow(
            """
            SELECT e.id, e.manager_id, e.tenant_id
            FROM employees e
            JOIN identities i ON i.id = (
                SELECT identity_id FROM tenant_memberships WHERE id = e.membership_id
            )
            WHERE e.tenant_id = $1 AND lower(i.email) = 'employee@acmeindia.in'
            """,
            tenant_id,
        )
        manager = await conn.fetchrow(
            """
            SELECT e.id
            FROM employees e
            JOIN tenant_memberships m ON m.id = e.membership_id
            JOIN identities i ON i.id = m.identity_id
            WHERE e.tenant_id = $1 AND lower(i.email) = 'manager@acmeindia.in'
            """,
            tenant_id,
        )
        assert employee is not None and manager is not None
        outsider = await conn.fetchrow(
            """
            SELECT id FROM employees
            WHERE tenant_id = $1
              AND deleted_at IS NULL
              AND id <> $2
              AND (manager_id IS NULL OR manager_id <> $3)
            ORDER BY emp_code
            LIMIT 1
            """,
            tenant_id,
            employee["id"],
            manager["id"],
        )
        assert outsider is not None
        await conn.execute(
            "DELETE FROM onboarding_tasks WHERE tenant_id = $1 AND title LIKE $2",
            tenant_id,
            f"{TASK_PREFIX}%",
        )
        ids = {
            "employee_self": str(uuid.uuid4()),
            "employee_it": str(uuid.uuid4()),
            "report_manager": str(uuid.uuid4()),
            "outsider_hr": str(uuid.uuid4()),
        }
        rows = [
            (ids["employee_self"], employee["id"], "Employee", f"{TASK_PREFIX} employee handbook"),
            (ids["employee_it"], employee["id"], "IT", f"{TASK_PREFIX} employee laptop"),
            (ids["report_manager"], employee["id"], "Manager", f"{TASK_PREFIX} report induction"),
            (ids["outsider_hr"], outsider["id"], "HR", f"{TASK_PREFIX} outsider kyc"),
        ]
        for task_id, emp_id, category, title in rows:
            await conn.execute(
                """
                INSERT INTO onboarding_tasks (
                    id, tenant_id, employee_id, title, category, due_date, version
                ) VALUES ($1, $2, $3, $4, $5, CURRENT_DATE, 1)
                """,
                uuid.UUID(task_id),
                tenant_id,
                emp_id,
                title,
                category,
            )
        return {
            **ids,
            "employee_id": str(employee["id"]),
            "manager_id": str(manager["id"]),
            "outsider_id": str(outsider["id"]),
            "employee_manager_id": str(employee["manager_id"]) if employee["manager_id"] else "",
        }
    finally:
        await conn.close()


async def _cleanup_tasks() -> None:
    conn = await asyncpg.connect(_migration_dsn())
    try:
        await conn.execute(
            "DELETE FROM onboarding_tasks WHERE title LIKE $1",
            f"{TASK_PREFIX}%",
        )
    finally:
        await conn.close()


def test_onboarding_tasks_are_scoped_to_visible_employees(client: httpx.Client) -> None:
    seeded = asyncio.run(_seed_tasks())
    try:
        assert seeded["employee_manager_id"] == seeded["manager_id"]

        employee_token = _login(client, "employee@acmeindia.in")
        manager_token = _login(client, "manager@acmeindia.in")
        hr_token = _login(client, "hr@acmeindia.in")

        employee_tasks = client.get("/api/v1/onboarding/tasks", headers=_auth(employee_token))
        assert employee_tasks.status_code == 200, employee_tasks.text
        employee_ids = {row["id"] for row in employee_tasks.json()}
        assert seeded["employee_self"] in employee_ids
        assert seeded["employee_it"] in employee_ids
        assert seeded["outsider_hr"] not in employee_ids

        hidden = client.get(
            f"/api/v1/onboarding/tasks?employee_id={seeded['outsider_id']}",
            headers=_auth(employee_token),
        )
        assert hidden.status_code == 403, hidden.text

        own_it = client.post(
            f"/api/v1/onboarding/tasks/{seeded['employee_it']}/complete",
            headers=_auth(employee_token),
        )
        assert own_it.status_code == 403, own_it.text

        other = client.post(
            f"/api/v1/onboarding/tasks/{seeded['outsider_hr']}/complete",
            headers=_auth(employee_token),
        )
        assert other.status_code == 403, other.text

        own_handbook = client.post(
            f"/api/v1/onboarding/tasks/{seeded['employee_self']}/complete",
            headers=_auth(employee_token),
        )
        assert own_handbook.status_code == 200, own_handbook.text
        assert own_handbook.json()["completed_at"]

        manager_tasks = client.get("/api/v1/onboarding/tasks", headers=_auth(manager_token))
        assert manager_tasks.status_code == 200, manager_tasks.text
        manager_rows = {row["id"]: row for row in manager_tasks.json()}
        assert seeded["report_manager"] in manager_rows
        assert manager_rows[seeded["report_manager"]]["can_complete"] is True
        assert seeded["outsider_hr"] not in manager_rows

        outsider_complete = client.post(
            f"/api/v1/onboarding/tasks/{seeded['outsider_hr']}/complete",
            headers=_auth(manager_token),
        )
        assert outsider_complete.status_code == 403, outsider_complete.text

        report_complete = client.post(
            f"/api/v1/onboarding/tasks/{seeded['report_manager']}/complete",
            headers=_auth(manager_token),
        )
        assert report_complete.status_code == 200, report_complete.text

        hr_tasks = client.get("/api/v1/onboarding/tasks", headers=_auth(hr_token))
        assert hr_tasks.status_code == 200, hr_tasks.text
        hr_ids = {row["id"] for row in hr_tasks.json()}
        assert seeded["outsider_hr"] in hr_ids
        hr_complete = client.post(
            f"/api/v1/onboarding/tasks/{seeded['outsider_hr']}/complete",
            headers=_auth(hr_token),
        )
        assert hr_complete.status_code == 200, hr_complete.text

        employee_assets = client.get("/api/v1/onboarding/assets", headers=_auth(employee_token))
        hr_assets = client.get("/api/v1/onboarding/assets", headers=_auth(hr_token))
        assert employee_assets.status_code == 200, employee_assets.text
        assert hr_assets.status_code == 200, hr_assets.text
        employee_asset_emps = {row["employee_id"] for row in employee_assets.json()}
        assert employee_asset_emps <= {seeded["employee_id"]}
        assert len(hr_assets.json()) >= len(employee_assets.json())
        issue = client.post(
            "/api/v1/onboarding/assets",
            headers=_auth(employee_token),
            json={
                "employee_id": seeded["employee_id"],
                "asset_type": "ScopeCheck Laptop",
                "serial_no": "SCOPE-CHECK-1",
                "issued_date": "2026-12-23",
            },
        )
        assert issue.status_code == 403, issue.text
    finally:
        asyncio.run(_cleanup_tasks())
