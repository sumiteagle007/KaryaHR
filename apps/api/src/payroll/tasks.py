"""Chunked Celery worker utilities for Payroll execution & 25-employee PDF rendering (ST-606)."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select

from src.core.celery_app import celery_app
from src.core.database import activate_tenant_rls, get_session_factory
from src.core.security import decrypt_secret
from src.employees.models import Employee, EmployeeSensitiveData
from src.org.models import LegalEntity
from src.payroll.exports import (
    build_payslip_pdf_bytes,
    derive_payslip_password,
    encrypt_payslip_pdf,
)
from src.payroll.models import PayrollItem, PayrollRun

PAYSLIP_CHUNK_SIZE = 25


def chunk_items[T](items: list[T], *, chunk_size: int = PAYSLIP_CHUNK_SIZE) -> list[list[T]]:
    """Split items into deterministic fixed-size chunks (default 25 employees per PDF worker)."""
    size = max(1, chunk_size)
    return [items[idx : idx + size] for idx in range(0, len(items), size)]


@celery_app.task(name="src.payroll.tasks.execute_payroll_run_task", queue="critical_payroll")
def execute_payroll_run_task(tenant_id: str, payroll_run_id: str) -> dict[str, str]:
    """Payroll calculation runs in the API transaction; this task only validates identifiers."""
    uuid.UUID(tenant_id)
    uuid.UUID(payroll_run_id)
    return {"tenant_id": tenant_id, "payroll_run_id": payroll_run_id, "queue": "critical_payroll"}


async def render_payslip_chunk(
    tenant_id: uuid.UUID,
    payroll_run_id: uuid.UUID,
    payroll_item_ids: list[uuid.UUID],
) -> int:
    factory = get_session_factory()
    rendered = 0
    async with factory() as session:
        async with session.begin():
            await activate_tenant_rls(session, tenant_id=tenant_id)
            run = (
                await session.execute(
                    select(PayrollRun).where(
                        PayrollRun.tenant_id == tenant_id,
                        PayrollRun.id == payroll_run_id,
                        PayrollRun.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if run is None:
                return 0
            entity = (
                await session.execute(
                    select(LegalEntity).where(
                        LegalEntity.tenant_id == tenant_id,
                        LegalEntity.id == run.legal_entity_id,
                    )
                )
            ).scalar_one_or_none()
            company_name = entity.name if entity else "Organization"
            rows = (
                await session.execute(
                    select(PayrollItem, Employee)
                    .join(
                        Employee,
                        (Employee.id == PayrollItem.employee_id)
                        & (Employee.tenant_id == PayrollItem.tenant_id),
                    )
                    .where(
                        PayrollItem.tenant_id == tenant_id,
                        PayrollItem.payroll_run_id == payroll_run_id,
                        PayrollItem.id.in_(payroll_item_ids),
                    )
                )
            ).all()
            emp_ids = [emp.id for _item, emp in rows]
            sens_by_emp = {
                sens.employee_id: sens
                for sens in (
                    await session.execute(
                        select(EmployeeSensitiveData).where(
                            EmployeeSensitiveData.tenant_id == tenant_id,
                            EmployeeSensitiveData.employee_id.in_(emp_ids),
                        )
                    )
                ).scalars().all()
            } if emp_ids else {}
            for item, emp in rows:
                sens = sens_by_emp.get(emp.id)
                pan_plain = decrypt_secret(sens.pan_enc) if (sens and sens.pan_enc) else None
                password, hint = derive_payslip_password(
                    pan_plain=pan_plain,
                    first_name=emp.first_name,
                    dob=emp.dob,
                )
                protect = bool(item.payslip_password_hint)
                pdf_bytes = build_payslip_pdf_bytes(
                    dict(item.payslip_snapshot_jsonb or {}),
                    company_name=company_name,
                )
                item.payslip_pdf_enc = encrypt_payslip_pdf(
                    pdf_bytes,
                    user_password=password if protect else None,
                )
                if protect and not item.payslip_password_hint:
                    item.payslip_password_hint = hint
                rendered += 1
    return rendered


@celery_app.task(name="src.payroll.tasks.generate_payslip_chunk_task", queue="pdf_exports")
def generate_payslip_chunk_task(
    tenant_id: str,
    payroll_run_id: str,
    payroll_item_ids: list[str],
) -> dict[str, object]:
    """Render up to 25 password-protected payslips and persist the encrypted PDFs."""
    rendered = asyncio.run(
        render_payslip_chunk(
            uuid.UUID(tenant_id),
            uuid.UUID(payroll_run_id),
            [uuid.UUID(item_id) for item_id in payroll_item_ids],
        )
    )
    return {
        "tenant_id": tenant_id,
        "payroll_run_id": payroll_run_id,
        "chunk_count": len(payroll_item_ids),
        "rendered": rendered,
        "queue": "pdf_exports",
    }
