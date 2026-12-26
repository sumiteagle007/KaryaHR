"""Reports, Role-Based Dashboards, RBAC-Scoped Global Search & CSV Exporter (ST-705)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.models import AttendanceDaily
from src.core.csv_safe import sanitize_csv_row
from src.core.database import TenantContext
from src.core.exceptions import ForbiddenError, NotFoundError
from src.employees.models import Employee, EmployeeDocument
from src.ess.models import Announcement, HrQuery, PolicyDocument
from src.exits.models import ExitRequest
from src.identity.dependencies import list_visible_employee_ids, load_actor_grants
from src.identity.models import AuditLog
from src.leave.ledger import compute_available_balance
from src.leave.models import LeaveBalance, LeaveRequest, LeaveType
from src.notifications.models import AsyncExportJob, Notification
from src.org.models import Branch, Department, Designation
from src.payroll.models import PayrollItem, PayrollItemLine, PayrollRun
from src.reports.schemas import (
    ActivityLogEntryResponse,
    DashboardSummaryResponse,
    GlobalSearchHit,
    GlobalSearchResponse,
    ReportCatalogItem,
    ReportDataResponse,
)
from src.workflows.models import ApprovalInstance

ZERO = Decimal("0.00")

REPORT_CATALOG: tuple[ReportCatalogItem, ...] = (
    ReportCatalogItem(
        code="headcount_workforce",
        name="Headcount & Department Workforce",
        category="workforce",
        description="Active, probation, and notice headcount mapped to Branch, Department & Designation.",
        requires_payroll_access=False,
    ),
    ReportCatalogItem(
        code="new_joiners",
        name="New Joiners Register",
        category="workforce",
        description="Employees joined within the selected date window with DOJ & probation dates.",
        requires_payroll_access=False,
    ),
    ReportCatalogItem(
        code="probation_doc_expiry",
        name="Probation & Document Expiry Alerts",
        category="workforce",
        description="Employees nearing probation confirmation or KYC/document expiration.",
        requires_payroll_access=False,
    ),
    ReportCatalogItem(
        code="attendance_register",
        name="Attendance, Late & Overtime Register",
        category="attendance",
        description="Daily attendance statuses, worked minutes, late minutes & overtime minutes.",
        requires_payroll_access=False,
    ),
    ReportCatalogItem(
        code="leave_utilization",
        name="Leave Balances & Utilization",
        category="leave",
        description="Employee leave opening, accrued, used, pending, and net available balances.",
        requires_payroll_access=False,
    ),
    ReportCatalogItem(
        code="payroll_cost_register",
        name="Monthly Payroll Cost & Net Register",
        category="payroll",
        description="Run-wise gross pay, employee deductions, employer statutory & net pay.",
        requires_payroll_access=True,
    ),
    ReportCatalogItem(
        code="statutory_summary",
        name="India Statutory Deductions Summary",
        category="payroll",
        description="Aggregated EPF, EPS, ESI, PT, LWF, and TDS component totals from payroll_item_lines.",
        requires_payroll_access=True,
    ),
    ReportCatalogItem(
        code="exit_attrition",
        name="Exit & Separation Register",
        category="exit",
        description="Employee separations by type, notice period, LWD & F&F settlement status.",
        requires_payroll_access=False,
    ),
)

_REPORT_PERMS: dict[str, tuple[str, str | None]] = {
    "headcount_workforce": ("reports.view", None),
    "new_joiners": ("reports.view", None),
    "probation_doc_expiry": ("emp.edit", None),
    "attendance_register": ("attendance.view", None),
    "leave_utilization": ("leave.view", None),
    "payroll_cost_register": ("payroll.run.view", "payroll.run.view"),
    "statutory_summary": ("payroll.run.view", "payroll.run.view"),
    "exit_attrition": ("exit.view", None),
}


def filter_catalog_for_actor(
    *, permissions: set[str], sensitive_flags: set[str]
) -> list[ReportCatalogItem]:
    """Filter standard report catalog strictly by actor's RBAC permissions & sensitive flags."""
    visible: list[ReportCatalogItem] = []
    for item in REPORT_CATALOG:
        req_perm, req_flag = _REPORT_PERMS[item.code]
        if req_perm not in permissions:
            continue
        if req_flag is not None and req_flag not in sensitive_flags:
            continue
        visible.append(item)
    return visible


