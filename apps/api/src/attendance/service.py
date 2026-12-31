"""Attendance service layer: shifts, policies, punches, biometrics, regularizations & cutoff lock."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.duty import (
    DutyCandidate,
    active_duty_work_date,
    attribute_punch,
    crosses_midnight,
    duty_window,
)
from src.attendance.engine import (
    attribute_work_date,
    compute_daily_attendance,
    evaluate_offline_drift,
    haversine_distance_m,
    is_weekly_off,
    resolve_effective_policy,
)
from src.attendance.models import (
    AttendanceDaily,
    AttendancePolicy,
    AttendancePunch,
    AttendanceRegularization,
    BiometricApiKey,
    EmployeeShiftAssignment,
    HolidayCalendar,
    OnDutyRequest,
    Shift,
)
from src.attendance.schemas import (
    AttendancePolicyCreateRequest,
    AttendancePolicyResponse,
    BiometricPushRequest,
    BiometricPushResponse,
    CutoffLockRequest,
    CutoffLockResponse,
    DailyAttendanceItem,
    HolidayCreateRequest,
    HolidayImportCommitRequest,
    HolidayImportCommitResponse,
    HolidayImportPreviewResponse,
    HolidayResponse,
    OnDutyCreateRequest,
    OnDutyResponse,
    PunchRequest,
    PunchResponse,
    RegularizationCreateRequest,
    RegularizationResponse,
    SelfieUploadUrlResponse,
    ShiftAssignmentResponse,
    ShiftCreateRequest,
    ShiftResponse,
    TeamAttendanceMember,
    TodayAttendanceResponse,
)
from src.attendance.selfie_storage import assert_punch_selfie, issue_selfie_upload
from src.attendance.shift_resolve import resolve_shift_for_date
from src.core.config import settings
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.core.redis import AuthVersionStore
from src.employees.models import DpdpConsent, Employee
from src.identity.dependencies import list_visible_employee_ids, load_actor_grants
from src.identity.service import write_audit_log
from src.org.models import Branch
from src.workflows.service import start_approval_instance


async def get_actor_employee(session: AsyncSession, ctx: TenantContext) -> Employee:
    return await _get_actor_employee(session, ctx)


async def _get_actor_employee(session: AsyncSession, ctx: TenantContext) -> Employee:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("No employee profile linked to your login membership.")
    return emp


async def _recompute_daily_for_date(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    employee: Employee,
    branch: Branch,
    work_date: date,
) -> AttendanceDaily:
    policies = (
        await session.execute(
            select(AttendancePolicy).where(
                AttendancePolicy.tenant_id == tenant_id,
                AttendancePolicy.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    policy = resolve_effective_policy(
        list(policies),
        employee_id=employee.id,
        dept_id=employee.dept_id,
        branch_id=employee.branch_id,
    )

    shift, roster_weekly_off = await resolve_shift_for_date(
        session, tenant_id=tenant_id, employee=employee, work_date=work_date
    )

    shift_start = shift.start_time if shift else time(9, 30)
    shift_end = shift.end_time if shift else time(18, 30)
    is_night = shift.is_night_shift if shift else False
    grace_mins = shift.grace_mins if shift else 15
    min_full = shift.min_full_day_mins if shift else 480
    min_half = shift.min_half_day_mins if shift else 240
    ot_eligible = shift.ot_eligible if shift else False
    ot_thresh = shift.ot_threshold_mins if shift else 30
    pairing_mode = policy.punch_pairing_mode if policy else "first_last"
    weekly_off_cfg = policy.weekly_off_jsonb if policy else {"days": ["SUN"]}

    tz = ZoneInfo(branch.timezone or "Asia/Kolkata")
    window_start_utc = datetime.combine(work_date - timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    window_end_utc = datetime.combine(work_date + timedelta(days=2), time.max, tzinfo=tz).astimezone(UTC)

    raw_punches = (
        await session.execute(
            select(AttendancePunch).where(
                AttendancePunch.tenant_id == tenant_id,
                AttendancePunch.employee_id == employee.id,
                AttendancePunch.punch_time_utc >= window_start_utc,
                AttendancePunch.punch_time_utc <= window_end_utc,
            )
        )
    ).scalars().all()

    matched_local: list[tuple[datetime, str]] = []
    for p in raw_punches:
        local_dt = p.punch_time_utc.astimezone(tz)
        if p.work_date is not None:
            if p.work_date == work_date:
                matched_local.append((local_dt, p.punch_type))
            continue
        if attribute_work_date(
            punch_local_dt=local_dt,
            shift_start=shift_start,
            shift_end=shift_end,
            is_night_shift=is_night,
        ) == work_date:
            matched_local.append((local_dt, p.punch_type))

    # BUG-106: Prioritize branch-specific holiday over company-wide holiday without MultipleResultsFound
    holiday = (
        await session.execute(
            select(HolidayCalendar)
            .where(
                HolidayCalendar.tenant_id == tenant_id,
                HolidayCalendar.holiday_date == work_date,
                HolidayCalendar.deleted_at.is_(None),
                (HolidayCalendar.branch_id == employee.branch_id)
                | (HolidayCalendar.branch_id.is_(None)),
            )
            .order_by(HolidayCalendar.branch_id.is_(None).asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    effective_weekly_off = True if roster_weekly_off else is_weekly_off(work_date, weekly_off_cfg)

    computed = compute_daily_attendance(
        matched_local,
        work_date=work_date,
        shift_start=shift_start,
        shift_end=shift_end,
        is_night_shift=is_night,
        grace_mins=grace_mins,
        min_full_day_mins=min_full,
        min_half_day_mins=min_half,
        ot_eligible=ot_eligible,
        ot_threshold_mins=ot_thresh,
        pairing_mode=pairing_mode,
        is_holiday=holiday is not None,
        is_weekly_off_day=effective_weekly_off,
    )

    daily = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == tenant_id,
                AttendanceDaily.employee_id == employee.id,
                AttendanceDaily.work_date == work_date,
            )
        )
    ).scalar_one_or_none()

    if daily is None:
        daily = AttendanceDaily(
            tenant_id=tenant_id,
            employee_id=employee.id,
            shift_id=shift.id if shift else None,
            work_date=work_date,
            status=computed.status,
            worked_mins=computed.worked_mins,
            late_mins=computed.late_mins,
            ot_mins=computed.ot_mins,
            is_locked=False,
        )
        session.add(daily)
    else:
        if daily.is_locked:
            raise ConflictError("Attendance for this date is locked for payroll.", code="ATTENDANCE_LOCKED")
        daily.shift_id = shift.id if shift else None
        daily.status = computed.status
        daily.worked_mins = computed.worked_mins
        daily.late_mins = computed.late_mins
        daily.ot_mins = computed.ot_mins
    await session.flush()
    from src.production.service import recompute_sheet_if_exists

    await recompute_sheet_if_exists(
        session, tenant_id=tenant_id, employee=employee, work_date=work_date
    )
    return daily


def _shift_response(shift: Shift) -> ShiftResponse:
    return ShiftResponse(
        id=shift.id,
        name=shift.name,
        start_time=shift.start_time,
        end_time=shift.end_time,
        is_night_shift=shift.is_night_shift,
        crosses_midnight=crosses_midnight(shift.start_time, shift.end_time),
        grace_mins=shift.grace_mins,
        min_full_day_mins=shift.min_full_day_mins,
        min_half_day_mins=shift.min_half_day_mins,
        ot_eligible=shift.ot_eligible,
        ot_threshold_mins=shift.ot_threshold_mins,
        ot_multiplier=shift.ot_multiplier,
        early_in_mins=shift.early_in_mins,
        late_out_mins=shift.late_out_mins,
        punch_debounce_mins=shift.punch_debounce_mins,
        standard_break_mins=shift.standard_break_mins,
    )


async def list_shifts(session: AsyncSession, ctx: TenantContext) -> list[ShiftResponse]:
    rows = (
        await session.execute(
            select(Shift).where(Shift.tenant_id == ctx.tenant_id, Shift.deleted_at.is_(None)).order_by(Shift.name)
        )
    ).scalars().all()
    return [_shift_response(s) for s in rows]


async def create_shift(
    session: AsyncSession, ctx: TenantContext, payload: ShiftCreateRequest
) -> ShiftResponse:
    if payload.start_time == payload.end_time:
        raise ValidationError("Shift start and end cannot be the same time.")
    night_label = (
        payload.is_night_shift
        if payload.is_night_shift is not None
        else crosses_midnight(payload.start_time, payload.end_time)
    )
    s = Shift(
        tenant_id=ctx.tenant_id,
        name=payload.name.strip(),
        start_time=payload.start_time,
        end_time=payload.end_time,
        is_night_shift=night_label,
        grace_mins=payload.grace_mins,
        min_full_day_mins=payload.min_full_day_mins,
        min_half_day_mins=payload.min_half_day_mins,
        ot_eligible=payload.ot_eligible,
        ot_threshold_mins=payload.ot_threshold_mins,
        ot_multiplier=payload.ot_multiplier,
        early_in_mins=payload.early_in_mins,
        late_out_mins=payload.late_out_mins,
        punch_debounce_mins=payload.punch_debounce_mins,
        standard_break_mins=payload.standard_break_mins,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(s)
    await session.flush()
    return _shift_response(s)


async def _require_shift(session: AsyncSession, tenant_id: uuid.UUID, shift_id: uuid.UUID) -> Shift:
    shift = (
        await session.execute(
            select(Shift).where(
                Shift.id == shift_id,
                Shift.tenant_id == tenant_id,
                Shift.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if shift is None:
        raise NotFoundError("Shift not found.")
    return shift


async def current_employee_shift(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee: Employee,
    on_date: date,
) -> tuple[uuid.UUID | None, str | None]:
    shift, _weekly_off = await resolve_shift_for_date(
        session, tenant_id=tenant_id, employee=employee, work_date=on_date
    )
    if shift is None:
        return None, None
    return shift.id, shift.name


async def upsert_employee_shift_assignment(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    employee_id: uuid.UUID,
    shift_id: uuid.UUID,
    effective_from: date,
    effective_to: date | None = None,
) -> ShiftAssignmentResponse:
    if effective_to is not None and effective_to < effective_from:
        raise ValidationError("Shift assignment end date cannot be before the start date.")
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")
    shift = await _require_shift(session, ctx.tenant_id, shift_id)

    open_rows = (
        await session.execute(
            select(EmployeeShiftAssignment).where(
                EmployeeShiftAssignment.tenant_id == ctx.tenant_id,
                EmployeeShiftAssignment.employee_id == employee_id,
                EmployeeShiftAssignment.deleted_at.is_(None),
                EmployeeShiftAssignment.effective_to.is_(None),
                EmployeeShiftAssignment.effective_from < effective_from,
            )
        )
    ).scalars().all()
    for row in open_rows:
        row.effective_to = effective_from - timedelta(days=1)
        row.updated_by = ctx.identity_id

    same_day = (
        await session.execute(
            select(EmployeeShiftAssignment).where(
                EmployeeShiftAssignment.tenant_id == ctx.tenant_id,
                EmployeeShiftAssignment.employee_id == employee_id,
                EmployeeShiftAssignment.deleted_at.is_(None),
                EmployeeShiftAssignment.effective_from == effective_from,
            )
        )
    ).scalar_one_or_none()
    if same_day is not None:
        same_day.shift_id = shift.id
        same_day.effective_to = effective_to
        same_day.updated_by = ctx.identity_id
        assignment = same_day
    else:
        assignment = EmployeeShiftAssignment(
            tenant_id=ctx.tenant_id,
            employee_id=employee_id,
            shift_id=shift.id,
            effective_from=effective_from,
            effective_to=effective_to,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(assignment)
    await session.flush()
    return ShiftAssignmentResponse(
        id=assignment.id,
        employee_id=assignment.employee_id,
        shift_id=assignment.shift_id,
        shift_name=shift.name,
        effective_from=assignment.effective_from,
        effective_to=assignment.effective_to,
    )


async def list_shift_assignments(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    employee_id: uuid.UUID | None = None,
) -> list[ShiftAssignmentResponse]:
    can_view_team = await _actor_can_view_team_attendance(session, ctx)
    actor = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    stmt = select(EmployeeShiftAssignment, Shift).join(
        Shift,
        (Shift.id == EmployeeShiftAssignment.shift_id) & (Shift.tenant_id == EmployeeShiftAssignment.tenant_id),
    ).where(
        EmployeeShiftAssignment.tenant_id == ctx.tenant_id,
        EmployeeShiftAssignment.deleted_at.is_(None),
    )
    if employee_id is not None:
        if not can_view_team and (actor is None or actor.id != employee_id):
            raise ForbiddenError("You can view shift assignments only for yourself.")
        stmt = stmt.where(EmployeeShiftAssignment.employee_id == employee_id)
    elif not can_view_team:
        if actor is None:
            return []
        stmt = stmt.where(EmployeeShiftAssignment.employee_id == actor.id)
    rows = (await session.execute(stmt.order_by(EmployeeShiftAssignment.effective_from.desc()))).all()
    return [
        ShiftAssignmentResponse(
            id=assignment.id,
            employee_id=assignment.employee_id,
            shift_id=assignment.shift_id,
            shift_name=shift.name,
            effective_from=assignment.effective_from,
            effective_to=assignment.effective_to,
        )
        for assignment, shift in rows
    ]


async def list_policies(session: AsyncSession, ctx: TenantContext) -> list[AttendancePolicyResponse]:
    rows = (
        await session.execute(
            select(AttendancePolicy).where(
                AttendancePolicy.tenant_id == ctx.tenant_id, AttendancePolicy.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    return [
        AttendancePolicyResponse(
            id=p.id,
            scope_level=p.scope_level,
            scope_ref_id=p.scope_ref_id,
            shift_id=p.shift_id,
            punch_pairing_mode=p.punch_pairing_mode,
            weekly_off_jsonb=p.weekly_off_jsonb,
            max_monthly_regularizations=p.max_monthly_regularizations,
            web_strict_punch_window=p.web_strict_punch_window,
        )
        for p in rows
    ]


async def create_policy(
    session: AsyncSession, ctx: TenantContext, payload: AttendancePolicyCreateRequest
) -> AttendancePolicyResponse:
    p = AttendancePolicy(
        tenant_id=ctx.tenant_id,
        scope_level=payload.scope_level,
        scope_ref_id=payload.scope_ref_id,
        shift_id=payload.shift_id,
        punch_pairing_mode=payload.punch_pairing_mode,
        weekly_off_jsonb=payload.weekly_off_jsonb,
        late_penalty_jsonb=payload.late_penalty_jsonb,
        ot_rules_jsonb=payload.ot_rules_jsonb,
        max_monthly_regularizations=payload.max_monthly_regularizations,
        web_strict_punch_window=payload.web_strict_punch_window,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(p)
    await session.flush()
    return AttendancePolicyResponse(
        id=p.id,
        scope_level=p.scope_level,
        scope_ref_id=p.scope_ref_id,
        shift_id=p.shift_id,
        punch_pairing_mode=p.punch_pairing_mode,
        weekly_off_jsonb=p.weekly_off_jsonb,
        max_monthly_regularizations=p.max_monthly_regularizations,
        web_strict_punch_window=p.web_strict_punch_window,
    )


def _holiday_response(holiday: HolidayCalendar, branch_name: str | None) -> HolidayResponse:
    return HolidayResponse(
        id=holiday.id,
        branch_id=holiday.branch_id,
        branch_name=branch_name,
        year=holiday.year,
        holiday_date=holiday.holiday_date,
        name=holiday.name,
        is_optional=holiday.is_optional,
    )


async def _branch_name_map(session: AsyncSession, ctx: TenantContext) -> dict[uuid.UUID, str]:
    rows = (
        await session.execute(
            select(Branch.id, Branch.name).where(
                Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None)
            )
        )
    ).all()
    return {row[0]: row[1] for row in rows}


async def _assert_holiday_branch(
    session: AsyncSession, ctx: TenantContext, branch_id: uuid.UUID | None
) -> str | None:
    if branch_id is None:
        return None
    name = (
        await session.execute(
            select(Branch.name).where(
                Branch.id == branch_id,
                Branch.tenant_id == ctx.tenant_id,
                Branch.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if name is None:
        raise ValidationError("Choose a branch that belongs to this workspace.", code="HOLIDAY_BRANCH_NOT_FOUND")
    return str(name)


async def _holiday_exists(
    session: AsyncSession,
    ctx: TenantContext,
    holiday_date: date,
    branch_id: uuid.UUID | None,
) -> bool:
    scope = (
        HolidayCalendar.branch_id.is_(None)
        if branch_id is None
        else HolidayCalendar.branch_id == branch_id
    )
    existing = (
        await session.execute(
            select(HolidayCalendar.id).where(
                HolidayCalendar.tenant_id == ctx.tenant_id,
                HolidayCalendar.deleted_at.is_(None),
                HolidayCalendar.holiday_date == holiday_date,
                scope,
            )
        )
    ).scalar_one_or_none()
    return existing is not None


async def list_holidays(
    session: AsyncSession, ctx: TenantContext, year: int | None = None
) -> list[HolidayResponse]:
    stmt = (
        select(HolidayCalendar, Branch.name)
        .outerjoin(
            Branch,
            (Branch.id == HolidayCalendar.branch_id) & (Branch.tenant_id == HolidayCalendar.tenant_id),
        )
        .where(HolidayCalendar.tenant_id == ctx.tenant_id, HolidayCalendar.deleted_at.is_(None))
    )
    if year is not None:
        stmt = stmt.where(HolidayCalendar.year == year)
    rows = (await session.execute(stmt.order_by(HolidayCalendar.holiday_date))).all()
    return [_holiday_response(holiday, branch_name) for holiday, branch_name in rows]


async def create_holiday(
    session: AsyncSession, ctx: TenantContext, payload: HolidayCreateRequest
) -> HolidayResponse:
    branch_name = await _assert_holiday_branch(session, ctx, payload.branch_id)
    if await _holiday_exists(session, ctx, payload.holiday_date, payload.branch_id):
        raise ConflictError(
            "This date is already on the holiday list for that branch.",
            code="HOLIDAY_ALREADY_EXISTS",
        )
    holiday = HolidayCalendar(
        tenant_id=ctx.tenant_id,
        branch_id=payload.branch_id,
        year=payload.holiday_date.year,
        holiday_date=payload.holiday_date,
        name=payload.name.strip(),
        is_optional=payload.is_optional,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(holiday)
    await session.flush()
    return _holiday_response(holiday, branch_name)


async def preview_holiday_import(
    session: AsyncSession, ctx: TenantContext, file_bytes: bytes, filename: str
) -> HolidayImportPreviewResponse:
    from src.attendance.holiday_import import parse_holiday_upload

    branches = await _branch_name_map(session, ctx)
    existing_rows = (
        await session.execute(
            select(HolidayCalendar.holiday_date, HolidayCalendar.branch_id).where(
                HolidayCalendar.tenant_id == ctx.tenant_id,
                HolidayCalendar.deleted_at.is_(None),
            )
        )
    ).all()
    return parse_holiday_upload(
        file_bytes,
        filename=filename or "holidays.xlsx",
        branches_by_name={name.casefold(): branch_id for branch_id, name in branches.items()},
        existing_keys={(row[0], row[1]) for row in existing_rows},
    )


async def commit_holiday_import(
    session: AsyncSession, ctx: TenantContext, payload: HolidayImportCommitRequest
) -> HolidayImportCommitResponse:
    branches = await _branch_name_map(session, ctx)
    seen: set[tuple[date, uuid.UUID | None]] = set()
    created = 0
    for row in payload.rows:
        if row.branch_id is not None and row.branch_id not in branches:
            raise ValidationError(
                "Choose a branch that belongs to this workspace.",
                code="HOLIDAY_BRANCH_NOT_FOUND",
            )
        key = (row.holiday_date, row.branch_id)
        if key in seen or await _holiday_exists(session, ctx, row.holiday_date, row.branch_id):
            raise ConflictError(
                f"{row.holiday_date.isoformat()} is already on the holiday list for that branch.",
                code="HOLIDAY_ALREADY_EXISTS",
            )
        seen.add(key)
        session.add(
            HolidayCalendar(
                tenant_id=ctx.tenant_id,
                branch_id=row.branch_id,
                year=row.holiday_date.year,
                holiday_date=row.holiday_date,
                name=row.name.strip(),
                is_optional=row.is_optional,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )
        created += 1
    await session.flush()
    return HolidayImportCommitResponse(imported_count=created)


async def create_selfie_upload_spec(
    session: AsyncSession,
    ctx: TenantContext,
    auth_store: AuthVersionStore,
) -> SelfieUploadUrlResponse:
    """Issue a short-lived upload grant bound to the acting employee."""
    emp = await _get_actor_employee(session, ctx)
    consent = (
        await session.execute(
            select(DpdpConsent.id).where(
                DpdpConsent.tenant_id == ctx.tenant_id,
                DpdpConsent.employee_id == emp.id,
                DpdpConsent.consent_scope == "selfie",
                DpdpConsent.notice_version == settings.dpdp_notice_version,
            )
        )
    ).scalar_one_or_none()
    if consent is None:
        raise ForbiddenError(
            "Record DPDP consent for attendance selfies before requesting an upload.",
            code="DPDP_CONSENT_REQUIRED",
        )
    s3_key, upload_url, expires = await issue_selfie_upload(
        auth_store=auth_store,
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
    )
    return SelfieUploadUrlResponse(
        s3_key=s3_key, upload_url=upload_url, expires_in_seconds=expires
    )


async def _duty_candidate(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee: Employee,
    work_date: date,
    tz: ZoneInfo,
) -> DutyCandidate:
    shift, _weekly_off = await resolve_shift_for_date(
        session, tenant_id=tenant_id, employee=employee, work_date=work_date
    )
    if shift is None:
        return DutyCandidate(work_date=work_date, shift_id=None, window=None, unassigned=True)
    return DutyCandidate(
        work_date=work_date,
        shift_id=shift.id,
        window=duty_window(
            work_date=work_date,
            shift_start=shift.start_time,
            shift_end=shift.end_time,
            early_in_mins=shift.early_in_mins,
            late_out_mins=shift.late_out_mins,
            tz=tz,
        ),
        unassigned=False,
    )


async def _yesterday_open_in(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    work_date: date,
) -> bool:
    punches = (
        await session.execute(
            select(AttendancePunch)
            .where(
                AttendancePunch.tenant_id == tenant_id,
                AttendancePunch.employee_id == employee_id,
                AttendancePunch.work_date == work_date,
            )
            .order_by(AttendancePunch.punch_time_utc.asc())
        )
    ).scalars().all()
    return bool(punches) and punches[-1].punch_type == "in"


async def attribute_employee_punch(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee: Employee,
    branch: Branch,
    punch_time_utc: datetime,
) -> tuple[date, uuid.UUID | None, bool, bool]:
    tz = ZoneInfo(branch.timezone or "Asia/Kolkata")
    punch_local = punch_time_utc.astimezone(tz)
    local_date = punch_local.date()
    yesterday = await _duty_candidate(
        session, tenant_id=tenant_id, employee=employee, work_date=local_date - timedelta(days=1), tz=tz
    )
    today = await _duty_candidate(
        session, tenant_id=tenant_id, employee=employee, work_date=local_date, tz=tz
    )
    open_in = await _yesterday_open_in(
        session, tenant_id=tenant_id, employee_id=employee.id, work_date=local_date - timedelta(days=1)
    )
    attributed = attribute_punch(
        punch_local=punch_local,
        yesterday=yesterday,
        today=today,
        yesterday_open_in=open_in,
    )
    return attributed.work_date, attributed.shift_id, attributed.outside_window, attributed.unassigned_shift


async def resolve_active_duty(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    employee: Employee,
    branch: Branch,
    now_utc: datetime | None = None,
) -> tuple[date, Shift | None, ZoneInfo]:
    """Return the duty date, shift, and timezone that are active for this employee now."""
    tz = ZoneInfo(branch.timezone or "Asia/Kolkata")
    now_local = (now_utc or datetime.now(UTC)).astimezone(tz)
    local_date = now_local.date()
    yesterday = await _duty_candidate(
        session,
        tenant_id=tenant_id,
        employee=employee,
        work_date=local_date - timedelta(days=1),
        tz=tz,
    )
    today = await _duty_candidate(
        session, tenant_id=tenant_id, employee=employee, work_date=local_date, tz=tz
    )
    open_in = await _yesterday_open_in(
        session,
        tenant_id=tenant_id,
        employee_id=employee.id,
        work_date=local_date - timedelta(days=1),
    )
    work_date = active_duty_work_date(
        now_local=now_local,
        yesterday=yesterday,
        today=today,
        yesterday_open_in=open_in,
    )
    shift, _weekly_off = await resolve_shift_for_date(
        session, tenant_id=tenant_id, employee=employee, work_date=work_date
    )
    return work_date, shift, tz


def punch_belongs_to_work_date(
    punch: AttendancePunch,
    *,
    work_date: date,
    tz: ZoneInfo,
    shift: Shift | None,
) -> bool:
    if punch.work_date is not None:
        return punch.work_date == work_date
    local_dt = punch.punch_time_utc.astimezone(tz)
    return (
        attribute_work_date(
            punch_local_dt=local_dt,
            shift_start=shift.start_time if shift else time(9, 30),
            shift_end=shift.end_time if shift else time(18, 30),
            is_night_shift=bool(shift.is_night_shift) if shift else False,
        )
        == work_date
    )


async def record_punch(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: PunchRequest,
    client_ip: str | None,
    auth_store: AuthVersionStore,
) -> PunchResponse:
    emp = await _get_actor_employee(session, ctx)
    if payload.selfie_s3_key:
        await assert_punch_selfie(
            auth_store=auth_store,
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            s3_key=payload.selfie_s3_key,
        )
    branch = (
        await session.execute(
            select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == ctx.tenant_id)
        )
    ).scalar_one()

    # IP whitelist check for non-WFH web punches
    if payload.source == "web" and not payload.is_wfh and branch.allowed_ips_jsonb:
        if client_ip not in branch.allowed_ips_jsonb:
            raise ForbiddenError(
                "Web clock-in is restricted to office Wi-Fi IP addresses.",
                code="IP_NOT_WHITELISTED",
            )

    # Geo-fence check for non-WFH PWA punches
    if (
        not payload.is_wfh
        and branch.lat is not None
        and branch.lng is not None
        and branch.geofence_radius_m is not None
    ):
        if payload.lat is None or payload.lng is None:
            raise ConflictError("GPS coordinates are required for office check-in.", code="GPS_REQUIRED")
        dist = haversine_distance_m(payload.lat, payload.lng, branch.lat, branch.lng)
        if dist > branch.geofence_radius_m:
            raise ForbiddenError(
                f"You are {dist}m from branch '{branch.name}' (limit {branch.geofence_radius_m}m).",
                code="OUTSIDE_GEOFENCE",
            )

    server_now = datetime.now(UTC)
    await session.execute(
        select(Employee.id)
        .where(Employee.id == emp.id, Employee.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    punch_time = payload.client_punch_utc or server_now
    drift_mins, ver_status = evaluate_offline_drift(
        client_punch_utc=punch_time,
        server_received_utc=server_now,
        is_offline_synced=payload.is_offline_synced,
    )

    work_dt, shift_id, outside_window, unassigned_shift = await attribute_employee_punch(
        session,
        tenant_id=ctx.tenant_id,
        employee=emp,
        branch=branch,
        punch_time_utc=punch_time,
    )
    policies = (
        await session.execute(
            select(AttendancePolicy).where(
                AttendancePolicy.tenant_id == ctx.tenant_id,
                AttendancePolicy.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    policy = resolve_effective_policy(
        list(policies),
        employee_id=emp.id,
        dept_id=emp.dept_id,
        branch_id=emp.branch_id,
    )
    if (
        outside_window
        and policy is not None
        and policy.web_strict_punch_window
        and payload.source in {"web", "pwa"}
    ):
        raise ForbiddenError(
            "This punch is outside the shift window. Submit a regularization instead.",
            code="OUTSIDE_PUNCH_WINDOW",
        )

    last_same = (
        await session.execute(
            select(AttendancePunch)
            .where(
                AttendancePunch.tenant_id == ctx.tenant_id,
                AttendancePunch.employee_id == emp.id,
                AttendancePunch.punch_type == payload.punch_type,
            )
            .order_by(AttendancePunch.punch_time_utc.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    debounce_mins = 2
    if shift_id is not None:
        shift_row = (
            await session.execute(select(Shift).where(Shift.id == shift_id, Shift.tenant_id == ctx.tenant_id))
        ).scalar_one_or_none()
        if shift_row is not None:
            debounce_mins = shift_row.punch_debounce_mins
    if last_same is not None:
        delta_mins = abs((punch_time - last_same.punch_time_utc).total_seconds()) / 60.0
        if delta_mins <= debounce_mins:
            daily = await _recompute_daily_for_date(
                session=session,
                tenant_id=ctx.tenant_id,
                employee=emp,
                branch=branch,
                work_date=last_same.work_date or work_dt,
            )
            return PunchResponse(
                id=last_same.id,
                employee_id=emp.id,
                punch_time_utc=last_same.punch_time_utc,
                clock_drift_mins=last_same.clock_drift_mins,
                verification_status=last_same.verification_status,
                work_date=daily.work_date,
                daily_status=daily.status,
                worked_mins=daily.worked_mins,
            )

    if outside_window or unassigned_shift:
        ver_status = "needs_manager_review"
    punch = AttendancePunch(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        punch_time_utc=punch_time,
        server_received_utc=server_now,
        clock_drift_mins=drift_mins,
        is_offline_synced=payload.is_offline_synced,
        verification_status=ver_status,
        punch_type=payload.punch_type,
        source=payload.source,
        lat=payload.lat,
        lng=payload.lng,
        selfie_s3_key=payload.selfie_s3_key,
        is_wfh=payload.is_wfh,
        ip_address=client_ip,
        work_date=work_dt,
        shift_id=shift_id,
        outside_window=outside_window,
        unassigned_shift=unassigned_shift,
    )
    session.add(punch)
    await session.flush()

    daily = await _recompute_daily_for_date(
        session=session,
        tenant_id=ctx.tenant_id,
        employee=emp,
        branch=branch,
        work_date=work_dt,
    )

    return PunchResponse(
        id=punch.id,
        employee_id=emp.id,
        punch_time_utc=punch.punch_time_utc,
        clock_drift_mins=drift_mins,
        verification_status=ver_status,
        work_date=daily.work_date,
        daily_status=daily.status,
        worked_mins=daily.worked_mins,
    )


async def ingest_biometric_push(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    raw_api_key: str,
    payload: BiometricPushRequest,
    timestamp_header: str | None = None,
    signature_header: str | None = None,
    raw_body: bytes | None = None,
) -> BiometricPushResponse:
    device_key = (
        await session.execute(
            select(BiometricApiKey).where(
                BiometricApiKey.tenant_id == tenant_id,
                BiometricApiKey.device_id == payload.device_id,
                BiometricApiKey.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    key_hash = hashlib.sha256(raw_api_key.encode("utf-8")).hexdigest()
    if device_key is None or not hmac.compare_digest(device_key.key_hash, key_hash):
        raise ForbiddenError("Invalid or revoked biometric device API key.", code="INVALID_BIOMETRIC_KEY")
    if not timestamp_header or not signature_header or raw_body is None:
        raise ForbiddenError(
            "Biometric pushes must include a timestamp and HMAC signature.",
            code="BIOMETRIC_SIGNATURE_REQUIRED",
        )
    try:
        ts = int(timestamp_header)
    except ValueError as exc:
        raise ForbiddenError("Invalid biometric timestamp.", code="BIOMETRIC_SIGNATURE_INVALID") from exc
    now_unix = int(datetime.now(UTC).timestamp())
    if abs(now_unix - ts) > 300:
        raise ForbiddenError("Biometric timestamp is outside the allowed window.", code="BIOMETRIC_REPLAY")
    expected = hmac.new(
        raw_api_key.encode("utf-8"),
        f"{ts}.".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise ForbiddenError("Invalid biometric signature.", code="BIOMETRIC_SIGNATURE_INVALID")

    accepted = 0
    deduped = 0
    ordered_punches = sorted(payload.punches, key=lambda item: (item.emp_code, item.punch_time_utc))
    for item in ordered_punches:
        emp = (
            await session.execute(
                select(Employee).where(
                    Employee.tenant_id == tenant_id,
                    Employee.emp_code == item.emp_code,
                    Employee.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if emp is None:
            continue
        punch_ts = item.punch_time_utc
        if punch_ts.tzinfo is None:
            punch_ts = punch_ts.replace(tzinfo=UTC)
        if abs((datetime.now(UTC) - punch_ts).total_seconds()) > 15 * 60:
            continue

        existing = (
            await session.execute(
                select(AttendancePunch.id).where(
                    AttendancePunch.tenant_id == tenant_id,
                    AttendancePunch.employee_id == emp.id,
                    AttendancePunch.punch_time_utc == item.punch_time_utc,
                    AttendancePunch.source == "api",
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            deduped += 1
            continue

        branch = (
            await session.execute(
                select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == tenant_id)
            )
        ).scalar_one()
        work_dt, shift_id, outside_window, unassigned_shift = await attribute_employee_punch(
            session,
            tenant_id=tenant_id,
            employee=emp,
            branch=branch,
            punch_time_utc=item.punch_time_utc,
        )
        session.add(
            AttendancePunch(
                tenant_id=tenant_id,
                employee_id=emp.id,
                punch_time_utc=item.punch_time_utc,
                punch_type=item.punch_type,
                source="api",
                device_id=payload.device_id,
                verification_status=(
                    "needs_manager_review" if outside_window or unassigned_shift else "verified"
                ),
                work_date=work_dt,
                shift_id=shift_id,
                outside_window=outside_window,
                unassigned_shift=unassigned_shift,
            )
        )
        await session.flush()
        await _recompute_daily_for_date(
            session=session,
            tenant_id=tenant_id,
            employee=emp,
            branch=branch,
            work_date=work_dt,
        )
        accepted += 1

    return BiometricPushResponse(accepted_count=accepted, deduplicated_count=deduped)


TEAM_ATTENDANCE_ROLES = frozenset(
    {
        "company_owner",
        "company_admin",
        "hr_head",
        "hr_executive",
        "dept_head",
        "reporting_manager",
        "team_leader",
    }
)


async def _actor_can_view_team_attendance(session: AsyncSession, ctx: TenantContext) -> bool:
    grants = await load_actor_grants(session, ctx)
    return any(grant.role_code in TEAM_ATTENDANCE_ROLES for grant in grants)


async def list_daily_attendance(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    start_date: date,
    end_date: date,
    employee_id: uuid.UUID | None = None,
    scope: str = "self",
    shift_kind: str | None = None,
) -> list[DailyAttendanceItem]:
    actor = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    visible_ids = await list_visible_employee_ids(session, ctx, "attendance.view")
    can_view_team = await _actor_can_view_team_attendance(session, ctx)

    if scope == "team":
        if not can_view_team:
            raise ForbiddenError("Only a manager, supervisor, HR, owner, or admin can view team attendance.")
        target_ids = set(visible_ids)
        if actor is not None:
            target_ids.discard(actor.id)
        if employee_id is not None:
            if employee_id not in target_ids:
                raise ForbiddenError("You do not have permission to view this employee's attendance.")
            target_ids = {employee_id}
    elif employee_id is not None:
        if actor is None or employee_id != actor.id:
            if not can_view_team or employee_id not in visible_ids:
                raise ForbiddenError("You do not have permission to view this employee's attendance.")
        target_ids = {employee_id}
    elif actor is not None:
        target_ids = {actor.id}
    else:
        target_ids = set()

    if not target_ids:
        return []

    rows = (
        await session.execute(
            select(AttendanceDaily, Employee)
            .join(
                Employee,
                (Employee.id == AttendanceDaily.employee_id) & (Employee.tenant_id == AttendanceDaily.tenant_id),
            )
            .where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.work_date >= start_date,
                AttendanceDaily.work_date <= end_date,
                AttendanceDaily.deleted_at.is_(None),
                AttendanceDaily.employee_id.in_(target_ids),
            )
            .order_by(AttendanceDaily.work_date.desc(), Employee.first_name, Employee.last_name)
        )
    ).all()

    shift_ids = {daily.shift_id for daily, _employee in rows if daily.shift_id is not None}
    shifts: dict[uuid.UUID, Shift] = {}
    if shift_ids:
        shift_rows = (
            await session.execute(select(Shift).where(Shift.tenant_id == ctx.tenant_id, Shift.id.in_(shift_ids)))
        ).scalars().all()
        shifts = {shift.id: shift for shift in shift_rows}

    branch_ids = {employee.branch_id for _daily, employee in rows}
    branches: dict[uuid.UUID, Branch] = {}
    if branch_ids:
        branch_rows = (
            await session.execute(
                select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.id.in_(branch_ids))
            )
        ).scalars().all()
        branches = {branch.id: branch for branch in branch_rows}

    window_start = datetime.combine(start_date - timedelta(days=1), time.min, tzinfo=UTC)
    window_end = datetime.combine(end_date + timedelta(days=2), time.min, tzinfo=UTC)
    punches = (
        await session.execute(
            select(AttendancePunch)
            .where(
                AttendancePunch.tenant_id == ctx.tenant_id,
                AttendancePunch.employee_id.in_(target_ids),
                AttendancePunch.punch_time_utc >= window_start,
                AttendancePunch.punch_time_utc < window_end,
            )
            .order_by(AttendancePunch.punch_time_utc.asc())
        )
    ).scalars().all()
    punches_by_employee: dict[uuid.UUID, list[AttendancePunch]] = {}
    for punch in punches:
        punches_by_employee.setdefault(punch.employee_id, []).append(punch)

    items: list[DailyAttendanceItem] = []
    for daily, employee in rows:
        shift = shifts.get(daily.shift_id) if daily.shift_id else None
        is_night = bool(shift.is_night_shift) if shift else False
        if shift_kind == "night" and not is_night:
            continue
        if shift_kind == "day" and is_night:
            continue
        branch = branches.get(employee.branch_id)
        tz = ZoneInfo((branch.timezone if branch else None) or "Asia/Kolkata")
        matched: list[AttendancePunch] = []
        for punch in punches_by_employee.get(employee.id, []):
            if punch_belongs_to_work_date(punch, work_date=daily.work_date, tz=tz, shift=shift):
                matched.append(punch)
        first_in_punch = next((punch for punch in matched if punch.punch_type == "in"), None)
        first_in = first_in_punch.punch_time_utc if first_in_punch else None
        last_out = next((punch.punch_time_utc for punch in reversed(matched) if punch.punch_type == "out"), None)
        source = first_in_punch.source if first_in_punch else (matched[0].source if matched else None)
        items.append(
            DailyAttendanceItem(
                id=daily.id,
                employee_id=daily.employee_id,
                employee_name=f"{employee.first_name} {employee.last_name}".strip(),
                emp_code=employee.emp_code,
                work_date=daily.work_date,
                shift_name=shift.name if shift else None,
                is_night_shift=is_night,
                first_in_utc=first_in,
                last_out_utc=last_out,
                source=source,
                status=daily.status,
                worked_mins=daily.worked_mins,
                late_mins=daily.late_mins,
                ot_mins=daily.ot_mins,
                is_locked=daily.is_locked,
            )
        )
    return items


async def list_team_attendance_members(
    *,
    session: AsyncSession,
    ctx: TenantContext,
) -> list[TeamAttendanceMember]:
    if not await _actor_can_view_team_attendance(session, ctx):
        raise ForbiddenError("Only a manager, supervisor, HR, owner, or admin can view team attendance.")
    actor = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    visible_ids = await list_visible_employee_ids(session, ctx, "attendance.view")
    if actor is not None:
        visible_ids.discard(actor.id)
    if not visible_ids:
        return []
    employees = (
        await session.execute(
            select(Employee)
            .where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id.in_(visible_ids),
                Employee.deleted_at.is_(None),
            )
            .order_by(Employee.first_name, Employee.last_name)
        )
    ).scalars().all()
    return [
        TeamAttendanceMember(
            employee_id=employee.id,
            employee_name=f"{employee.first_name} {employee.last_name}".strip(),
            emp_code=employee.emp_code,
        )
        for employee in employees
    ]


async def export_team_attendance_xlsx(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    start_date: date,
    end_date: date,
    employee_id: uuid.UUID | None = None,
    shift_kind: str | None = None,
) -> bytes:
    from io import BytesIO

    from openpyxl import Workbook

    rows = await list_daily_attendance(
        session=session,
        ctx=ctx,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        scope="team",
        shift_kind=shift_kind,
    )
    workbook = Workbook()
    daily_sheet = workbook.active
    daily_sheet.title = "Attendance"
    daily_sheet.append(
        [
            "Employee",
            "Employee Code",
            "Work Date",
            "Shift",
            "Shift Type",
            "Punch In",
            "Punch Out",
            "Status",
            "Worked Hours",
            "Late Minutes",
            "Overtime Minutes",
        ]
    )
    def _local_punch(value: datetime | None, tz: ZoneInfo) -> str:
        if value is None:
            return ""
        return value.astimezone(tz).strftime("%Y-%m-%d %H:%M")

    employee_ids = {row.employee_id for row in rows}
    employees_by_id: dict[uuid.UUID, Employee] = {}
    branches: dict[uuid.UUID, Branch] = {}
    if employee_ids:
        employee_rows = (
            await session.execute(
                select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.id.in_(employee_ids))
            )
        ).scalars().all()
        employees_by_id = {employee.id: employee for employee in employee_rows}
        branch_ids = {employee.branch_id for employee in employee_rows}
        if branch_ids:
            branch_rows = (
                await session.execute(
                    select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.id.in_(branch_ids))
                )
            ).scalars().all()
            branches = {branch.id: branch for branch in branch_rows}

    def _employee_tz(employee_id: uuid.UUID) -> ZoneInfo:
        employee = employees_by_id.get(employee_id)
        branch = branches.get(employee.branch_id) if employee is not None else None
        return ZoneInfo((branch.timezone if branch else None) or "Asia/Kolkata")

    for row in rows:
        tz = _employee_tz(row.employee_id)
        daily_sheet.append(
            [
                row.employee_name,
                row.emp_code,
                row.work_date.isoformat(),
                row.shift_name or "",
                "Night" if row.is_night_shift else "Day",
                _local_punch(row.first_in_utc, tz),
                _local_punch(row.last_out_utc, tz),
                row.status,
                round(row.worked_mins / 60, 2),
                row.late_mins,
                row.ot_mins,
            ]
        )

    punch_sheet = workbook.create_sheet("Punches")
    punch_sheet.append(["Employee", "Employee Code", "Work Date", "Punch Type", "Punch Time", "Source"])
    if employee_ids:
        names = {row.employee_id: (row.employee_name, row.emp_code) for row in rows}
        daily_rows = (
            await session.execute(
                select(AttendanceDaily).where(
                    AttendanceDaily.tenant_id == ctx.tenant_id,
                    AttendanceDaily.employee_id.in_(employee_ids),
                    AttendanceDaily.work_date >= start_date,
                    AttendanceDaily.work_date <= end_date,
                    AttendanceDaily.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        shift_ids = {daily.shift_id for daily in daily_rows if daily.shift_id is not None}
        shifts: dict[uuid.UUID, Shift] = {}
        if shift_ids:
            shift_rows = (
                await session.execute(
                    select(Shift).where(Shift.tenant_id == ctx.tenant_id, Shift.id.in_(shift_ids))
                )
            ).scalars().all()
            shifts = {shift.id: shift for shift in shift_rows}
        punches = (
            await session.execute(
                select(AttendancePunch)
                .where(
                    AttendancePunch.tenant_id == ctx.tenant_id,
                    AttendancePunch.employee_id.in_(employee_ids),
                    AttendancePunch.punch_time_utc
                    >= datetime.combine(start_date - timedelta(days=1), time.min, tzinfo=UTC),
                    AttendancePunch.punch_time_utc
                    < datetime.combine(end_date + timedelta(days=2), time.min, tzinfo=UTC),
                )
                .order_by(AttendancePunch.punch_time_utc.asc())
            )
        ).scalars().all()
        exported_keys = {(row.employee_id, row.work_date) for row in rows}
        daily_by_key = {(daily.employee_id, daily.work_date): daily for daily in daily_rows}
        for punch in punches:
            tz = _employee_tz(punch.employee_id)
            local_dt = punch.punch_time_utc.astimezone(tz)
            matched_date = None
            if punch.work_date is not None and (punch.employee_id, punch.work_date) in exported_keys:
                matched_date = punch.work_date
            else:
                for candidate in (local_dt.date(), local_dt.date() - timedelta(days=1)):
                    if (punch.employee_id, candidate) not in exported_keys:
                        continue
                    daily = daily_by_key.get((punch.employee_id, candidate))
                    shift = shifts.get(daily.shift_id) if daily is not None and daily.shift_id else None
                    if punch_belongs_to_work_date(punch, work_date=candidate, tz=tz, shift=shift):
                        matched_date = candidate
                        break
            if matched_date is None:
                continue
            name, code = names[punch.employee_id]
            punch_sheet.append(
                [
                    name,
                    code,
                    matched_date.isoformat(),
                    punch.punch_type,
                    local_dt.strftime("%Y-%m-%d %H:%M"),
                    punch.source,
                ]
            )

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def get_today_attendance(
    *,
    session: AsyncSession,
    ctx: TenantContext,
) -> TodayAttendanceResponse:
    """Return the signed-in employee's punch state for the current branch day."""
    emp = await _get_actor_employee(session, ctx)
    branch = (
        await session.execute(select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == ctx.tenant_id))
    ).scalar_one()
    work_date, shift, tz = await resolve_active_duty(
        session, tenant_id=ctx.tenant_id, employee=emp, branch=branch
    )

    punches = (
        (
            await session.execute(
                select(AttendancePunch)
                .where(
                    AttendancePunch.tenant_id == ctx.tenant_id,
                    AttendancePunch.employee_id == emp.id,
                    AttendancePunch.work_date == work_date,
                )
                .order_by(AttendancePunch.punch_time_utc.asc())
            )
        )
        .scalars()
        .all()
    )
    if not punches:
        day_start = datetime.combine(work_date, time.min, tzinfo=tz).astimezone(UTC)
        day_end = datetime.combine(work_date + timedelta(days=2), time.min, tzinfo=tz).astimezone(UTC)
        punches = (
            (
                await session.execute(
                    select(AttendancePunch)
                    .where(
                        AttendancePunch.tenant_id == ctx.tenant_id,
                        AttendancePunch.employee_id == emp.id,
                        AttendancePunch.punch_time_utc >= day_start,
                        AttendancePunch.punch_time_utc < day_end,
                    )
                    .order_by(AttendancePunch.punch_time_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        punches = [
            punch
            for punch in punches
            if punch_belongs_to_work_date(punch, work_date=work_date, tz=tz, shift=shift)
        ]

    first_in = next((p.punch_time_utc for p in punches if p.punch_type == "in"), None)
    last_out = next((p.punch_time_utc for p in reversed(punches) if p.punch_type == "out"), None)
    last_type = punches[-1].punch_type if punches else None
    if last_type not in ("in", "out"):
        last_type = None
    next_punch: str = "out" if last_type == "in" else "in"

    daily = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.employee_id == emp.id,
                AttendanceDaily.work_date == work_date,
                AttendanceDaily.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    return TodayAttendanceResponse(
        work_date=work_date,
        status=daily.status if daily else "not_punched",
        shift_name=shift.name if shift else None,
        first_in_utc=first_in,
        last_out_utc=last_out,
        last_punch_type=last_type,  # type: ignore[arg-type]
        next_punch_type=next_punch,  # type: ignore[arg-type]
        worked_mins=daily.worked_mins if daily else 0,
        crosses_midnight=crosses_midnight(shift.start_time, shift.end_time) if shift else False,
        is_night_shift=bool(shift.is_night_shift) if shift else False,
    )


async def submit_regularization(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: RegularizationCreateRequest,
) -> RegularizationResponse:
    emp = await _get_actor_employee(session, ctx)

    daily = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.employee_id == emp.id,
                AttendanceDaily.work_date == payload.work_date,
            )
        )
    ).scalar_one_or_none()
    if daily is not None and daily.is_locked:
        raise ConflictError(
            "Attendance for this date is locked for payroll. Process via LOP reversal next cycle.",
            code="ATTENDANCE_LOCKED",
        )

    month_start = payload.work_date.replace(day=1)
    month_count = (
        await session.execute(
            select(func.count(AttendanceRegularization.id)).where(
                AttendanceRegularization.tenant_id == ctx.tenant_id,
                AttendanceRegularization.employee_id == emp.id,
                AttendanceRegularization.work_date >= month_start,
                AttendanceRegularization.work_date <= payload.work_date,
                AttendanceRegularization.deleted_at.is_(None),
            )
        )
    ).scalar_one()

    policies = (
        await session.execute(
            select(AttendancePolicy).where(
                AttendancePolicy.tenant_id == ctx.tenant_id, AttendancePolicy.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    eff_policy = resolve_effective_policy(
        list(policies), employee_id=emp.id, dept_id=emp.dept_id, branch_id=emp.branch_id
    )
    cap = eff_policy.max_monthly_regularizations if eff_policy else 3
    if month_count >= cap:
        raise ConflictError(
            f"Monthly regularization limit ({cap}) reached for this period.",
            code="REGULARIZATION_CAP_EXCEEDED",
        )

    reg = AttendanceRegularization(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        work_date=payload.work_date,
        requested_in=payload.requested_in,
        requested_out=payload.requested_out,
        reason=payload.reason.strip(),
        approval_status="pending",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(reg)
    await session.flush()

    mgr_mid: uuid.UUID | None = None
    if emp.manager_id is not None:
        mgr = (
            await session.execute(
                select(Employee.membership_id).where(
                    Employee.id == emp.manager_id, Employee.tenant_id == ctx.tenant_id
                )
            )
        ).scalar_one_or_none()
        mgr_mid = mgr

    await start_approval_instance(
        session=session,
        tenant_id=ctx.tenant_id,
        entity_type="attendance_regularization",
        entity_id=reg.id,
        requester_membership_id=ctx.membership_id,
        candidate_approvers=[mgr_mid],
    )

    return RegularizationResponse(
        id=reg.id,
        employee_id=reg.employee_id,
        work_date=reg.work_date,
        approval_status=reg.approval_status,
        reason=reg.reason,
    )


async def finalize_regularization_decision(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    reg_id: uuid.UUID,
    approved: bool,
) -> None:
    reg = (
        await session.execute(
            select(AttendanceRegularization).where(
                AttendanceRegularization.id == reg_id,
                AttendanceRegularization.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if reg is None:
        return

    reg.approval_status = "approved" if approved else "rejected"
    if not approved:
        return

    emp = (
        await session.execute(
            select(Employee).where(Employee.id == reg.employee_id, Employee.tenant_id == ctx.tenant_id)
        )
    ).scalar_one()
    branch = (
        await session.execute(
            select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == ctx.tenant_id)
        )
    ).scalar_one()

    shift, _weekly_off = await resolve_shift_for_date(
        session, tenant_id=ctx.tenant_id, employee=emp, work_date=reg.work_date
    )
    for ptype, ptime in (("in", reg.requested_in), ("out", reg.requested_out)):
        session.add(
            AttendancePunch(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                punch_time_utc=ptime,
                punch_type=ptype,
                source="regularization",
                verification_status="verified",
                work_date=reg.work_date,
                shift_id=shift.id if shift else None,
                outside_window=False,
                unassigned_shift=shift is None,
            )
        )
    await session.flush()
    await _recompute_daily_for_date(
        session=session,
        tenant_id=ctx.tenant_id,
        employee=emp,
        branch=branch,
        work_date=reg.work_date,
    )


async def lock_attendance_cutoff(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: CutoffLockRequest,
) -> CutoffLockResponse:
    rows = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.work_date >= payload.start_date,
                AttendanceDaily.work_date <= payload.end_date,
            )
        )
    ).scalars().all()
    for row in rows:
        row.is_locked = True
        row.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="attendance.cutoff_locked",
        entity_type="attendance_daily",
        after_jsonb={
            "start_date": payload.start_date.isoformat(),
            "end_date": payload.end_date.isoformat(),
            "count": len(rows),
        },
        support_grant_id=ctx.support_grant_id,
    )
    return CutoffLockResponse(
        locked_records=len(rows),
        start_date=payload.start_date,
        end_date=payload.end_date,
    )


def _od_response(row: OnDutyRequest) -> OnDutyResponse:
    return OnDutyResponse(
        id=row.id,
        employee_id=row.employee_id,
        work_date=row.work_date,
        start_at=row.start_at,
        end_at=row.end_at,
        approval_status=row.approval_status,
        reason=row.reason,
    )


async def list_od_requests(session: AsyncSession, ctx: TenantContext) -> list[OnDutyResponse]:
    emp = await _get_actor_employee(session, ctx)
    rows = (
        await session.execute(
            select(OnDutyRequest)
            .where(
                OnDutyRequest.tenant_id == ctx.tenant_id,
                OnDutyRequest.employee_id == emp.id,
                OnDutyRequest.deleted_at.is_(None),
            )
            .order_by(OnDutyRequest.work_date.desc(), OnDutyRequest.created_at.desc())
        )
    ).scalars().all()
    return [_od_response(row) for row in rows]


async def submit_od_request(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: OnDutyCreateRequest,
) -> OnDutyResponse:
    if payload.end_at <= payload.start_at:
        raise ValidationError("OD end time must be after the start time.", code="OD_TIME_RANGE")
    if payload.start_at.tzinfo is None or payload.end_at.tzinfo is None:
        raise ValidationError("OD times must include a timezone.", code="OD_TIMEZONE_REQUIRED")

    emp = await _get_actor_employee(session, ctx)
    daily = (
        await session.execute(
            select(AttendanceDaily).where(
                AttendanceDaily.tenant_id == ctx.tenant_id,
                AttendanceDaily.employee_id == emp.id,
                AttendanceDaily.work_date == payload.work_date,
            )
        )
    ).scalar_one_or_none()
    if daily is not None and daily.is_locked:
        raise ConflictError(
            "Attendance for this date is locked for payroll. Process via LOP reversal next cycle.",
            code="ATTENDANCE_LOCKED",
        )

    existing = (
        await session.execute(
            select(OnDutyRequest.id).where(
                OnDutyRequest.tenant_id == ctx.tenant_id,
                OnDutyRequest.employee_id == emp.id,
                OnDutyRequest.work_date == payload.work_date,
                OnDutyRequest.approval_status == "pending",
                OnDutyRequest.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("An OD request for this date is already waiting for approval.", code="OD_PENDING")

    row = OnDutyRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        work_date=payload.work_date,
        start_at=payload.start_at,
        end_at=payload.end_at,
        reason=payload.reason.strip(),
        approval_status="pending",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(row)
    await session.flush()

    mgr_mid: uuid.UUID | None = None
    if emp.manager_id is not None:
        mgr_mid = (
            await session.execute(
                select(Employee.membership_id).where(
                    Employee.id == emp.manager_id, Employee.tenant_id == ctx.tenant_id
                )
            )
        ).scalar_one_or_none()

    await start_approval_instance(
        session=session,
        tenant_id=ctx.tenant_id,
        entity_type="od_request",
        entity_id=row.id,
        requester_membership_id=ctx.membership_id,
        candidate_approvers=[mgr_mid],
    )
    return _od_response(row)


async def finalize_od_decision(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    od_id: uuid.UUID,
    approved: bool,
) -> None:
    row = (
        await session.execute(
            select(OnDutyRequest).where(
                OnDutyRequest.id == od_id,
                OnDutyRequest.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return

    row.approval_status = "approved" if approved else "rejected"
    row.updated_by = ctx.identity_id
    if not approved:
        return

    from src.production.service import require_sheet_for_od

    await require_sheet_for_od(
        session, tenant_id=ctx.tenant_id, employee_id=row.employee_id, work_date=row.work_date
    )

    emp = (
        await session.execute(
            select(Employee).where(Employee.id == row.employee_id, Employee.tenant_id == ctx.tenant_id)
        )
    ).scalar_one()
    branch = (
        await session.execute(select(Branch).where(Branch.id == emp.branch_id, Branch.tenant_id == ctx.tenant_id))
    ).scalar_one()

    for punch_type, punch_time in (("in", row.start_at), ("out", row.end_at)):
        session.add(
            AttendancePunch(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                punch_time_utc=punch_time,
                punch_type=punch_type,
                source="od",
                verification_status="verified",
            )
        )
    await session.flush()
    await _recompute_daily_for_date(
        session=session,
        tenant_id=ctx.tenant_id,
        employee=emp,
        branch=branch,
        work_date=row.work_date,
    )
