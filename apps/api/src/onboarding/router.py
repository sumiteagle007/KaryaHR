"""FastAPI router for Pre-Joiner KYC, Onboarding, Assets, Disciplinary, Rosters & Clearances."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.client_ip import extract_client_ip
from src.core.database import TenantContext, get_platform_db
from src.core.rate_limit import enforce_rate_limit
from src.core.redis import AuthVersionStore, get_auth_store
from src.identity.dependencies import get_tenant_db, require_permission
from src.onboarding import service
from src.onboarding.schemas import (
    AssetCreateRequest,
    AssetResponse,
    AssetReturnRequest,
    AssetTypeCreateRequest,
    AssetTypeResponse,
    DisciplinaryCreateRequest,
    DisciplinaryResponse,
    ExitClearanceActionRequest,
    ExitClearanceResponse,
    LetterTemplateCreateRequest,
    LetterTemplateResponse,
    OnboardingTaskResponse,
    PreJoinerCreateRequest,
    PreJoinerKycSubmitRequest,
    PreJoinerResponse,
    PublicPreJoinerKycResponse,
    PublicPreJoinerKycSubmitRequest,
    PublicPreJoinerPortalRequest,
    PublicPreJoinerPortalResponse,
    ShiftRosterBulkRequest,
    ShiftRosterResponse,
)

router = APIRouter(prefix="/onboarding", tags=["Onboarding, Assets, Rosters & Disciplinary (MVP 1B)"])


@router.get("/pre-joiners", response_model=list[PreJoinerResponse])
async def get_pre_joiners(
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[PreJoinerResponse]:
    return await service.list_pre_joiners(session, ctx)


@router.post("/pre-joiners", response_model=PreJoinerResponse, status_code=status.HTTP_201_CREATED)
async def invite_pre_joiner(
    payload: PreJoinerCreateRequest,
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PreJoinerResponse:
    return await service.create_pre_joiner(session, ctx, payload)


@router.post("/pre-joiners/{pre_joiner_id}/resend", response_model=PreJoinerResponse)
async def resend_pre_joiner(
    pre_joiner_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PreJoinerResponse:
    return await service.resend_pre_joiner_invite(session, ctx, pre_joiner_id)


@router.post("/pre-joiners/{pre_joiner_id}/kyc", response_model=PreJoinerResponse)
async def submit_kyc(
    pre_joiner_id: uuid.UUID,
    payload: PreJoinerKycSubmitRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PreJoinerResponse:
    return await service.submit_pre_joiner_kyc(session, ctx, pre_joiner_id, payload)


@router.post("/public/pre-joiners/{pre_joiner_id}/portal", response_model=PublicPreJoinerPortalResponse)
async def post_public_pre_joiner(
    pre_joiner_id: uuid.UUID,
    payload: PublicPreJoinerPortalRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PublicPreJoinerPortalResponse:
    await enforce_rate_limit(
        auth_store,
        scope="kyc_portal",
        identifier=f"{extract_client_ip(request)}:{payload.invite_token[:12]}",
        limit=10,
        ttl_seconds=900,
        message="Too many KYC portal attempts. Please wait before trying again.",
    )
    return await service.get_public_pre_joiner_portal(
        session,
        pre_joiner_id,
        tenant_id=payload.tenant_id,
        invite_token=payload.invite_token,
    )


@router.post("/public/pre-joiners/{pre_joiner_id}/kyc", response_model=PublicPreJoinerKycResponse)
async def submit_public_kyc(
    pre_joiner_id: uuid.UUID,
    payload: PublicPreJoinerKycSubmitRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PublicPreJoinerKycResponse:
    await enforce_rate_limit(
        auth_store,
        scope="kyc_submit",
        identifier=f"{extract_client_ip(request)}:{payload.invite_token[:12]}",
        limit=10,
        ttl_seconds=900,
        message="Too many KYC submissions. Please wait before trying again.",
    )
    return await service.submit_public_pre_joiner_kyc(session, pre_joiner_id, payload)


@router.post("/pre-joiners/{pre_joiner_id}/convert", response_model=PreJoinerResponse)
async def convert_pre_joiner(
    pre_joiner_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> PreJoinerResponse:
    return await service.convert_pre_joiner_to_employee(session, ctx, pre_joiner_id)


@router.get("/tasks", response_model=list[OnboardingTaskResponse])
async def get_onboarding_tasks(
    employee_id: uuid.UUID | None = Query(default=None),
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[OnboardingTaskResponse]:
    return await service.list_onboarding_tasks(session, ctx, employee_id=employee_id)


@router.post("/tasks/{task_id}/complete", response_model=OnboardingTaskResponse)
async def complete_task(
    task_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> OnboardingTaskResponse:
    return await service.complete_onboarding_task(session, ctx, task_id)


@router.get("/asset-types", response_model=list[AssetTypeResponse])
async def get_asset_types(
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[AssetTypeResponse]:
    return await service.list_asset_types(session, ctx)


@router.post("/asset-types", response_model=AssetTypeResponse, status_code=status.HTTP_201_CREATED)
async def post_asset_type(
    payload: AssetTypeCreateRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> AssetTypeResponse:
    return await service.create_asset_type(session, ctx, payload)


@router.get("/assets", response_model=list[AssetResponse])
async def get_assets(
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[AssetResponse]:
    return await service.list_assets(session, ctx)


@router.post("/assets", response_model=AssetResponse, status_code=status.HTTP_201_CREATED)
async def issue_employee_asset(
    payload: AssetCreateRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> AssetResponse:
    return await service.issue_asset(session, ctx, payload)


@router.post("/assets/{asset_id}/return", response_model=AssetResponse)
async def return_employee_asset(
    asset_id: uuid.UUID,
    payload: AssetReturnRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> AssetResponse:
    return await service.return_asset(session, ctx, asset_id, payload)


@router.get("/disciplinary", response_model=list[DisciplinaryResponse])
async def get_disciplinary(
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[DisciplinaryResponse]:
    return await service.list_disciplinary_records(session, ctx)


@router.post(
    "/disciplinary",
    response_model=DisciplinaryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_disciplinary(
    payload: DisciplinaryCreateRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> DisciplinaryResponse:
    return await service.create_disciplinary_record(session, ctx, payload)


@router.get("/shift-rosters", response_model=list[ShiftRosterResponse])
async def get_rosters(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    ctx: TenantContext = Depends(require_permission("attendance.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[ShiftRosterResponse]:
    return await service.list_shift_rosters(session, ctx, date_from=date_from, date_to=date_to)


@router.post("/shift-rosters/bulk", response_model=list[ShiftRosterResponse])
async def bulk_upsert_rosters(
    payload: ShiftRosterBulkRequest,
    ctx: TenantContext = Depends(require_permission("attendance.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[ShiftRosterResponse]:
    return await service.upsert_shift_rosters_bulk(session, ctx, payload)


@router.get("/exit-clearances/{exit_request_id}", response_model=list[ExitClearanceResponse])
async def get_exit_clearances(
    exit_request_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("exit.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[ExitClearanceResponse]:
    return await service.ensure_and_list_exit_clearances(session, ctx, exit_request_id)


@router.post("/exit-clearances/{clearance_id}/act", response_model=ExitClearanceResponse)
async def act_exit_clearance(
    clearance_id: uuid.UUID,
    payload: ExitClearanceActionRequest,
    ctx: TenantContext = Depends(require_permission("exit.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> ExitClearanceResponse:
    return await service.act_on_exit_clearance(session, ctx, clearance_id, payload)


@router.get("/letter-templates", response_model=list[LetterTemplateResponse])
async def get_letter_templates(
    ctx: TenantContext = Depends(require_permission("org.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[LetterTemplateResponse]:
    return await service.list_letter_templates(session, ctx)


@router.post("/letter-templates", response_model=LetterTemplateResponse)
async def save_letter_template(
    payload: LetterTemplateCreateRequest,
    ctx: TenantContext = Depends(require_permission("org.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> LetterTemplateResponse:
    return await service.upsert_letter_template(session, ctx, payload)
