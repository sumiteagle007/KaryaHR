"""Auth, MFA, workspace switching, and session HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Cookie, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.client_ip import extract_client_ip
from src.core.config import settings
from src.core.database import TenantContext, get_platform_db
from src.core.exceptions import UnauthorizedError
from src.core.redis import AuthVersionStore, get_auth_store
from src.identity.dependencies import (
    get_current_context,
    get_optional_current_context,
    get_tenant_db,
)
from src.identity.schemas import (
    AuthMeResponse,
    AuthTokenResponse,
    ChangePasswordRequest,
    ChangeTemporaryPasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    MfaConfirmSetupRequest,
    MfaSetupRequest,
    MfaSetupResponse,
    MfaVerifyRequest,
    ResetPasswordRequest,
    SwitchRoleRequest,
    SwitchTenantRequest,
)
from src.identity.service import (
    assert_current_mfa_challenge,
    build_auth_me,
    change_signed_in_password,
    change_temporary_password,
    confirm_mfa_setup,
    login_with_password,
    refresh_session,
    request_password_reset,
    reset_password_with_token,
    setup_mfa_for_identity,
    switch_account_role,
    switch_tenant_workspace,
    verify_mfa_challenge,
)

router = APIRouter(prefix="/auth", tags=["Authentication & Identity"])
_bearer_scheme = HTTPBearer(auto_error=False)

_REFRESH_COOKIE_NAME = "karyahr_refresh_token"


def _set_refresh_cookie(response: Response, refresh_token: str | None) -> None:
    if refresh_token is None:
        return
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=settings.use_secure_cookies,
        samesite="lax",
        max_age=settings.refresh_token_ttl_days * 86400,
        path="/api/v1/auth",
    )


def _extract_client_ip(request: Request) -> str:
    return extract_client_ip(request)


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    token_res, refresh_token = await login_with_password(
        session=session,
        auth_store=auth_store,
        email=payload.email,
        password=payload.password,
        tenant_slug=payload.tenant_slug,
        role_code=payload.role_code,
        client_ip=_extract_client_ip(request),
    )
    _set_refresh_cookie(response, refresh_token)
    return token_res


@router.post("/mfa/verify", response_model=AuthTokenResponse)
async def mfa_verify(
    payload: MfaVerifyRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    token_res, refresh_token = await verify_mfa_challenge(
        session=session,
        auth_store=auth_store,
        challenge_token=payload.mfa_challenge_token,
        code=payload.code,
        client_ip=_extract_client_ip(request),
    )
    _set_refresh_cookie(response, refresh_token)
    return token_res


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> ForgotPasswordResponse:
    return await request_password_reset(
        session=session,
        auth_store=auth_store,
        email=payload.email,
        client_ip=_extract_client_ip(request),
    )


@router.post("/change-temporary-password")
async def change_required_password(
    payload: ChangeTemporaryPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> dict[str, str]:
    return await change_temporary_password(
        session=session,
        auth_store=auth_store,
        email=payload.email,
        current_password=payload.current_password,
        new_password=payload.new_password,
        client_ip=_extract_client_ip(request),
    )


@router.post("/change-password", response_model=AuthTokenResponse)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing authentication credentials.")
    token_res, refresh_token = await change_signed_in_password(
        session=session,
        auth_store=auth_store,
        access_token=credentials.credentials,
        current_password=payload.current_password,
        new_password=payload.new_password,
        client_ip=_extract_client_ip(request),
    )
    _set_refresh_cookie(response, refresh_token)
    return token_res


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> dict[str, str]:
    return await reset_password_with_token(
        session=session,
        auth_store=auth_store,
        email=payload.email,
        reset_token=payload.reset_token,
        new_password=payload.new_password,
        client_ip=_extract_client_ip(request),
    )


@router.post("/mfa/setup", response_model=MfaSetupResponse)
async def mfa_setup(
    payload: MfaSetupRequest | None = None,
    mfa_challenge_token: str | None = None,
    ctx: TenantContext | None = Depends(get_optional_current_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> MfaSetupResponse:
    if ctx is not None:
        identity_id = ctx.identity_id
    elif mfa_challenge_token:
        identity_id = await assert_current_mfa_challenge(auth_store, mfa_challenge_token)
    else:
        raise UnauthorizedError("Authentication required to configure MFA.")
    return await setup_mfa_for_identity(
        session,
        identity_id,
        auth_store,
        current_code=payload.current_code if payload else None,
    )


@router.post("/mfa/confirm")
async def mfa_confirm(
    payload: MfaConfirmSetupRequest,
    request: Request,
    mfa_challenge_token: str | None = None,
    ctx: TenantContext | None = Depends(get_optional_current_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> dict[str, str]:
    if ctx is not None:
        identity_id = ctx.identity_id
    elif mfa_challenge_token:
        identity_id = await assert_current_mfa_challenge(auth_store, mfa_challenge_token)
    else:
        raise UnauthorizedError("Authentication required.")
    await confirm_mfa_setup(
        session,
        identity_id,
        payload.code,
        auth_store,
        client_ip=_extract_client_ip(request),
    )
    return {"status": "mfa_enabled"}


@router.post("/switch-tenant", response_model=AuthTokenResponse)
async def switch_tenant(
    payload: SwitchTenantRequest,
    response: Response,
    ctx: TenantContext = Depends(get_current_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    token_res, refresh_token = await switch_tenant_workspace(
        session=session,
        auth_store=auth_store,
        identity_id=ctx.identity_id,
        target_tenant_id=payload.tenant_id,
    )
    _set_refresh_cookie(response, refresh_token)
    return token_res


@router.post("/switch-role", response_model=AuthTokenResponse)
async def switch_role(
    payload: SwitchRoleRequest,
    response: Response,
    ctx: TenantContext = Depends(get_current_context),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    token_res, refresh_token = await switch_account_role(
        session=session,
        auth_store=auth_store,
        identity_id=ctx.identity_id,
        tenant_id=ctx.tenant_id,
        role_code=payload.role_code,
    )
    _set_refresh_cookie(response, refresh_token)
    return token_res


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh(
    response: Response,
    karyahr_refresh_token: str | None = Cookie(default=None),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> AuthTokenResponse:
    if not karyahr_refresh_token:
        raise UnauthorizedError("No refresh cookie present.")
    token_res, new_refresh = await refresh_session(
        session=session,
        auth_store=auth_store,
        refresh_token=karyahr_refresh_token,
    )
    _set_refresh_cookie(response, new_refresh)
    return token_res


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    karyahr_refresh_token: str | None = Cookie(default=None),
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> dict[str, str]:
    from src.identity.service import revoke_session_on_logout

    access_token = None
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        access_token = auth_header.split(" ", 1)[1].strip()
    await revoke_session_on_logout(
        session=session,
        auth_store=auth_store,
        refresh_token=karyahr_refresh_token,
        access_token=access_token,
        client_ip=_extract_client_ip(request),
    )
    response.delete_cookie(
        key=_REFRESH_COOKIE_NAME,
        path="/api/v1/auth",
        secure=settings.use_secure_cookies,
        httponly=True,
        samesite="lax",
    )
    return {"status": "logged_out"}


@router.get("/me", response_model=AuthMeResponse)
async def me(
    ctx: TenantContext = Depends(get_current_context),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> AuthMeResponse:
    return await build_auth_me(tenant_session=session, ctx=ctx)
