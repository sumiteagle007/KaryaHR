"""1-Click Tenant Data Takeout ZIP Exporter with SHA-256 Manifest (ST-105 / DPDP Portability).

Runs strictly inside the tenant's FORCE RLS transaction, restricted to Company Owner,
and strips internal ciphertexts/hashes while preserving full business & accounting records.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.models import AttendanceDaily
from src.core.database import TenantContext
from src.core.exceptions import ForbiddenError, ValidationError
from src.employees.models import Employee, EmployeeSensitiveData
from src.exits.models import ExitRequest
from src.expenses.models import ExpenseClaim
from src.identity.dependencies import load_actor_grants
from src.identity.models import AuditLog
from src.identity.service import write_audit_log
from src.leave.models import LeaveLedger
from src.notifications.models import AsyncExportJob
from src.org.models import Branch, Department, Designation, LegalEntity
from src.payroll.models import PayrollItemLine, PayrollRun
from src.platform.models import Tenant


def _rows_to_csv_bytes(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    from src.core.csv_safe import sanitize_csv_row

    writer.writerow(sanitize_csv_row(list(columns)))
    for r in rows:
        writer.writerow(sanitize_csv_row([r.get(c, "") if r.get(c) is not None else "" for c in columns]))
    return buf.getvalue().encode("utf-8")


def assemble_takeout_zip_archive(
    files_by_name: dict[str, bytes],
    *,
    tenant_slug: str,
    exported_at_iso: str,
) -> bytes:
    """Assemble an audited ZIP archive containing SHA-256 manifest.json and tenant tables."""
    manifest_files: list[dict[str, Any]] = []
    out_buf = io.BytesIO()

    with zipfile.ZipFile(out_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename, content in sorted(files_by_name.items()):
            if "/" in filename or "\\" in filename or ".." in filename or filename == "manifest.json":
                raise ValidationError(f"Unsafe takeout archive entry name '{filename}'.")
            digest = hashlib.sha256(content).hexdigest()
            manifest_files.append(
                {
                    "filename": filename,
                    "size_bytes": len(content),
                    "sha256": digest,
                }
            )
            zf.writestr(filename, content)

        manifest = {
            "product": "KaryaHR",
            "schema_version": "1.0",
            "tenant_slug": tenant_slug,
            "exported_at_utc": exported_at_iso,
            "file_count": len(manifest_files),
            "files": manifest_files,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))

    return out_buf.getvalue()


async def export_tenant_data_takeout_zip(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    skip_owner_check: bool = False,
    record_export_job: bool = True,
) -> tuple[bytes, str]:
    """Export complete tenant workspace takeout ZIP (Company Owner only, FORCE RLS isolated)."""
    if not skip_owner_check:
        grants = await load_actor_grants(session, ctx)
        if not any(g.role_code == "company_owner" for g in grants):
            raise ForbiddenError(
                "Only a Company Owner may generate a full Tenant Data Takeout ZIP export.",
                code="OWNER_REQUIRED_FOR_TAKEOUT",
            )

    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == ctx.tenant_id))
    ).scalar_one_or_none()
    tenant_slug = tenant.slug if tenant else str(ctx.tenant_id)
    now = datetime.now(UTC)

    entities = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id, LegalEntity.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    branches = (
        await session.execute(
            select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None))
        )
    ).scalars().all()
    depts = (
        await session.execute(
            select(Department).where(
                Department.tenant_id == ctx.tenant_id, Department.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    desigs = (
        await session.execute(
            select(Designation).where(
                Designation.tenant_id == ctx.tenant_id, Designation.deleted_at.is_(None)
            )
        )
    ).scalars().all()

    org_payload = {
        "legal_entities": [
            {"id": str(e.id), "name": e.name, "pan": e.pan, "tan": e.tan} for e in entities
        ],
        "branches": [
            {"id": str(b.id), "name": b.name, "state_code": b.state_code, "timezone": b.timezone}
            for b in branches
        ],
        "departments": [{"id": str(d.id), "code": d.code, "name": d.name} for d in depts],
        "designations": [{"id": str(ds.id), "code": ds.code, "name": ds.name} for ds in desigs],
    }

    emps = (
        await session.execute(select(Employee).where(Employee.tenant_id == ctx.tenant_id))
    ).scalars().all()
    sens_map = {
        s.employee_id: s
        for s in (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id
                )
            )
        ).scalars().all()
    }
    emp_rows = []
    for emp in emps:
        sn = sens_map.get(emp.id)
        emp_rows.append(
            {
                "id": str(emp.id),
                "emp_code": emp.emp_code,
                "first_name": emp.first_name,
                "last_name": emp.last_name,
                "work_email": emp.work_email,
                "status": emp.status,
                "doj": emp.doj.isoformat(),
                "aadhaar_masked": f"XXXX-XXXX-{sn.aadhaar_last4}" if (sn and sn.aadhaar_last4) else "",
                "uan": sn.uan if sn and sn.uan else "",
                "esic_no": sn.esic_no if sn and sn.esic_no else "",
                "bank_ifsc": sn.bank_ifsc if sn and sn.bank_ifsc else "",
            }
        )

    att_rows = [
        {
            "employee_id": str(a.employee_id),
            "work_date": a.work_date.isoformat(),
            "status": a.status,
            "worked_mins": a.worked_mins,
            "late_mins": a.late_mins,
            "ot_mins": a.ot_mins,
        }
        for a in (
            await session.execute(
                select(AttendanceDaily).where(AttendanceDaily.tenant_id == ctx.tenant_id)
            )
        ).scalars().all()
    ]

    ledger_rows = [
        {
            "id": str(lg.id),
            "employee_id": str(lg.employee_id),
            "leave_type_id": str(lg.leave_type_id),
            "entry_type": lg.entry_type,
            "delta_days": str(lg.delta_days),
            "reason": lg.reason,
            "created_at": lg.created_at.isoformat(),
        }
        for lg in (
            await session.execute(
                select(LeaveLedger).where(LeaveLedger.tenant_id == ctx.tenant_id)
            )
        ).scalars().all()
    ]

    run_rows = [
        {
            "id": str(pr.id),
            "pay_year": pr.pay_year,
            "pay_month": pr.pay_month,
            "status": pr.status,
            "total_employees": pr.total_employees,
            "total_gross": str(pr.total_gross),
            "total_net": str(pr.total_net),
        }
        for pr in (
            await session.execute(
                select(PayrollRun).where(
                    PayrollRun.tenant_id == ctx.tenant_id,
                    PayrollRun.is_dry_run.is_(False),
                )
            )
        ).scalars().all()
    ]

    line_rows = [
        {
            "payroll_item_id": str(pl.payroll_item_id),
            "pay_year": pl.pay_year,
            "pay_month": pl.pay_month,
            "component_code": pl.component_code,
            "category": pl.category,
            "amount": str(pl.amount),
            "taxable_amount": str(pl.taxable_amount),
        }
        for pl in (
            await session.execute(
                select(PayrollItemLine).where(PayrollItemLine.tenant_id == ctx.tenant_id)
            )
        ).scalars().all()
    ]

    exp_rows = [
        {
            "claim_number": ec.claim_number,
            "employee_id": str(ec.employee_id),
            "total_amount": str(ec.total_amount),
            "approved_amount": str(ec.approved_amount),
            "status": ec.status,
            "payout_mode": ec.payout_mode,
        }
        for ec in (
            await session.execute(
                select(ExpenseClaim).where(ExpenseClaim.tenant_id == ctx.tenant_id)
            )
        ).scalars().all()
    ]

    exit_rows = [
        {
            "employee_id": str(ex.employee_id),
            "separation_type": ex.separation_type,
            "resignation_date": ex.resignation_date.isoformat(),
            "approved_lwd": (ex.approved_lwd or ex.calculated_lwd).isoformat(),
            "status": ex.status,
        }
        for ex in (
            await session.execute(
                select(ExitRequest).where(ExitRequest.tenant_id == ctx.tenant_id)
            )
        ).scalars().all()
    ]

    audits = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.tenant_id == ctx.tenant_id)
            .order_by(AuditLog.created_at.asc())
        )
    ).scalars().all()
    audit_jsonl = "\n".join(
        json.dumps(
            {
                "id": str(al.id),
                "action": al.action,
                "entity_type": al.entity_type,
                "entity_id": str(al.entity_id) if al.entity_id else None,
                "created_at": al.created_at.isoformat(),
            },
            sort_keys=True,
        )
        for al in audits
    ).encode("utf-8")

    files_map: dict[str, bytes] = {
        "organization.json": json.dumps(org_payload, indent=2, sort_keys=True).encode("utf-8"),
        "employees.csv": _rows_to_csv_bytes(
            [
                "id",
                "emp_code",
                "first_name",
                "last_name",
                "work_email",
                "status",
                "doj",
                "aadhaar_masked",
                "uan",
                "esic_no",
                "bank_ifsc",
            ],
            emp_rows,
        ),
        "attendance_daily.csv": _rows_to_csv_bytes(
            ["employee_id", "work_date", "status", "worked_mins", "late_mins", "ot_mins"],
            att_rows,
        ),
        "leave_ledger.csv": _rows_to_csv_bytes(
            ["id", "employee_id", "leave_type_id", "entry_type", "delta_days", "reason", "created_at"],
            ledger_rows,
        ),
        "payroll_runs.csv": _rows_to_csv_bytes(
            ["id", "pay_year", "pay_month", "status", "total_employees", "total_gross", "total_net"],
            run_rows,
        ),
        "payroll_item_lines.csv": _rows_to_csv_bytes(
            ["payroll_item_id", "pay_year", "pay_month", "component_code", "category", "amount", "taxable_amount"],
            line_rows,
        ),
        "expense_claims.csv": _rows_to_csv_bytes(
            ["claim_number", "employee_id", "total_amount", "approved_amount", "status", "payout_mode"],
            exp_rows,
        ),
        "exit_requests.csv": _rows_to_csv_bytes(
            ["employee_id", "separation_type", "resignation_date", "approved_lwd", "status"],
            exit_rows,
        ),
        "audit_logs.jsonl": audit_jsonl,
    }

    zip_bytes = assemble_takeout_zip_archive(
        files_map,
        tenant_slug=tenant_slug,
        exported_at_iso=now.isoformat(),
    )

    filename = f"karyahr_takeout_{tenant_slug}_{now.strftime('%Y%m%d')}.zip"
    if record_export_job:
        session.add(
            AsyncExportJob(
                tenant_id=ctx.tenant_id,
                requested_by_membership_id=ctx.membership_id,
                job_type="tenant_data_takeout_zip",
                filters_jsonb={"file_count": len(files_map) + 1, "bytes": len(zip_bytes)},
                status="completed",
                s3_key=f"tenants/{ctx.tenant_id}/exports/{filename}",
                expires_at=now + timedelta(hours=24),
            )
        )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="platform.tenant_takeout.exported",
        entity_type="tenant",
        entity_id=ctx.tenant_id,
        after_jsonb={"size_bytes": len(zip_bytes)},
    )
    await session.flush()
    return zip_bytes, filename
