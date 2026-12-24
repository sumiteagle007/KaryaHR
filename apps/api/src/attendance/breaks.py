"""Employee break start/end, daily summary, history, and scoped reports."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.duty import duty_window
from src.attendance.models import EmployeeBreak
from src.attendance.schemas import (
    BreakHistoryResponse,
    BreakReportRow,
    BreakSessionResponse,
    BreakTodaySummary,
)
from src.attendance.service import TEAM_ATTENDANCE_ROLES, _get_actor_employee, resolve_active_duty
from src.attendance.shift_resolve import resolve_shift_for_date
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.employees.models import Employee
from src.identity.dependencies import load_actor_grants, load_actor_reporting_sets
from src.identity.service import write_audit_log
from src.org.models import Branch

ORG_WIDE_BREAK_ROLES = frozenset(
    {"company_owner", "company_admin", "dept_head", "hr_head", "hr_executive"}
)


def _duration_seconds(started_at: datetime, ended_at: datetime) -> int:
    return max(0, int((ended_at - started_at).total_seconds()))


def _session_response(row: EmployeeBreak, *, now: datetime | None = None) -> BreakSessionResponse:
    ended = row.ended_at
    if row.duration_seconds is not None:
        duration = row.duration_seconds
    elif ended is not None:
        duration = _duration_seconds(row.started_at, ended)
    elif now is not None:
        duration = _duration_seconds(row.started_at, now)
    else:
        duration = 0
    return BreakSessionResponse(
        id=row.id,
        employee_id=row.employee_id,
        work_date=row.work_date,
        started_at=row.started_at,
        ended_at=row.ended_at,
        duration_seconds=duration,
        is_active=row.ended_at is None,
        close_reason=row.close_reason,
    )


async def _employee_timezone(session: AsyncSession, emp: Employee) -> ZoneInfo:
    branch = (
        await session.execute(
            select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == emp.tenant_id)
        )
    ).scalar_one_or_none()
    return ZoneInfo((branch.timezone if branch else None) or "Asia/Kolkata")


async def close_breaks_past_midnight(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID | None = None,
) -> None:
    """Close any open break when the duty window for that work date has ended."""
    stmt = select(EmployeeBreak, Employee).join(
        Employee,
        (Employee.id == EmployeeBreak.employee_id) & (Employee.tenant_id == EmployeeBreak.tenant_id),
    ).where(
        EmployeeBreak.tenant_id == tenant_id,
        EmployeeBreak.ended_at.is_(None),
        EmployeeBreak.deleted_at.is_(None),
        Employee.deleted_at.is_(None),
    )
    if employee_id is not None:
        stmt = stmt.where(EmployeeBreak.employee_id == employee_id)
    rows = (await session.execute(stmt)).all()
    now = datetime.now(UTC)
    for brk, emp in rows:
        tz = await _employee_timezone(session, emp)
        now_local = now.astimezone(tz)
        shift, _weekly_off = await resolve_shift_for_date(
            session, tenant_id=tenant_id, employee=emp, work_date=brk.work_date
        )
        if shift is not None:
            _window_start, window_end = duty_window(
                work_date=brk.work_date,
                shift_start=shift.start_time,
                shift_end=shift.end_time,
                early_in_mins=shift.early_in_mins,
                late_out_mins=shift.late_out_mins,
                tz=tz,
            )
        else:
            window_end = datetime.combine(brk.work_date + timedelta(days=1), time.min, tzinfo=tz)
        if now_local <= window_end:
            continue
        ended = window_end.astimezone(UTC)
        brk.ended_at = ended
        brk.duration_seconds = _duration_seconds(brk.started_at, ended)
        brk.close_reason = "duty_window_end"
        brk.updated_at = now


async def start_break(session: AsyncSession, ctx: TenantContext) -> BreakSessionResponse:
    emp = await _get_actor_employee(session, ctx)
    await close_breaks_past_midnight(session, tenant_id=ctx.tenant_id, employee_id=emp.id)
    open_break = (
        await session.execute(
            select(EmployeeBreak).where(
                EmployeeBreak.tenant_id == ctx.tenant_id,
                EmployeeBreak.employee_id == emp.id,
                EmployeeBreak.ended_at.is_(None),
                EmployeeBreak.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if open_break is not None:
        raise ConflictError("A break is already active. End it before starting another.", code="BREAK_ACTIVE")

    branch = (
        await session.execute(
            select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == emp.tenant_id)
        )
    ).scalar_one()
    now = datetime.now(UTC)
    work_date, _shift, _tz = await resolve_active_duty(
        session, tenant_id=ctx.tenant_id, employee=emp, branch=branch, now_utc=now
    )
    row = EmployeeBreak(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        work_date=work_date,
        started_at=now,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(row)
    await session.flush()
    from src.production.service import recompute_sheet_if_exists

    await recompute_sheet_if_exists(
        session, tenant_id=ctx.tenant_id, employee=emp, work_date=work_date
    )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="attendance.break.started",
        entity_type="employee_break",
        entity_id=row.id,
        after_jsonb={"work_date": row.work_date.isoformat()},
    )
    return _session_response(row, now=now)


async def end_break(session: AsyncSession, ctx: TenantContext) -> BreakSessionResponse:
    emp = await _get_actor_employee(session, ctx)
    await close_breaks_past_midnight(session, tenant_id=ctx.tenant_id, employee_id=emp.id)
    row = (
        await session.execute(
            select(EmployeeBreak).where(
                EmployeeBreak.tenant_id == ctx.tenant_id,
                EmployeeBreak.employee_id == emp.id,
                EmployeeBreak.ended_at.is_(None),
                EmployeeBreak.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("No active break to end.")
    now = datetime.now(UTC)
    if now < row.started_at:
        raise ValidationError("Break end time cannot be before the start time.")
    row.ended_at = now
    row.duration_seconds = _duration_seconds(row.started_at, now)
    row.close_reason = "manual"
    row.updated_by = ctx.identity_id
    await session.flush()
    from src.production.service import recompute_sheet_if_exists

    await recompute_sheet_if_exists(
        session, tenant_id=ctx.tenant_id, employee=emp, work_date=row.work_date
    )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="attendance.break.ended",
        entity_type="employee_break",
        entity_id=row.id,
        after_jsonb={"duration_seconds": row.duration_seconds},
    )
    return _session_response(row)


async def today_break_summary(session: AsyncSession, ctx: TenantContext) -> BreakTodaySummary:
    emp = await _get_actor_employee(session, ctx)
    await close_breaks_past_midnight(session, tenant_id=ctx.tenant_id, employee_id=emp.id)
    branch = (
        await session.execute(
            select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == emp.tenant_id)
        )
    ).scalar_one()
    now = datetime.now(UTC)
    work_date, _shift, tz = await resolve_active_duty(
        session, tenant_id=ctx.tenant_id, employee=emp, branch=branch, now_utc=now
    )
    rows = (
        await session.execute(
            select(EmployeeBreak)
            .where(
                EmployeeBreak.tenant_id == ctx.tenant_id,
                EmployeeBreak.employee_id == emp.id,
                EmployeeBreak.work_date == work_date,
                EmployeeBreak.deleted_at.is_(None),
            )
            .order_by(EmployeeBreak.started_at)
        )
    ).scalars().all()
    sessions = [_session_response(row, now=now) for row in rows]
    return BreakTodaySummary(
        work_date=work_date,
        timezone=str(tz),
        break_count=len(sessions),
        total_seconds=sum(item.duration_seconds for item in sessions),
        active_break=next((item for item in sessions if item.is_active), None),
        sessions=sessions,
    )


async def break_history(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    start_date: date,
    end_date: date,
) -> BreakHistoryResponse:
    if end_date < start_date:
        raise ValidationError("End date must be on or after the start date.")
    emp = await _get_actor_employee(session, ctx)
    await close_breaks_past_midnight(session, tenant_id=ctx.tenant_id, employee_id=emp.id)
    now = datetime.now(UTC)
    rows = (
        await session.execute(
            select(EmployeeBreak)
            .where(
                EmployeeBreak.tenant_id == ctx.tenant_id,
                EmployeeBreak.employee_id == emp.id,
                EmployeeBreak.work_date >= start_date,
                EmployeeBreak.work_date <= end_date,
                EmployeeBreak.deleted_at.is_(None),
            )
            .order_by(EmployeeBreak.work_date.desc(), EmployeeBreak.started_at)
        )
    ).scalars().all()
    counts: dict[date, int] = {}
    for row in rows:
        counts[row.work_date] = counts.get(row.work_date, 0) + 1
    sessions = [_session_response(row, now=now) for row in rows]
    return BreakHistoryResponse(
        start_date=start_date,
        end_date=end_date,
        sessions=sessions,
        breaks_by_date={day.isoformat(): count for day, count in counts.items()},
    )


async def _visible_break_employee_ids(session: AsyncSession, ctx: TenantContext) -> set[uuid.UUID]:
    grants = await load_actor_grants(session, ctx)
    role_codes = {grant.role_code for grant in grants}
    if role_codes & ORG_WIDE_BREAK_ROLES:
        rows = (
            await session.execute(
                select(Employee.id).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.deleted_at.is_(None),
                    Employee.status != "exited",
                )
            )
        ).scalars().all()
        return set(rows)
    if not (role_codes & TEAM_ATTENDANCE_ROLES):
        raise ForbiddenError("You can view break reports only for your team or as HR, Admin, or Owner.")
    _actor_id, _direct, subtree = await load_actor_reporting_sets(session, ctx)
    return set(subtree)


async def break_report(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    start_date: date,
    end_date: date,
    employee_id: uuid.UUID | None = None,
    manager_id: uuid.UUID | None = None,
) -> list[BreakReportRow]:
    if end_date < start_date:
        raise ValidationError("End date must be on or after the start date.")
    await close_breaks_past_midnight(session, tenant_id=ctx.tenant_id)
    visible = await _visible_break_employee_ids(session, ctx)
    if employee_id is not None:
        if employee_id not in visible:
            raise ForbiddenError("You cannot view break data for this employee.")
        visible = {employee_id}
    if not visible:
        return []

    employees = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id.in_(visible),
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    if manager_id is not None:
        employees = [emp for emp in employees if emp.manager_id == manager_id]
    emp_map = {emp.id: emp for emp in employees}
    if not emp_map:
        return []

    manager_ids = {emp.manager_id for emp in employees if emp.manager_id is not None}
    managers = {}
    if manager_ids:
        managers = {
            row.id: row
            for row in (
                await session.execute(
                    select(Employee).where(
                        Employee.tenant_id == ctx.tenant_id,
                        Employee.id.in_(manager_ids),
                    )
                )
            ).scalars().all()
        }

    breaks = (
        await session.execute(
            select(EmployeeBreak)
            .where(
                EmployeeBreak.tenant_id == ctx.tenant_id,
                EmployeeBreak.employee_id.in_(emp_map),
                EmployeeBreak.work_date >= start_date,
                EmployeeBreak.work_date <= end_date,
                EmployeeBreak.deleted_at.is_(None),
            )
            .order_by(EmployeeBreak.work_date.desc(), EmployeeBreak.started_at)
        )
    ).scalars().all()
    now = datetime.now(UTC)
    grouped: dict[tuple[uuid.UUID, date], list[EmployeeBreak]] = {}
    for row in breaks:
        grouped.setdefault((row.employee_id, row.work_date), []).append(row)

    report: list[BreakReportRow] = []
    for (emp_id, work_date), sessions in grouped.items():
        emp = emp_map[emp_id]
        manager = managers.get(emp.manager_id) if emp.manager_id else None
        durations = [
            _session_response(item, now=now).duration_seconds
            for item in sessions
        ]
        report.append(
            BreakReportRow(
                employee_id=emp.id,
                employee_name=f"{emp.first_name} {emp.last_name}".strip(),
                emp_code=emp.emp_code,
                reporting_manager=(
                    f"{manager.first_name} {manager.last_name}".strip() if manager else None
                ),
                work_date=work_date,
                break_count=len(sessions),
                durations_seconds=durations,
                total_seconds=sum(durations),
            )
        )
    report.sort(key=lambda row: (row.work_date, row.emp_code), reverse=True)
    return report
