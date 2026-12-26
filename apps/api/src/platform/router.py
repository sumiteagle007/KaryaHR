"""Platform HTTP endpoints: platform-owner workspace signup, plans, and consent-based Support Access."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.client_ip import extract_client_ip
from src.core.database import TenantContext, get_platform_db
from src.core.rate_limit import enforce_rate_limit
from src.core.redis import AuthVersionStore, get_auth_store
from src.identity.dependencies import get_current_context, get_tenant_db, require_permission
from src.platform.console_router import PlatformAdminContext, get_platform_admin_context
from src.platform.schemas import (
    PlanSummary,
    SupportAccessAssumeResponse,
    SupportAccessGrantCreateRequest,
    SupportAccessGrantResponse,
    TenantSignupRequest,
    TenantSignupResponse,
)
from src.platform.service import (
    assume_support_grant,
    create_support_grant,
    list_plans,
    list_support_grants,
    revoke_support_grant,
    signup_tenant,
)
from src.platform.takeout import export_tenant_data_takeout_zip

router = APIRouter(tags=["Platform & Support Access"])


@router.get("/platform/plans", response_model=list[PlanSummary])
async def get_plans(session: AsyncSession = Depends(get_platform_db, scope="function")) -> list[PlanSummary]:
    return await list_plans(session)


@router.post("/platform/signup", response_model=TenantSignupResponse, status_code=201)
async def tenant_signup(
    payload: TenantSignupRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> TenantSignupResponse:
    _ = ctx
    client_ip = extract_client_ip(request)
    await enforce_rate_limit(
        auth_store,
        scope="signup",
        identifier=client_ip,
        limit=5,
        ttl_seconds=3600,
        message="Too many signup attempts. Please wait before trying again.",
    )
    return await signup_tenant(
        session=session,
        auth_store=auth_store,
        payload=payload,
        ip_address=client_ip,
    )


@router.get("/support-access", response_model=list[SupportAccessGrantResponse])
async def get_support_access_grants(
    ctx: TenantContext = Depends(require_permission("support_access.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[SupportAccessGrantResponse]:
    return await list_support_grants(session=session, ctx=ctx)


@router.post("/support-access", response_model=SupportAccessGrantResponse, status_code=201)
async def grant_support_access(
    payload: SupportAccessGrantCreateRequest,
    request: Request,
    ctx: TenantContext = Depends(require_permission("support_access.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> SupportAccessGrantResponse:
    client_ip = request.client.host if request.client else None
    return await create_support_grant(
        session=session,
        ctx=ctx,
        payload=payload,
        ip_address=client_ip,
    )


@router.delete("/support-access/{grant_id}", response_model=SupportAccessGrantResponse)
async def delete_support_access(
    grant_id: uuid.UUID,
    request: Request,
    ctx: TenantContext = Depends(require_permission("support_access.delete")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> SupportAccessGrantResponse:
    client_ip = request.client.host if request.client else None
    return await revoke_support_grant(
        session=session,
        ctx=ctx,
        grant_id=grant_id,
        ip_address=client_ip,
    )


@router.post("/support-access/{grant_id}/assume", response_model=SupportAccessAssumeResponse)
async def assume_support_access(
    grant_id: uuid.UUID,
    request: Request,
    ctx: TenantContext = Depends(get_current_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
) -> SupportAccessAssumeResponse:
    client_ip = request.client.host if request.client else None
    return await assume_support_grant(
        session=session,
        actor_identity_id=ctx.identity_id,
        grant_id=grant_id,
        ip_address=client_ip,
    )


@router.get("/platform/takeout.zip")
async def download_tenant_data_takeout(
    ctx: TenantContext = Depends(require_permission("billing.export")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> Response:
    zip_bytes, filename = await export_tenant_data_takeout_zip(session, ctx)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