def render_report_csv(report: ReportDataResponse) -> str:
    """Serialize any ReportDataResponse into clean RFC-4180 CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(sanitize_csv_row(list(report.columns)))
    for row in report.rows:
        writer.writerow(sanitize_csv_row([row.get(col, "") for col in report.columns]))
    return buf.getvalue()


async def get_dashboard_summary(
    session: AsyncSession, ctx: TenantContext
) -> DashboardSummaryResponse:
    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    can_view_payroll = ("payroll.run.view" in perms) and ("payroll.run.view" in flags)

    today = datetime.now(UTC).date()
    horizon = today + timedelta(days=30)

    visible_emp_ids = await list_visible_employee_ids(session, ctx, "emp.view")
    visible_att_ids = await list_visible_employee_ids(session, ctx, "attendance.view")
    visible_leave_ids = await list_visible_employee_ids(session, ctx, "leave.view")

    emps = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    emps = [e for e in emps if e.id in visible_emp_ids]
    active_emps = [e for e in emps if e.status in {"active", "probation", "notice"}]
    active_cnt = sum(1 for e in active_emps if e.status == "active")
    prob_cnt = sum(1 for e in active_emps if e.status == "probation")
    notice_cnt = sum(1 for e in active_emps if e.status == "notice")
    upcoming_prob = sum(
        1
        for e in active_emps
        if e.status == "probation" and e.probation_end_date and e.probation_end_date <= horizon
    )

    att_today = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.work_date == today,
                AttendanceDaily.employee_id.in_(visible_att_ids or {uuid.UUID(int=0)}),
            )
        )
    ).scalars().all()
    present_today = sum(1 for a in att_today if a.status in {"present", "half_day"})
    missing_today = sum(1 for a in att_today if a.status == "missing_punch")

    on_leave_today = len(
        (
            await session.execute(
                select(LeaveRequest.id).where(
                    LeaveRequest.tenant_id == ctx.tenant_id,
                    LeaveRequest.status == "approved",
                    LeaveRequest.start_date <= today,
                    LeaveRequest.end_date >= today,
                    LeaveRequest.employee_id.in_(visible_leave_ids or {uuid.UUID(int=0)}),
                )
            )
        ).scalars().all()
    )

    pending_inbox = len(
        (
            await session.execute(
                select(ApprovalInstance.id).where(
                    ApprovalInstance.tenant_id == ctx.tenant_id,
                    ApprovalInstance.assigned_approver_membership_id == ctx.membership_id,
                    ApprovalInstance.status == "pending",
                )
            )
        ).scalars().all()
    )

    unread_notifs = len(
        (
            await session.execute(
                select(Notification.id).where(
                    Notification.tenant_id == ctx.tenant_id,
                    Notification.recipient_membership_id == ctx.membership_id,
                    Notification.channel == "in_app",
                    Notification.read_at.is_(None),
                )
            )
        ).scalars().all()
    )

    expiring_docs = len(
        (
            await session.execute(
                select(EmployeeDocument.id).where(
                    EmployeeDocument.tenant_id == ctx.tenant_id,
                    EmployeeDocument.expiry_date.is_not(None),
                    EmployeeDocument.expiry_date <= horizon,
                    EmployeeDocument.deleted_at.is_(None),
                    EmployeeDocument.employee_id.in_(visible_emp_ids or {uuid.UUID(int=0)}),
                )
            )
        ).scalars().all()
    )

    open_queries = len(
        (
            await session.execute(
                select(HrQuery.id).where(
                    HrQuery.tenant_id == ctx.tenant_id,
                    HrQuery.status.in_(["open", "in_progress"]),
                    HrQuery.deleted_at.is_(None),
                    HrQuery.employee_id.in_(visible_emp_ids or {uuid.UUID(int=0)}),
                )
            )
        ).scalars().all()
    )

    latest_period: str | None = None
    latest_status: str | None = None
    latest_net: Decimal | None = None
    if can_view_payroll:
        latest_run = (
            await session.execute(
                select(PayrollRun)
                .where(
                    PayrollRun.tenant_id == ctx.tenant_id,
                    PayrollRun.is_dry_run.is_(False),
                    PayrollRun.deleted_at.is_(None),
                )
                .order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest_run is not None:
            latest_period = f"{latest_run.pay_year}-{latest_run.pay_month:02d}"
            latest_status = latest_run.status
            latest_net = latest_run.total_net

    return DashboardSummaryResponse(
        total_headcount=len(active_emps),
        active_count=active_cnt,
        probation_count=prob_cnt,
        notice_count=notice_cnt,
        present_today=present_today,
        on_leave_today=on_leave_today,
        missing_punches_today=missing_today,
        pending_inbox_count=pending_inbox,
        unread_notifications_count=unread_notifs,
        upcoming_probations_30d=upcoming_prob,
        expiring_docs_30d=expiring_docs,
        open_hr_queries=open_queries,
        latest_payroll_period=latest_period,
        latest_payroll_status=latest_status,
        latest_payroll_net=latest_net,
    )


async def global_search(
    session: AsyncSession, ctx: TenantContext, query: str
) -> GlobalSearchResponse:
    q = query.strip().lower()
    if len(q) < 2:
        return GlobalSearchResponse(query=query, hits=[])

    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    can_open_emp_profile = any("emp.edit" in g.permissions and g.data_scope.value != "SELF" for g in grants)

    hits: list[GlobalSearchHit] = []

    # 1. Privacy-safe Employee search
    visible_emp_ids = await list_visible_employee_ids(session, ctx, "emp.view")
    emps = (
        await session.execute(
            select(Employee)
            .where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.status.in_(["probation", "active", "notice"]),
                Employee.deleted_at.is_(None),
                Employee.id.in_(visible_emp_ids or {uuid.UUID(int=0)}),
            )
            .limit(100)
        )
    ).scalars().all()
    for emp in emps:
        full_name = f"{emp.first_name} {emp.last_name}".strip()
        if q in full_name.lower() or q in emp.emp_code.lower() or q in emp.work_email.lower():
            hits.append(
                GlobalSearchHit(
                    kind="employee",
                    id=str(emp.id),
                    title=f"{full_name} ({emp.emp_code})",
                    subtitle=f"{emp.work_email} • {emp.status}",
                    href=f"/employees/{emp.id}" if can_open_emp_profile else "/ess",
                )
            )
            if len(hits) >= 8:
                break

    # 2. Policies & Announcements
    policies = (
        await session.execute(
            select(PolicyDocument).where(
                PolicyDocument.tenant_id == ctx.tenant_id,
                PolicyDocument.is_active.is_(True),
                PolicyDocument.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for pol in policies:
        if q in pol.title.lower() or q in pol.category.lower():
            hits.append(
                GlobalSearchHit(
                    kind="policy",
                    id=str(pol.id),
                    title=pol.title,
                    subtitle=f"Policy {pol.version_label} • {pol.category}",
                    href="/ess",
                )
            )

    anns = (
        await session.execute(
            select(Announcement).where(
                Announcement.tenant_id == ctx.tenant_id,
                Announcement.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for ann in anns:
        if q in ann.title.lower():
            hits.append(
                GlobalSearchHit(
                    kind="announcement",
                    id=str(ann.id),
                    title=ann.title,
                    subtitle="Company Announcement",
                    href="/ess",
                )
            )

    # 3. Authorized Standard Reports
    for rep in filter_catalog_for_actor(permissions=perms, sensitive_flags=flags):
        if q in rep.name.lower() or q in rep.code.lower() or q in rep.category.lower():
            hits.append(
                GlobalSearchHit(
                    kind="report",
                    id=rep.code,
                    title=rep.name,
                    subtitle=f"Report • {rep.category}",
                    href=f"/reports?code={rep.code}",
                )
            )

    return GlobalSearchResponse(query=query, hits=hits[:20])


async def list_authorized_reports(
    session: AsyncSession, ctx: TenantContext
) -> list[ReportCatalogItem]:
    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    return filter_catalog_for_actor(permissions=perms, sensitive_flags=flags)


async def run_standard_report(
    session: AsyncSession,
    ctx: TenantContext,
    report_code: str,
    *,
    branch_id: uuid.UUID | None = None,
    dept_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> ReportDataResponse:
    item = next((r for r in REPORT_CATALOG if r.code == report_code), None)
    if item is None:
        raise NotFoundError(f"Unknown report code '{report_code}'.")

    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    req_perm, req_flag = _REPORT_PERMS[report_code]
    if req_perm not in perms or (req_flag is not None and req_flag not in flags):
        raise ForbiddenError(
            f"You are not authorized to access report '{report_code}'.",
            code="REPORT_ACCESS_DENIED",
        )

    now = datetime.now(UTC)
    scope_permission = {
        "headcount_workforce": "emp.view",
        "new_joiners": "emp.view",
        "probation_doc_expiry": "emp.view",
        "attendance_register": "attendance.view",
        "leave_utilization": "leave.view",
        "payroll_cost_register": "payroll.run.view",
        "statutory_summary": "payroll.run.view",
        "exit_attrition": "exit.view",
    }[report_code]
    visible_ids = await list_visible_employee_ids(session, ctx, scope_permission)
    if not visible_ids:
        return ReportDataResponse(
            code=item.code, name=item.name, columns=[], rows=[], total_rows=0, generated_at=now
        )

    if report_code in {"headcount_workforce", "new_joiners"}:
        stmt = (
            select(Employee, Branch.name, Department.name, Designation.name)
            .join(Branch, (Branch.id == Employee.branch_id) & (Branch.tenant_id == Employee.tenant_id))
            .join(Department, (Department.id == Employee.dept_id) & (Department.tenant_id == Employee.tenant_id))
            .join(
                Designation,
                (Designation.id == Employee.designation_id) & (Designation.tenant_id == Employee.tenant_id),
            )
            .where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
                Employee.id.in_(visible_ids),
            )
        )
        if branch_id:
            stmt = stmt.where(Employee.branch_id == branch_id)
        if dept_id:
            stmt = stmt.where(Employee.dept_id == dept_id)
        if date_from:
            stmt = stmt.where(Employee.doj >= date_from)
        if date_to:
            stmt = stmt.where(Employee.doj <= date_to)
        rows_raw = (await session.execute(stmt.order_by(Employee.emp_code.asc()))).all()
        cols = ["emp_code", "full_name", "branch", "department", "designation", "status", "doj"]
        rows = [
            {
                "emp_code": e.emp_code,
                "full_name": f"{e.first_name} {e.last_name}".strip(),
                "branch": b_name,
                "department": d_name,
                "designation": ds_name,
                "status": e.status,
                "doj": e.doj.isoformat(),
            }
            for e, b_name, d_name, ds_name in rows_raw
        ]
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    if report_code == "probation_doc_expiry":
        horizon = date_to or (now.date() + timedelta(days=45))
        emps = (
            await session.execute(
                select(Employee).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.status == "probation",
                    Employee.probation_end_date.is_not(None),
                    Employee.probation_end_date <= horizon,
                    Employee.deleted_at.is_(None),
                    Employee.id.in_(visible_ids),
                )
            )
        ).scalars().all()
        cols = ["alert_type", "emp_code", "full_name", "due_date", "detail"]
        rows = [
            {
                "alert_type": "PROBATION_END",
                "emp_code": e.emp_code,
                "full_name": f"{e.first_name} {e.last_name}".strip(),
                "due_date": e.probation_end_date.isoformat() if e.probation_end_date else "",
                "detail": "Confirm or extend probation",
            }
            for e in emps
        ]
        docs = (
            await session.execute(
                select(EmployeeDocument, Employee)
                .join(
                    Employee,
                    (Employee.id == EmployeeDocument.employee_id)
                    & (Employee.tenant_id == EmployeeDocument.tenant_id),
                )
                .where(
                    EmployeeDocument.tenant_id == ctx.tenant_id,
                    EmployeeDocument.expiry_date.is_not(None),
                    EmployeeDocument.expiry_date <= horizon,
                    EmployeeDocument.deleted_at.is_(None),
                    Employee.id.in_(visible_ids),
                )
            )
        ).all()
        for doc, emp in docs:
            rows.append(
                {
                    "alert_type": "DOCUMENT_EXPIRY",
                    "emp_code": emp.emp_code,
                    "full_name": f"{emp.first_name} {emp.last_name}".strip(),
                    "due_date": doc.expiry_date.isoformat() if doc.expiry_date else "",
                    "detail": f"{doc.doc_type} ({doc.file_name})",
                }
            )
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    if report_code == "attendance_register":
        att_stmt = (
            select(AttendanceDaily, Employee)
            .join(
                Employee,
                (Employee.id == AttendanceDaily.employee_id)
                & (Employee.tenant_id == AttendanceDaily.tenant_id),
            )
            .where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.employee_id.in_(visible_ids),
            )
        )
        if branch_id:
            att_stmt = att_stmt.where(Employee.branch_id == branch_id)
        if dept_id:
            att_stmt = att_stmt.where(Employee.dept_id == dept_id)
        if date_from:
            att_stmt = att_stmt.where(AttendanceDaily.work_date >= date_from)
        if date_to:
            att_stmt = att_stmt.where(AttendanceDaily.work_date <= date_to)
        att_rows = (
            await session.execute(att_stmt.order_by(AttendanceDaily.work_date.desc()).limit(500))
        ).all()
        cols = ["work_date", "emp_code", "full_name", "status", "worked_mins", "late_mins", "ot_mins"]
        rows = [
            {
                "work_date": a.work_date.isoformat(),
                "emp_code": e.emp_code,
                "full_name": f"{e.first_name} {e.last_name}".strip(),
                "status": a.status,
                "worked_mins": a.worked_mins,
                "late_mins": a.late_mins,
                "ot_mins": a.ot_mins,
            }
            for a, e in att_rows
        ]
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    if report_code == "leave_utilization":
        lb_stmt = (
            select(LeaveBalance, LeaveType, Employee)
            .join(
                LeaveType,
                (LeaveType.id == LeaveBalance.leave_type_id)
                & (LeaveType.tenant_id == LeaveBalance.tenant_id),
            )
            .join(
                Employee,
                (Employee.id == LeaveBalance.employee_id)
                & (Employee.tenant_id == LeaveBalance.tenant_id),
            )
            .where(
                LeaveBalance.tenant_id == ctx.tenant_id,
                LeaveBalance.employee_id.in_(visible_ids),
            )
        )
        if branch_id:
            lb_stmt = lb_stmt.where(Employee.branch_id == branch_id)
        if dept_id:
            lb_stmt = lb_stmt.where(Employee.dept_id == dept_id)
        lb_rows = (await session.execute(lb_stmt.limit(500))).all()
        cols = [
            "emp_code",
            "full_name",
            "leave_code",
            "year",
            "opening",
            "accrued",
            "used",
            "pending",
            "available",
        ]
        rows = [
            {
                "emp_code": e.emp_code,
                "full_name": f"{e.first_name} {e.last_name}".strip(),
                "leave_code": lt.code,
                "year": lb.leave_year,
                "opening": str(lb.opening),
                "accrued": str(lb.accrued),
                "used": str(lb.used),
                "pending": str(lb.pending),
                "available": str(compute_available_balance(lb)),
            }
            for lb, lt, e in lb_rows
        ]
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    if report_code == "payroll_cost_register":
        pr_stmt = (
            select(PayrollItem, PayrollRun, Employee)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollRun.is_dry_run.is_(False),
                PayrollItem.employee_id.in_(visible_ids),
            )
        )
        if branch_id:
            pr_stmt = pr_stmt.where(Employee.branch_id == branch_id)
        if dept_id:
            pr_stmt = pr_stmt.where(Employee.dept_id == dept_id)
        ordered_stmt = pr_stmt.order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc()).limit(500)
        pr_rows = (await session.execute(ordered_stmt)).all()
        cols = [
            "period",
            "emp_code",
            "full_name",
            "paid_days",
            "gross_pay",
            "total_deductions",
            "employer_statutory",
            "net_pay",
            "payout_status",
        ]
        rows = [
            {
                "period": f"{r.pay_year}-{r.pay_month:02d}",
                "emp_code": e.emp_code,
                "full_name": f"{e.first_name} {e.last_name}".strip(),
                "paid_days": str(pi.paid_days),
                "gross_pay": str(pi.gross_pay),
                "total_deductions": str(pi.total_deductions),
                "employer_statutory": str(pi.employer_statutory),
                "net_pay": str(pi.net_pay),
                "payout_status": pi.payout_status,
            }
            for pi, r, e in pr_rows
        ]
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    if report_code == "statutory_summary":
        lns = (
            await session.execute(
                select(PayrollItemLine)
                .join(
                    PayrollItem,
                    (PayrollItem.id == PayrollItemLine.payroll_item_id)
                    & (PayrollItem.tenant_id == PayrollItemLine.tenant_id),
                )
                .where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.category.in_(["statutory_ee", "statutory_er"]),
                    PayrollItem.employee_id.in_(visible_ids),
                )
            )
        ).scalars().all()
        agg: dict[tuple[int, int, str, str], Decimal] = {}
        for ln in lns:
            key = (ln.pay_year, ln.pay_month, ln.component_code, ln.category)
            agg[key] = agg.get(key, ZERO) + ln.amount
        cols = ["period", "component_code", "category", "total_amount"]
        rows = [
            {
                "period": f"{yr}-{mo:02d}",
                "component_code": code,
                "category": cat,
                "total_amount": str(amt),
            }
            for (yr, mo, code, cat), amt in sorted(agg.items(), reverse=True)
        ]
        return ReportDataResponse(
            code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
        )

    # exit_attrition
    ex_rows = (
        await session.execute(
            select(ExitRequest, Employee)
            .join(
                Employee,
                (Employee.id == ExitRequest.employee_id)
                & (Employee.tenant_id == ExitRequest.tenant_id),
            )
            .where(
                ExitRequest.tenant_id == ctx.tenant_id,
                ExitRequest.deleted_at.is_(None),
                ExitRequest.employee_id.in_(visible_ids),
            )
            .order_by(ExitRequest.resignation_date.desc())
        )
    ).all()
    cols = [
        "emp_code",
        "full_name",
        "separation_type",
        "resignation_date",
        "approved_lwd",
        "status",
        "net_settlement",
    ]
    rows = [
        {
            "emp_code": e.emp_code,
            "full_name": f"{e.first_name} {e.last_name}".strip(),
            "separation_type": ex.separation_type,
            "resignation_date": ex.resignation_date.isoformat(),
            "approved_lwd": (ex.approved_lwd or ex.calculated_lwd).isoformat(),
            "status": ex.status,
            "net_settlement": str((ex.fnf_summary_jsonb or {}).get("net_settlement", "0.00")),
        }
        for ex, e in ex_rows
    ]
    return ReportDataResponse(
        code=item.code, name=item.name, columns=cols, rows=rows, total_rows=len(rows), generated_at=now
    )


async def export_standard_report_csv(
    session: AsyncSession,
    ctx: TenantContext,
    report_code: str,
    *,
    branch_id: uuid.UUID | None = None,
    dept_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> str:
    rep = await run_standard_report(
        session,
        ctx,
        report_code,
        branch_id=branch_id,
        dept_id=dept_id,
        date_from=date_from,
        date_to=date_to,
    )
    session.add(
        AsyncExportJob(
            tenant_id=ctx.tenant_id,
            requested_by_membership_id=ctx.membership_id,
            job_type=f"report_csv:{report_code}",
            filters_jsonb={
                "branch_id": str(branch_id) if branch_id else None,
                "dept_id": str(dept_id) if dept_id else None,
            },
            status="completed",
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )
    await session.flush()
    return render_report_csv(rep)


async def list_activity_logs(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    entity_type: str | None = None,
    limit: int = 50,
) -> list[ActivityLogEntryResponse]:
    stmt = (
        select(AuditLog)
        .where(AuditLog.tenant_id == ctx.tenant_id)
        .order_by(AuditLog.created_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        ActivityLogEntryResponse(
            id=r.id,
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            actor_identity_id=r.actor_identity_id,
            after_jsonb=dict(r.after_jsonb) if r.after_jsonb else None,
            created_at=r.created_at,
        )
        for r in rows
    ]
