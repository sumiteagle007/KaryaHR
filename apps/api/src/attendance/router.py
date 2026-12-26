"""Attendance, Shifts, Holidays, Selfies, Biometrics, Regularizations & Cutoff HTTP router."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.breaks import (
    break_history,
    break_report,
    end_break,
    start_break,
    today_break_summary,
)
from src.attendance.schemas import (
    AttendancePolicyCreateRequest,
    AttendancePolicyResponse,
    BiometricPushRequest,
    BiometricPushResponse,
    BreakHistoryResponse,
    BreakReportRow,
    BreakSessionResponse,
    BreakTodaySummary,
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
    ShiftAssignmentRequest,
    ShiftAssignmentResponse,
    ShiftCreateRequest,
    ShiftResponse,
    TeamAttendanceMember,
    TeamAttendanceTodayResponse,
    TodayAttendanceResponse,
)
from src.attendance.selfie_storage import store_local_selfie_bytes
from src.attendance.service import (
    commit_holiday_import,
    create_holiday,
    create_policy,
    create_selfie_upload_spec,
    create_shift,
    export_team_attendance_xlsx,
    get_actor_employee,
    get_today_attendance,
    ingest_biometric_push,
    list_daily_attendance,
    list_holidays,
    list_od_requests,
    list_policies,
    list_shift_assignments,
    list_shifts,
    list_team_attendance_members,
    lock_attendance_cutoff,
    preview_holiday_import,
    record_punch,
    submit_od_request,
    submit_regularization,
    upsert_employee_shift_assignment,
)
from src.attendance.team_today import team_attendance_today
from src.core.client_ip import extract_client_ip
from src.core.database import TenantContext, activate_tenant_rls, get_platform_db
from src.core.rate_limit import enforce_rate_limit
from src.core.redis import AuthVersionStore, get_auth_store
from src.identity.dependencies import get_tenant_db, require_permission

router = APIRouter(prefix="/attendance", tags=["Attendance & Shifts"])


@router.get("/shifts", response_model=list[ShiftResponse])
async def get_shifts(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[ShiftResponse]:
    return await list_shifts(session, ctx)


@router.post("/shifts", response_model=ShiftResponse, status_code=201)
async def post_shift(
    payload: ShiftCreateRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> ShiftResponse:
    return await create_shift(session, ctx, payload)


@router.get("/shift-assignments", response_model=list[ShiftAssignmentResponse])
async def get_shift_assignments(
    employee_id: uuid.UUID | None = None,
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[ShiftAssignmentResponse]:
    return await list_shift_assignments(session, ctx, employee_id=employee_id)


@router.post("/shift-assignments", response_model=ShiftAssignmentResponse, status_code=201)
async def post_shift_assignment(
    payload: ShiftAssignmentRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> ShiftAssignmentResponse:
    return await upsert_employee_shift_assignment(
        session,
        ctx,
        employee_id=payload.employee_id,
        shift_id=payload.shift_id,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
    )


@router.get("/policies", response_model=list[AttendancePolicyResponse])
async def get_policies(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[AttendancePolicyResponse]:
    return await list_policies(session, ctx)


@router.post("/policies", response_model=AttendancePolicyResponse, status_code=201)
async def post_policy(
    payload: AttendancePolicyCreateRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> AttendancePolicyResponse:
    return await create_policy(session, ctx, payload)


@router.get("/holidays", response_model=list[HolidayResponse])
async def get_holidays(
    year: int | None = None,
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[HolidayResponse]:
    return await list_holidays(session, ctx, year)


@router.post("/holidays", response_model=HolidayResponse, status_code=201)
async def post_holiday(
    payload: HolidayCreateRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> HolidayResponse:
    return await create_holiday(session, ctx, payload)


@router.get("/holidays/import/template")
async def download_holiday_import_template(
    file_format: str = Query(default="xlsx", alias="format", pattern="^(xlsx|csv)$"),
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
) -> Response:
    from src.attendance.holiday_import import generate_holiday_import_template

    _ = ctx
    as_csv = file_format == "csv"
    content = generate_holiday_import_template(as_csv=as_csv)
    filename = "karyahr_holiday_list.csv" if as_csv else "karyahr_holiday_list.xlsx"
    media_type = "text/csv" if as_csv else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/holidays/import/preview", response_model=HolidayImportPreviewResponse)
async def post_holiday_import_preview(
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> HolidayImportPreviewResponse:
    return await preview_holiday_import(
        session, ctx, await file.read(), file.filename or "holidays.xlsx"
    )


@router.post("/holidays/import/commit", response_model=HolidayImportCommitResponse, status_code=201)
async def post_holiday_import_commit(
    payload: HolidayImportCommitRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> HolidayImportCommitResponse:
    return await commit_holiday_import(session, ctx, payload)


@router.post("/selfie-upload-url", response_model=SelfieUploadUrlResponse)
async def get_selfie_upload_url(
    ctx: TenantContext = Depends(require_permission("attendance.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> SelfieUploadUrlResponse:
    return await create_selfie_upload_spec(session, ctx, auth_store)


@router.put("/selfies/upload")
async def put_local_selfie(
    request: Request,
    key: str = Query(..., min_length=16, max_length=240),
    ctx: TenantContext = Depends(require_permission("attendance.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> JSONResponse:
    emp = await get_actor_employee(session, ctx)
    body = await request.body()
    await store_local_selfie_bytes(
        auth_store=auth_store,
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        s3_key=key,
        content_type=request.headers.get("content-type"),
        body=body,
    )
    return JSONResponse({"status": "stored", "s3_key": key})


@router.post("/punch", response_model=PunchResponse, status_code=201)
async def post_punch(
    payload: PunchRequest,
    request: Request,
    ctx: TenantContext = Depends(require_permission("attendance.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PunchResponse:
    client_ip = request.client.host if request.client else None
    return await record_punch(
        session=session,
        ctx=ctx,
        payload=payload,
        client_ip=client_ip,
        auth_store=auth_store,
    )


@router.post("/biometric/push", response_model=BiometricPushResponse)
async def biometric_push(
    request: Request,
    payload: BiometricPushRequest,
    tenant_id: uuid.UUID = Header(..., alias="X-Tenant-ID"),
    api_key: str = Header(..., alias="X-Biometric-Key"),
    timestamp: str | None = Header(default=None, alias="X-Biometric-Timestamp"),
    signature: str | None = Header(default=None, alias="X-Biometric-Signature"),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> BiometricPushResponse:
    await enforce_rate_limit(
        auth_store,
        scope="biometric",
        identifier=f"{extract_client_ip(request)}:{payload.device_id}",
        limit=60,
        ttl_seconds=60,
        message="Too many biometric pushes. Please wait before trying again.",
    )
    from src.core.database import activate_auth_bootstrap

    await activate_auth_bootstrap(session)
    await activate_tenant_rls(session, tenant_id=tenant_id)
    raw_body = await request.body()
    return await ingest_biometric_push(
        session=session,
        tenant_id=tenant_id,
        raw_api_key=api_key,
        payload=payload,
        timestamp_header=timestamp,
        signature_header=signature,
        raw_body=raw_body,
    )


@router.get("/today", response_model=TodayAttendanceResponse)
async def get_today(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> TodayAttendanceResponse:
    return await get_today_attendance(session=session, ctx=ctx)


@router.get("/daily", response_model=list[DailyAttendanceItem])
async def get_daily(
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: uuid.UUID | None = None,
    scope: Literal["self", "team"] = "self",
    shift_kind: Literal["day", "night"] | None = None,
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[DailyAttendanceItem]:
    return await list_daily_attendance(
        session=session,
        ctx=ctx,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        scope=scope,
        shift_kind=shift_kind,
    )


@router.get("/team-today", response_model=TeamAttendanceTodayResponse)
async def get_team_today(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> TeamAttendanceTodayResponse:
    return await team_attendance_today(session, ctx)


@router.post("/breaks/start", response_model=BreakSessionResponse, status_code=201)
async def post_break_start(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BreakSessionResponse:
    return await start_break(session, ctx)


@router.post("/breaks/end", response_model=BreakSessionResponse)
async def post_break_end(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BreakSessionResponse:
    return await end_break(session, ctx)


@router.get("/breaks/today", response_model=BreakTodaySummary)
async def get_breaks_today(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BreakTodaySummary:
    return await today_break_summary(session, ctx)


@router.get("/breaks/history", response_model=BreakHistoryResponse)
async def get_breaks_history(
    start_date: date = Query(...),
    end_date: date = Query(...),
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BreakHistoryResponse:
    return await break_history(session, ctx, start_date=start_date, end_date=end_date)


@router.get("/breaks/report", response_model=list[BreakReportRow])
async def get_breaks_report(
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: uuid.UUID | None = None,
    manager_id: uuid.UUID | None = None,
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[BreakReportRow]:
    return await break_report(
        session,
        ctx,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        manager_id=manager_id,
    )


@router.get("/team-members", response_model=list[TeamAttendanceMember])
async def get_team_members(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[TeamAttendanceMember]:
    return await list_team_attendance_members(session=session, ctx=ctx)


@router.get("/daily/export")
async def export_daily(
    start_date: date = Query(...),
    end_date: date = Query(...),
    employee_id: uuid.UUID | None = None,
    shift_kind: Literal["day", "night"] | None = None,
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> Response:
    content = await export_team_attendance_xlsx(
        session=session,
        ctx=ctx,
        start_date=start_date,
        end_date=end_date,
        employee_id=employee_id,
        shift_kind=shift_kind,
    )
    filename = f"team-attendance-{start_date.isoformat()}-to-{end_date.isoformat()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/od", response_model=list[OnDutyResponse])
async def get_od_requests(
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[OnDutyResponse]:
    return await list_od_requests(session, ctx)


@router.post("/od", response_model=OnDutyResponse, status_code=201)
async def post_od_request(
    payload: OnDutyCreateRequest,
    ctx: TenantContext = Depends(require_permission("attendance.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> OnDutyResponse:
    return await submit_od_request(session=session, ctx=ctx, payload=payload)


@router.post("/regularizations", response_model=RegularizationResponse, status_code=201)
async def post_regularization(
    payload: RegularizationCreateRequest,
    ctx: TenantContext = Depends(require_permission("attendance.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> RegularizationResponse:
    return await submit_regularization(session=session, ctx=ctx, payload=payload)


@router.post("/cutoff-lock", response_model=CutoffLockResponse)
async def post_cutoff_lock(
    payload: CutoffLockRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CutoffLockResponse:
    return await lock_attendance_cutoff(session=session, ctx=ctx, payload=payload)
