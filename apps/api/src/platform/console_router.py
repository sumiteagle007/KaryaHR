"""Platform Console HTTP endpoints. Separate from any customer workspace."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import (
    activate_auth_bootstrap,
    activate_identity_rls,
    get_platform_console_db,
    get_session_factory,
)
from src.core.exceptions import ForbiddenError, UnauthorizedError
from src.core.redis import AuthVersionStore, get_auth_store
from src.core.security import decode_token
from src.identity.models import Identity
from src.platform.console_schemas import (
    PlatformActivityItem,
    PlatformDeleteRequest,
    PlatformDeletionResponse,
    PlatformLockRequest,
    PlatformOverviewResponse,
    PlatformPasswordResetResponse,
    PlatformPersonSummary,
    PlatformRoleChangeRequest,
    PlatformSessionResponse,
    PlatformWorkspaceDetail,
    PlatformWorkspaceSummary,
)
from src.platform.console_service import (
    build_console_overview,
    build_platform_session,
    cancel_workspace_deletion,
    change_membership_roles,
    complete_workspace_deletion,
    disable_employee_login,
    disable_person_access,
    disable_workspace,
    enable_person_access,
    enable_workspace,
    export_workspace_for_console,
    get_workspace_detail,
    list_console_activity,
    list_console_workspaces,
    request_console_password_reset,
    schedule_workspace_deletion,
)
from src.platform.locks import LOCK_SCOPE_EMPLOYEE, LOCK_SCOPE_OWNER

router = APIRouter(prefix="/platform/console", tags=["Platform Console"])
_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class PlatformAdminContext:
    identity_id: uuid.UUID
    auth_version: int


def _client_ip(request: Request) -> str | None:
    from src.core.client_ip import extract_client_ip

    ip = extract_client_ip(request)
    return None if ip == "unknown" else ip


async def get_platform_admin_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformAdminContext:
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing authentication credentials.")
    payload = decode_token(credentials.credentials, expected_type="platform_access")
    identity_id = uuid.UUID(str(payload["sub"]))
    token_av = int(payload["av"])
    try:
        current_av = await auth_store.get_platform_auth_version(identity_id)
        denied = await auth_store.is_access_jti_denied(str(payload.get("jti") or ""))
    except Exception as exc:
        raise UnauthorizedError(
            "Session store unavailable. Please sign in again.",
            code="SESSION_STORE_UNAVAILABLE",
        ) from exc
    if denied or (current_av is not None and current_av != token_av):
        raise UnauthorizedError(
            "Your session permissions were updated or revoked. Please sign in again.",
            code="SESSION_REVOKED",
        )
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            await activate_auth_bootstrap(session)
            await activate_identity_rls(session, identity_id=identity_id)
            identity = (
                await session.execute(select(Identity).where(Identity.id == identity_id))
            ).scalar_one_or_none()
            if identity is None or identity.status != "active" or not identity.is_platform_admin:
                raise ForbiddenError(
                    "Only a Platform Owner may open the Platform Console.",
                    code="PLATFORM_ADMIN_REQUIRED",
                )
            if not identity.mfa_enabled:
                raise ForbiddenError(
                    "Platform Owner must use MFA before opening the Platform Console.",
                    code="MFA_REQUIRED_FOR_PLATFORM_CONSOLE",
                )
            return PlatformAdminContext(identity_id=identity.id, auth_version=token_av)


@router.get("/session", response_model=PlatformSessionResponse)
async def platform_session(
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformSessionResponse:
    return await build_platform_session(session, ctx.identity_id)


@router.get("/overview", response_model=PlatformOverviewResponse)
async def platform_overview(
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformOverviewResponse:
    _ = ctx
    return await build_console_overview(session)


@router.get("/workspaces", response_model=list[PlatformWorkspaceSummary])
async def platform_workspaces(
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> list[PlatformWorkspaceSummary]:
    _ = ctx
    return await list_console_workspaces(session)


@router.get("/workspaces/{tenant_id}", response_model=PlatformWorkspaceDetail)
async def platform_workspace_detail(
    tenant_id: uuid.UUID,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformWorkspaceDetail:
    _ = ctx
    return await get_workspace_detail(session, tenant_id)


@router.get("/activity", response_model=list[PlatformActivityItem])
async def platform_activity(
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> list[PlatformActivityItem]:
    _ = ctx
    return await list_console_activity(session)


@router.post("/workspaces/{tenant_id}/disable", response_model=PlatformWorkspaceSummary)
async def platform_disable_workspace(
    tenant_id: uuid.UUID,
    payload: PlatformLockRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformWorkspaceSummary:
    return await disable_workspace(
        session,
        tenant_id=tenant_id,
        actor_identity_id=ctx.identity_id,
        reason=payload.reason,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post("/workspaces/{tenant_id}/enable", response_model=PlatformWorkspaceSummary)
async def platform_enable_workspace(
    tenant_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformWorkspaceSummary:
    return await enable_workspace(
        session,
        tenant_id=tenant_id,
        actor_identity_id=ctx.identity_id,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post(
    "/workspaces/{tenant_id}/owners/{membership_id}/disable",
    response_model=PlatformPersonSummary,
)
async def platform_disable_owner(
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: PlatformLockRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformPersonSummary:
    return await disable_person_access(
        session,
        tenant_id=tenant_id,
        membership_id=membership_id,
        lock_scope=LOCK_SCOPE_OWNER,
        actor_identity_id=ctx.identity_id,
        reason=payload.reason,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post(
    "/workspaces/{tenant_id}/owners/{membership_id}/enable",
    response_model=PlatformPersonSummary,
)
async def platform_enable_owner(
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformPersonSummary:
    return await enable_person_access(
        session,
        tenant_id=tenant_id,
        membership_id=membership_id,
        lock_scope=LOCK_SCOPE_OWNER,
        actor_identity_id=ctx.identity_id,
        ip_address=_client_ip(request),
    )


@router.post(
    "/workspaces/{tenant_id}/employees/{employee_id}/disable",
    response_model=PlatformPersonSummary,
)
async def platform_disable_employee(
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    payload: PlatformLockRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformPersonSummary:
    return await disable_employee_login(
        session,
        tenant_id=tenant_id,
        employee_id=employee_id,
        actor_identity_id=ctx.identity_id,
        reason=payload.reason,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post(
    "/workspaces/{tenant_id}/employees/{employee_id}/enable",
    response_model=PlatformPersonSummary,
)
async def platform_enable_employee(
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformPersonSummary:
    detail = await get_workspace_detail(session, tenant_id)
    person = next((p for p in detail.people if p.employee_id == employee_id), None)
    if person is None or person.membership_id is None:
        from src.core.exceptions import NotFoundError, ValidationError
        from src.platform.console_service import NO_LOGIN_MESSAGE

        if person is not None and person.membership_id is None:
            raise ValidationError(NO_LOGIN_MESSAGE, code="EMPLOYEE_HAS_NO_LOGIN")
        raise NotFoundError("Employee not found.")
    return await enable_person_access(
        session,
        tenant_id=tenant_id,
        membership_id=person.membership_id,
        lock_scope=LOCK_SCOPE_EMPLOYEE,
        actor_identity_id=ctx.identity_id,
        ip_address=_client_ip(request),
    )


@router.post(
    "/identities/{identity_id}/password-reset",
    response_model=PlatformPasswordResetResponse,
)
async def platform_password_reset(
    identity_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformPasswordResetResponse:
    return await request_console_password_reset(
        session,
        identity_id=identity_id,
        actor_identity_id=ctx.identity_id,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post(
    "/workspaces/{tenant_id}/memberships/{membership_id}/roles",
    response_model=PlatformPersonSummary,
)
async def platform_change_roles(
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: PlatformRoleChangeRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformPersonSummary:
    return await change_membership_roles(
        session,
        tenant_id=tenant_id,
        membership_id=membership_id,
        role_codes=payload.role_codes,
        actor_identity_id=ctx.identity_id,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.get("/workspaces/{tenant_id}/export.zip")
async def platform_export_workspace(
    tenant_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> Response:
    zip_bytes, filename = await export_workspace_for_console(
        session,
        tenant_id=tenant_id,
        actor_identity_id=ctx.identity_id,
        ip_address=_client_ip(request),
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/workspaces/{tenant_id}/delete", response_model=PlatformDeletionResponse)
async def platform_schedule_delete(
    tenant_id: uuid.UUID,
    payload: PlatformDeleteRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> PlatformDeletionResponse:
    return await schedule_workspace_deletion(
        session,
        tenant_id=tenant_id,
        confirmation_slug=payload.confirmation_slug,
        actor_identity_id=ctx.identity_id,
        auth_store=auth_store,
        ip_address=_client_ip(request),
    )


@router.post("/workspaces/{tenant_id}/delete/cancel", response_model=PlatformDeletionResponse)
async def platform_cancel_delete(
    tenant_id: uuid.UUID,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformDeletionResponse:
    return await cancel_workspace_deletion(
        session,
        tenant_id=tenant_id,
        actor_identity_id=ctx.identity_id,
        ip_address=_client_ip(request),
    )


@router.post("/workspaces/{tenant_id}/delete/complete", response_model=PlatformDeletionResponse)
async def platform_complete_delete(
    tenant_id: uuid.UUID,
    payload: PlatformDeleteRequest,
    request: Request,
    ctx: PlatformAdminContext = Depends(get_platform_admin_context),
    session: AsyncSession = Depends(get_platform_console_db, scope="function"),
) -> PlatformDeletionResponse:
    return await complete_workspace_deletion(
        session,
        tenant_id=tenant_id,
        confirmation_slug=payload.confirmation_slug,
        actor_identity_id=ctx.identity_id,
        ip_address=_client_ip(request),
    )
