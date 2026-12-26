"""Authentication, workspace switching, MFA, and session service logic."""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import InvalidToken
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.database import (
    TenantContext,
    activate_auth_bootstrap,
    activate_identity_rls,
    activate_tenant_rls,
)
from src.core.exceptions import ForbiddenError, RateLimitError, UnauthorizedError, ValidationError
from src.core.passwords import assert_new_password_policy
from src.core.redis import AuthVersionStore
from src.core.security import (
    create_access_token,
    create_mfa_challenge_token,
    create_platform_access_token,
    create_platform_refresh_token,
    create_refresh_token,
    decode_token,
    decrypt_secret,
    encrypt_secret,
    generate_mfa_secret,
    get_totp_uri,
    hash_password,
    matching_totp_timestep,
    verify_password,
)
from src.identity.models import AuditLog, Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.schemas import (
    AccountChoice,
    AuthMeResponse,
    AuthTokenResponse,
    ForgotPasswordResponse,
    MfaSetupResponse,
    SetupChecklistItem,
    WorkspaceSummary,
)
from src.notifications.mailer import send_transactional_email
from src.notifications.models import Notification
from src.platform.locks import (
    ACCESS_TEMPORARILY_DISABLED,
    membership_access_blocked,
    workspace_is_retired,
)
from src.platform.models import Tenant

logger = logging.getLogger(__name__)

AUTH_MAX_FAILED_ATTEMPTS = 5
AUTH_LOCKOUT_WINDOW_SECONDS = 300
MFA_PENDING_TTL_SECONDS = 600
EMAIL_LOCKOUT_AFTER = 8

ACCOUNT_ROLE_ORDER = (
    "company_owner",
    "company_admin",
    "hr_head",
    "hr_executive",
    "payroll_admin",
    "finance_manager",
    "dept_head",
    "reporting_manager",
    "team_leader",
    "employee",
)
ACCOUNT_LABELS = {
    "company_owner": "Owner",
    "company_admin": "Admin",
    "hr_head": "HR Head",
    "hr_executive": "HR Executive",
    "payroll_admin": "Payroll Admin",
    "finance_manager": "Finance Manager",
    "dept_head": "Department Head",
    "reporting_manager": "Manager",
    "team_leader": "Team Lead",
    "employee": "Employee",
}


def selectable_account_roles(role_codes: list[str]) -> list[str]:
    """Return the sign-in accounts for a membership. Elevated roles are separate accounts."""
    present = {code.strip().lower() for code in role_codes if code and code.strip()}
    elevated = [code for code in ACCOUNT_ROLE_ORDER if code != "employee" and code in present]
    for code in sorted(present):
        if code != "employee" and code not in elevated:
            elevated.append(code)
    if elevated:
        return elevated
    if "employee" in present:
        return ["employee"]
    return sorted(present)


def account_choices(role_codes: list[str]) -> list[AccountChoice]:
    return [
        AccountChoice(
            role_code=code,
            label=ACCOUNT_LABELS.get(code, code.replace("_", " ").title()),
        )
        for code in selectable_account_roles(role_codes)
    ]


def resolve_requested_role(role_codes: list[str], requested: str | None) -> str | None:
    """Return the chosen account, or None when the caller must pick among several."""
    accounts = selectable_account_roles(role_codes)
    if requested:
        wanted = requested.strip().lower()
        if wanted not in accounts:
            raise ForbiddenError("You do not have access to that account.", code="ACCOUNT_NOT_FOUND")
        return wanted
    if len(accounts) > 1:
        return None
    if len(accounts) == 1:
        return accounts[0]
    return None


async def _load_workspaces_for_identity(
    session: AsyncSession, identity_id: uuid.UUID
) -> list[WorkspaceSummary]:
    """Query tenant memberships & role metadata (platform login context)."""
    await activate_identity_rls(session, identity_id=identity_id)
    stmt = (
        select(TenantMembership, Tenant)
        .join(Tenant, Tenant.id == TenantMembership.tenant_id)
        .where(
            TenantMembership.identity_id == identity_id,
            TenantMembership.status == "active",
            TenantMembership.deleted_at.is_(None),
            Tenant.deleted_at.is_(None),
        )
    )
    rows = (await session.execute(stmt)).all()
    summaries: list[WorkspaceSummary] = []
    for membership, tenant in rows:
        if await workspace_is_retired(session, tenant.id):
            continue
        if await membership_access_blocked(
            session, tenant_id=tenant.id, membership_id=membership.id
        ):
            continue
        await activate_tenant_rls(session, tenant_id=tenant.id)
        role_stmt = (
            select(Role)
            .join(
                UserRoleAssignment,
                (UserRoleAssignment.role_id == Role.id)
                & (UserRoleAssignment.tenant_id == Role.tenant_id),
            )
            .where(
                UserRoleAssignment.tenant_id == tenant.id,
                UserRoleAssignment.membership_id == membership.id,
                UserRoleAssignment.deleted_at.is_(None),
            )
        )
        roles = (await session.execute(role_stmt)).scalars().all()
        summaries.append(
            WorkspaceSummary(
                tenant_id=tenant.id,
                tenant_slug=tenant.slug,
                tenant_name=tenant.name,
                membership_id=membership.id,
                role_codes=[r.code for r in roles],
                requires_mfa=any(r.requires_mfa for r in roles),
            )
        )
    return summaries


async def _membership_id_for_identity_tenant(
    session: AsyncSession, identity_id: uuid.UUID, tenant_id: uuid.UUID
) -> uuid.UUID | None:
    await activate_identity_rls(session, identity_id=identity_id)
    membership = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.identity_id == identity_id,
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    return membership.id if membership else None


def workspace_matches_request(*, tenant_slug: str, tenant_name: str, requested: str) -> bool:
    """Match a login workspace field against slug or display name."""
    needle = requested.strip().casefold()
    if not needle:
        return False
    return tenant_slug.casefold() == needle or tenant_name.casefold() == needle


async def _find_tenant_for_login(session: AsyncSession, requested: str) -> Tenant | None:
    needle = requested.strip()
    if not needle:
        return None
    by_slug = (
        await session.execute(
            select(Tenant).where(Tenant.slug == needle, Tenant.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if by_slug is not None:
        return by_slug
    rows = (
        await session.execute(
            select(Tenant).where(
                func.lower(Tenant.name) == needle.lower(),
                Tenant.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    if len(rows) == 1:
        return rows[0]
    return None


async def _requested_workspace_is_locked(
    session: AsyncSession, identity_id: uuid.UUID, tenant_slug: str
) -> bool:
    tenant = await _find_tenant_for_login(session, tenant_slug)
    if tenant is None:
        return False
    membership_id = await _membership_id_for_identity_tenant(session, identity_id, tenant.id)
    if membership_id is None:
        return False
    return await membership_access_blocked(
        session, tenant_id=tenant.id, membership_id=membership_id
    )


async def _identity_has_locked_workspace(session: AsyncSession, identity_id: uuid.UUID) -> bool:
    await activate_identity_rls(session, identity_id=identity_id)
    rows = (
        await session.execute(
            select(TenantMembership, Tenant)
            .join(Tenant, Tenant.id == TenantMembership.tenant_id)
            .where(
                TenantMembership.identity_id == identity_id,
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).all()
    for membership, tenant in rows:
        if await membership_access_blocked(
            session, tenant_id=tenant.id, membership_id=membership.id
        ):
            return True
    return False


async def _issue_platform_tokens(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    identity: Identity,
) -> tuple[AuthTokenResponse, str]:
    auth_version = 1
    current = await auth_store.get_platform_auth_version(identity.id)
    if current is not None:
        auth_version = current
    await auth_store.set_platform_auth_version(identity.id, auth_version)
    refresh_jti = str(uuid.uuid4())
    await auth_store.store_refresh_jti(
        refresh_jti,
        identity.id,
        ttl_seconds=settings.refresh_token_ttl_days * 86400,
        identity_id=identity.id,
    )
    identity.last_login_at = datetime.now(UTC)
    access_token = create_platform_access_token(
        identity_id=identity.id,
        auth_version=auth_version,
    )
    refresh_token = create_platform_refresh_token(
        identity_id=identity.id,
        auth_version=auth_version,
        jti=refresh_jti,
    )
    _ = session
    return (
        AuthTokenResponse(
            status="authenticated",
            access_token=access_token,
            expires_in_seconds=settings.access_token_ttl_minutes * 60,
            session_scope="platform",
            is_platform_admin=True,
        ),
        refresh_token,
    )


async def _refresh_platform_session(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    refresh_token: str,
) -> tuple[AuthTokenResponse, str]:
    payload = decode_token(refresh_token, expected_type="platform_refresh")
    old_jti = str(payload["jti"])
    identity_id = uuid.UUID(str(payload["sub"]))
    token_av = int(payload["av"])
    if not await auth_store.is_refresh_jti_active(old_jti):
        reused_identity = await auth_store.reused_refresh_identity(old_jti)
        if reused_identity is not None:
            await auth_store.revoke_all_refresh_jtis(reused_identity)
        raise UnauthorizedError("Refresh session expired or revoked.", code="REFRESH_REVOKED")
    await auth_store.revoke_refresh_jti(old_jti, identity_id=identity_id)
    identity = (await session.execute(select(Identity).where(Identity.id == identity_id))).scalar_one_or_none()
    if identity is None or identity.status != "active" or not identity.is_platform_admin:
        raise UnauthorizedError("Refresh session expired or revoked.", code="REFRESH_REVOKED")
    if not identity.mfa_enabled:
        raise ForbiddenError(
            "Platform Owner must use MFA before opening the Platform Console.",
            code="MFA_REQUIRED_FOR_PLATFORM_CONSOLE",
        )
    current_av = await auth_store.get_platform_auth_version(identity.id)
    if current_av is not None and current_av != token_av:
        raise UnauthorizedError("Refresh session expired or revoked.", code="REFRESH_REVOKED")
    return await _issue_platform_tokens(session=session, auth_store=auth_store, identity=identity)


async def _issue_tokens_for_workspace(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    identity: Identity,
    workspace: WorkspaceSummary,
    active_role: str | None = None,
) -> tuple[AuthTokenResponse, str]:
    await activate_tenant_rls(session, tenant_id=workspace.tenant_id)
    membership = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.id == workspace.membership_id,
                TenantMembership.tenant_id == workspace.tenant_id,
            )
        )
    ).scalar_one()

    await auth_store.set_auth_version(workspace.tenant_id, identity.id, membership.auth_version)
    refresh_jti = str(uuid.uuid4())
    refresh_ttl = settings.refresh_token_ttl_days * 86400
    if workspace.requires_mfa:
        refresh_ttl = min(refresh_ttl, settings.privileged_refresh_token_ttl_hours * 3600)
    await auth_store.store_refresh_jti(
        refresh_jti,
        membership.id,
        ttl_seconds=refresh_ttl,
        identity_id=identity.id,
    )

    access_token = create_access_token(
        identity_id=identity.id,
        tenant_id=workspace.tenant_id,
        membership_id=membership.id,
        auth_version=membership.auth_version,
        active_role=active_role,
    )
    refresh_token = create_refresh_token(
        identity_id=identity.id,
        tenant_id=workspace.tenant_id,
        membership_id=membership.id,
        auth_version=membership.auth_version,
        jti=refresh_jti,
        active_role=active_role,
    )
    identity.last_login_at = datetime.now(UTC)

    return (
        AuthTokenResponse(
            status="authenticated",
            access_token=access_token,
            expires_in_seconds=settings.access_token_ttl_minutes * 60,
            workspaces=[workspace],
        ),
        refresh_token,
    )


async def login_with_password(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    email: str,
    password: str,
    tenant_slug: str | None,
    role_code: str | None = None,
    client_ip: str = "unknown",
) -> tuple[AuthTokenResponse, str | None]:
    """Authenticate against global identities, enforce brute-force 429 & MFA, and return workspace/JWT."""
    await activate_auth_bootstrap(session)
    normalized = email.strip().lower()
    rl_bucket = f"{client_ip}:{normalized}"
    if (
        await auth_store.get_failed_attempts("login", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS
        or await auth_store.get_failed_attempts("login_email", normalized) >= EMAIL_LOCKOUT_AFTER
    ):
        raise RateLimitError(
            "Too many failed sign-in attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )

    identity = (
        await session.execute(
            select(Identity).where(Identity.email == normalized, Identity.deleted_at.is_(None))
        )
    ).scalar_one_or_none()

    if identity is None or identity.status != "active" or not verify_password(password, identity.password_hash):
        await auth_store.record_failed_attempt(
            "login", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        await auth_store.record_failed_attempt(
            "login_email", normalized, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        if identity is not None:
            await _audit_auth_event(
                session,
                identity_id=identity.id,
                action="auth.login.failed",
                client_ip=client_ip,
            )
        raise UnauthorizedError("Invalid email or password.", code="INVALID_CREDENTIALS")

    await auth_store.clear_failed_attempts("login", rl_bucket)
    await auth_store.clear_failed_attempts("login_email", normalized)
    await _audit_auth_event(
        session,
        identity_id=identity.id,
        action="auth.login.succeeded",
        client_ip=client_ip,
    )

    if getattr(identity, "must_change_password", False):
        return (
            AuthTokenResponse(
                status="password_change_required",
                session_scope="platform" if identity.is_platform_admin else "workspace",
                is_platform_admin=bool(identity.is_platform_admin),
            ),
            None,
        )

    if identity.is_platform_admin:
        challenge = await _issue_bound_mfa_challenge(
            auth_store, identity_id=identity.id, tenant_id=None
        )
        if not identity.mfa_enabled or not identity.mfa_secret_enc:
            await auth_store.clear_mfa_pending_secret(identity.id)
            return (
                AuthTokenResponse(
                    status="mfa_enrollment_required",
                    mfa_challenge_token=challenge,
                    session_scope="platform",
                    is_platform_admin=True,
                ),
                None,
            )
        return (
            AuthTokenResponse(
                status="mfa_required",
                mfa_challenge_token=challenge,
                session_scope="platform",
                is_platform_admin=True,
            ),
            None,
        )

    workspaces = await _load_workspaces_for_identity(session, identity.id)
    if tenant_slug:
        locked = await _requested_workspace_is_locked(session, identity.id, tenant_slug)
        if locked:
            raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code="ACCESS_TEMPORARILY_DISABLED")
    if not workspaces:
        if await _identity_has_locked_workspace(session, identity.id):
            raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code="ACCESS_TEMPORARILY_DISABLED")
        raise ForbiddenError("No active company workspace found for this account.", code="NO_WORKSPACE")

    selected: WorkspaceSummary | None = None
    if tenant_slug:
        matches = [
            workspace
            for workspace in workspaces
            if workspace_matches_request(
                tenant_slug=workspace.tenant_slug,
                tenant_name=workspace.tenant_name,
                requested=tenant_slug,
            )
        ]
        if len(matches) == 1:
            selected = matches[0]
        elif len(matches) > 1:
            raise ForbiddenError(
                "More than one workspace matches that name. Enter the workspace slug.",
                code="WORKSPACE_AMBIGUOUS",
            )
        else:
            raise ForbiddenError("You do not belong to the requested workspace.", code="WORKSPACE_NOT_FOUND")
    elif len(workspaces) == 1:
        selected = workspaces[0]

    if selected is None:
        # Multi-tenant user picks a workspace; issue challenge token to complete switch cleanly
        challenge = await _issue_bound_mfa_challenge(
            auth_store, identity_id=identity.id, tenant_id=None
        )
        return (
            AuthTokenResponse(
                status="select_workspace",
                mfa_challenge_token=challenge,
                workspaces=workspaces,
            ),
            None,
        )

    active_role = resolve_requested_role(selected.role_codes, role_code)
    if active_role is None and len(selectable_account_roles(selected.role_codes)) > 1:
        return (
            AuthTokenResponse(
                status="select_role",
                workspaces=[selected],
                accounts=account_choices(selected.role_codes),
            ),
            None,
        )

    mfa_required = identity.mfa_enabled or selected.requires_mfa
    if mfa_required:
        challenge = await _issue_bound_mfa_challenge(
            auth_store,
            identity_id=identity.id,
            tenant_id=selected.tenant_id,
            active_role=active_role,
        )
        if not identity.mfa_enabled or not identity.mfa_secret_enc:
            # A new password sign-in restarts enrollment so a leftover setup cannot lock the account.
            await auth_store.clear_mfa_pending_secret(identity.id)
            return (
                AuthTokenResponse(
                    status="mfa_enrollment_required",
                    mfa_challenge_token=challenge,
                    workspaces=[selected],
                ),
                None,
            )
        return (
            AuthTokenResponse(
                status="mfa_required",
                mfa_challenge_token=challenge,
                workspaces=[selected],
            ),
            None,
        )

    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role,
    )


async def verify_mfa_challenge(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    challenge_token: str,
    code: str,
    client_ip: str = "unknown",
) -> tuple[AuthTokenResponse, str | None]:
    await activate_auth_bootstrap(session)
    identity_id = await assert_current_mfa_challenge(auth_store, challenge_token)
    payload = decode_token(challenge_token, expected_type="mfa_challenge")
    rl_bucket = f"{client_ip}:{identity_id}"
    if await auth_store.get_failed_attempts("mfa", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS:
        raise RateLimitError(
            "Too many invalid authenticator attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )

    tid_raw = payload.get("tid")
    if not tid_raw:
        identity = (
            await session.execute(select(Identity).where(Identity.id == identity_id))
        ).scalar_one_or_none()
        if identity is None or not identity.is_platform_admin:
            raise UnauthorizedError("Workspace selection is required before MFA verification.")
        if not identity.mfa_secret_enc:
            raise UnauthorizedError("MFA is not configured for this account.")
        secret = decrypt_secret(identity.mfa_secret_enc)
        if not await _accept_totp(auth_store, identity.id, secret, code):
            await auth_store.record_failed_attempt(
                "mfa", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
            )
            await _audit_auth_event(
                session, identity_id=identity.id, action="auth.mfa.failed", client_ip=client_ip
            )
            raise UnauthorizedError("Invalid 6-digit authentication code.", code="INVALID_MFA_CODE")
        await auth_store.clear_failed_attempts("mfa", rl_bucket)
        await auth_store.clear_mfa_challenge_jti(identity_id)
        return await _issue_platform_tokens(session=session, auth_store=auth_store, identity=identity)
    tenant_id = uuid.UUID(str(tid_raw))

    identity = (
        await session.execute(select(Identity).where(Identity.id == identity_id))
    ).scalar_one_or_none()
    if identity is None or not identity.mfa_secret_enc:
        raise UnauthorizedError("MFA is not configured for this account.")

    secret = decrypt_secret(identity.mfa_secret_enc)
    if not await _accept_totp(auth_store, identity.id, secret, code):
        await auth_store.record_failed_attempt(
            "mfa", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        await _audit_auth_event(
            session, identity_id=identity.id, action="auth.mfa.failed", client_ip=client_ip
        )
        raise UnauthorizedError("Invalid 6-digit authentication code.", code="INVALID_MFA_CODE")

    await auth_store.clear_failed_attempts("mfa", rl_bucket)
    await auth_store.clear_mfa_challenge_jti(identity_id)

    workspaces = await _load_workspaces_for_identity(session, identity.id)
    selected = next((w for w in workspaces if w.tenant_id == tenant_id), None)
    if selected is None:
        membership_id = await _membership_id_for_identity_tenant(session, identity.id, tenant_id)
        if membership_id is not None and await membership_access_blocked(
            session, tenant_id=tenant_id, membership_id=membership_id
        ):
            raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code="ACCESS_TEMPORARILY_DISABLED")
        raise ForbiddenError("Workspace membership is no longer active.")

    role_raw = payload.get("role")
    active_role = resolve_requested_role(
        selected.role_codes,
        str(role_raw) if role_raw else None,
    )
    if active_role is None and len(selectable_account_roles(selected.role_codes)) > 1:
        return (
            AuthTokenResponse(
                status="select_role",
                workspaces=[selected],
                accounts=account_choices(selected.role_codes),
            ),
            None,
        )

    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role,
    )


async def _issue_bound_mfa_challenge(
    auth_store: AuthVersionStore,
    *,
    identity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    active_role: str | None = None,
) -> str:
    challenge = create_mfa_challenge_token(
        identity_id=identity_id,
        tenant_id=tenant_id,
        active_role=active_role,
    )
    payload = decode_token(challenge, expected_type="mfa_challenge")
    await auth_store.store_mfa_challenge_jti(identity_id, str(payload["jti"]), ttl_seconds=300)
    return challenge


async def assert_current_mfa_challenge(
    auth_store: AuthVersionStore, challenge_token: str
) -> uuid.UUID:
    payload = decode_token(challenge_token, expected_type="mfa_challenge")
    identity_id = uuid.UUID(str(payload["sub"]))
    current = await auth_store.get_mfa_challenge_jti(identity_id)
    if current is None or current != str(payload.get("jti")):
        raise UnauthorizedError(
            "This MFA challenge is no longer valid. Sign in again.",
            code="MFA_CHALLENGE_STALE",
        )
    return identity_id


def _decrypt_pending_mfa_secret(pending: str) -> str | None:
    try:
        return decrypt_secret(pending)
    except InvalidToken:
        return None


async def setup_mfa_for_identity(
    session: AsyncSession,
    identity_id: uuid.UUID,
    auth_store: AuthVersionStore,
    *,
    current_code: str | None = None,
) -> MfaSetupResponse:
    await activate_auth_bootstrap(session)
    identity = (
        await session.execute(select(Identity).where(Identity.id == identity_id))
    ).scalar_one()
    if identity.mfa_enabled:
        if not identity.mfa_secret_enc or not current_code:
            raise UnauthorizedError(
                "Enter the current authenticator code before replacing MFA.",
                code="MFA_STEP_UP_REQUIRED",
            )
        if not await _accept_totp(
            auth_store, identity.id, decrypt_secret(identity.mfa_secret_enc), current_code
        ):
            raise UnauthorizedError("Invalid verification code.", code="INVALID_MFA_CODE")
    else:
        pending = await auth_store.get_mfa_pending_secret(identity_id)
        if pending:
            secret = _decrypt_pending_mfa_secret(pending)
            if secret is not None:
                # Same challenge can resume an unfinished setup instead of locking the account.
                await auth_store.store_mfa_pending_secret(
                    identity_id, pending, ttl_seconds=MFA_PENDING_TTL_SECONDS
                )
                return MfaSetupResponse(secret=secret, otpauth_uri=get_totp_uri(secret, identity.email))
    secret = generate_mfa_secret()
    await auth_store.store_mfa_pending_secret(
        identity_id, encrypt_secret(secret), ttl_seconds=MFA_PENDING_TTL_SECONDS
    )
    return MfaSetupResponse(secret=secret, otpauth_uri=get_totp_uri(secret, identity.email))


async def confirm_mfa_setup(
    session: AsyncSession,
    identity_id: uuid.UUID,
    code: str,
    auth_store: AuthVersionStore,
    *,
    client_ip: str = "unknown",
) -> None:
    await activate_auth_bootstrap(session)
    rl_bucket = f"{client_ip}:{identity_id}"
    if await auth_store.get_failed_attempts("mfa_confirm", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS:
        raise RateLimitError(
            "Too many invalid authenticator attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )
    identity = (
        await session.execute(select(Identity).where(Identity.id == identity_id))
    ).scalar_one()
    pending = await auth_store.get_mfa_pending_secret(identity_id)
    if not pending:
        raise UnauthorizedError("Initialize MFA setup before verifying.")
    if not await _accept_totp(auth_store, identity_id, decrypt_secret(pending), code):
        await auth_store.record_failed_attempt(
            "mfa_confirm", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        raise UnauthorizedError("Invalid verification code.", code="INVALID_MFA_CODE")
    identity.mfa_secret_enc = pending
    identity.mfa_enabled = True
    await auth_store.clear_mfa_pending_secret(identity_id)
    await auth_store.clear_failed_attempts("mfa_confirm", rl_bucket)


async def request_password_reset(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    email: str,
    client_ip: str = "unknown",
) -> ForgotPasswordResponse:
    """Issue a 15-minute SHA-256 hashed password reset token with brute-force protection (QA-BUG-004)."""
    await activate_auth_bootstrap(session)
    normalized = email.strip().lower()
    rl_bucket = f"{client_ip}:{normalized}"
    if await auth_store.get_failed_attempts("forgot_pw_req", rl_bucket) >= 10:
        raise RateLimitError(
            "Too many password reset requests. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )
    await auth_store.record_failed_attempt(
        "forgot_pw_req", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
    )

    generic_msg = (
        "If an active account exists for this email, a password reset code has been sent to that address."
    )
    identity = (
        await session.execute(
            select(Identity).where(
                func.lower(Identity.email) == normalized,
                Identity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    if identity is not None and identity.status == "active":
        raw_token = secrets.token_urlsafe(24)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        await auth_store.store_password_reset_hash(normalized, token_hash, ttl_seconds=900)
        delivered = await _deliver_password_reset_email(to_email=identity.email, reset_code=raw_token)
        if not delivered:
            await auth_store.clear_password_reset_hash(normalized)
            logger.warning("Password reset email delivery failed")
        else:
            workspaces = await _load_workspaces_for_identity(session, identity.id)
            for ws in workspaces:
                await activate_tenant_rls(session, tenant_id=ws.tenant_id)
                session.add(
                    Notification(
                        tenant_id=ws.tenant_id,
                        recipient_membership_id=ws.membership_id,
                        channel="in_app",
                        event_type="auth.password_reset_requested",
                        title="Password Reset Requested",
                        body="A password reset code was requested for your KaryaHR account.",
                        payload_jsonb={"ip_address": client_ip},
                    )
                )
                await write_audit_log(
                    session=session,
                    tenant_id=ws.tenant_id,
                    actor_identity_id=identity.id,
                    action="auth.password_reset_requested",
                    entity_type="identity",
                    entity_id=identity.id,
                    ip_address=client_ip,
                )
            if identity.is_platform_admin:
                from src.platform.console_service import write_platform_audit

                await write_platform_audit(
                    session,
                    actor_identity_id=identity.id,
                    action="auth.password_reset_requested",
                    entity_type="identity",
                    entity_id=identity.id,
                    ip_address=client_ip,
                )

    return ForgotPasswordResponse(
        status="reset_dispatched",
        message=generic_msg,
        expires_in_seconds=900,
        debug_reset_token=None,
    )


async def _deliver_password_reset_email(*, to_email: str, reset_code: str) -> bool:
    """Send the reset code out of band. The raw code is never returned by the API."""
    safe_code = html.escape(reset_code)
    subject = "Your KaryaHR password reset code"
    text_body = (
        "A password reset was requested for your KaryaHR account.\n\n"
        f"Reset code: {reset_code}\n\n"
        "This code expires in 15 minutes. If you did not request a reset, you can ignore this email.\n"
    )
    html_body = (
        "<p>A password reset was requested for your KaryaHR account.</p>"
        f"<p>Reset code: <strong>{safe_code}</strong></p>"
        "<p>This code expires in 15 minutes. If you did not request a reset, you can ignore this email.</p>"
    )
    result = await asyncio.to_thread(
        send_transactional_email,
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )
    return result.status in {"sent", "logged"}


async def reset_password_with_token(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    email: str,
    reset_token: str,
    new_password: str,
    client_ip: str = "unknown",
) -> dict[str, str]:
    """Verify SHA-256 reset token in constant time, rotate Argon2id hash & revoke active sessions."""
    await activate_auth_bootstrap(session)
    normalized = email.strip().lower()
    rl_bucket = f"{client_ip}:{normalized}"
    if await auth_store.get_failed_attempts("pw_reset_verify", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS:
        raise RateLimitError(
            "Too many invalid password reset attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )

    stored_hash = await auth_store.get_password_reset_hash(normalized)
    candidate_hash = hashlib.sha256(reset_token.strip().encode("utf-8")).hexdigest()
    if stored_hash is None or not secrets.compare_digest(stored_hash, candidate_hash):
        await auth_store.record_failed_attempt(
            "pw_reset_verify", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        raise UnauthorizedError("Invalid or expired password reset token.", code="INVALID_RESET_TOKEN")

    identity = (
        await session.execute(
            select(Identity).where(
                func.lower(Identity.email) == normalized,
                Identity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if identity is None or identity.status != "active":
        raise UnauthorizedError("Invalid or expired password reset token.", code="INVALID_RESET_TOKEN")

    assert_new_password_policy(new_password)
    identity.password_hash = hash_password(new_password)
    identity.must_change_password = False
    await auth_store.clear_password_reset_hash(normalized)
    await auth_store.clear_failed_attempts("pw_reset_verify", rl_bucket)
    await auth_store.clear_failed_attempts("login", rl_bucket)

    await _invalidate_identity_sessions(
        session=session,
        auth_store=auth_store,
        identity=identity,
        client_ip=client_ip,
        audit_action="auth.password_reset_completed",
    )
    return {"status": "password_reset"}


async def change_temporary_password(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    email: str,
    current_password: str,
    new_password: str,
    client_ip: str = "unknown",
) -> dict[str, str]:
    """Replace a temporary password when the identity is flagged for a first-sign-in change."""
    await activate_auth_bootstrap(session)
    normalized = email.strip().lower()
    rl_bucket = f"{client_ip}:{normalized}"
    if await auth_store.get_failed_attempts("login", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS:
        raise RateLimitError(
            "Too many failed sign-in attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )

    identity = (
        await session.execute(
            select(Identity).where(
                func.lower(Identity.email) == normalized,
                Identity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if (
        identity is None
        or identity.status != "active"
        or not verify_password(current_password, identity.password_hash)
    ):
        await auth_store.record_failed_attempt(
            "login", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        raise UnauthorizedError("Invalid email or password.", code="INVALID_CREDENTIALS")

    if not identity.must_change_password:
        raise ForbiddenError(
            "This account does not require a password change.",
            code="PASSWORD_CHANGE_NOT_REQUIRED",
        )
    if new_password == current_password:
        raise ValidationError(
            "Choose a new password that is different from the temporary password.",
            code="PASSWORD_UNCHANGED",
        )
    assert_new_password_policy(new_password)

    identity.password_hash = hash_password(new_password)
    identity.must_change_password = False
    await auth_store.clear_failed_attempts("login", rl_bucket)
    await auth_store.revoke_all_refresh_jtis(identity.id)
    workspaces = await _load_workspaces_for_identity(session, identity.id)
    for ws in workspaces:
        await activate_tenant_rls(session, tenant_id=ws.tenant_id)
        membership = (
            await session.execute(
                select(TenantMembership).where(
                    TenantMembership.id == ws.membership_id,
                    TenantMembership.tenant_id == ws.tenant_id,
                )
            )
        ).scalar_one()
        membership.auth_version += 1
        await auth_store.set_auth_version(ws.tenant_id, identity.id, membership.auth_version)
    return {"status": "password_changed"}


async def _invalidate_identity_sessions(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    identity: Identity,
    client_ip: str,
    audit_action: str,
) -> None:
    """Revoke refresh tokens and bump auth versions so existing access tokens stop working."""
    workspaces = await _load_workspaces_for_identity(session, identity.id)
    for ws in workspaces:
        await activate_tenant_rls(session, tenant_id=ws.tenant_id)
        membership = (
            await session.execute(
                select(TenantMembership).where(
                    TenantMembership.id == ws.membership_id,
                    TenantMembership.tenant_id == ws.tenant_id,
                )
            )
        ).scalar_one()
        membership.auth_version += 1
        await auth_store.set_auth_version(ws.tenant_id, identity.id, membership.auth_version)
        await write_audit_log(
            session=session,
            tenant_id=ws.tenant_id,
            actor_identity_id=identity.id,
            action=audit_action,
            entity_type="identity",
            entity_id=identity.id,
            ip_address=client_ip,
        )
    if identity.is_platform_admin:
        current_av = await auth_store.get_platform_auth_version(identity.id) or 1
        await auth_store.set_platform_auth_version(identity.id, current_av + 1)
        from src.platform.console_service import write_platform_audit

        await write_platform_audit(
            session,
            actor_identity_id=identity.id,
            action=audit_action,
            entity_type="identity",
            entity_id=identity.id,
            ip_address=client_ip,
        )
    await auth_store.revoke_all_refresh_jtis(identity.id)


def _decode_signed_in_access_token(access_token: str) -> dict[str, Any]:
    try:
        return decode_token(access_token, expected_type="platform_access")
    except UnauthorizedError:
        return decode_token(access_token, expected_type="access")


async def change_signed_in_password(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    access_token: str,
    current_password: str,
    new_password: str,
    client_ip: str = "unknown",
) -> tuple[AuthTokenResponse, str]:
    """Change the password for a signed-in employee or platform owner and keep this session."""
    await activate_auth_bootstrap(session)
    payload = _decode_signed_in_access_token(access_token)
    identity_id = uuid.UUID(str(payload["sub"]))
    token_av = int(payload["av"])
    session_scope = "platform" if payload.get("type") == "platform_access" else "workspace"
    try:
        denied = await auth_store.is_access_jti_denied(str(payload.get("jti") or ""))
        if session_scope == "platform":
            current_av = await auth_store.get_platform_auth_version(identity_id)
        else:
            tenant_id = uuid.UUID(str(payload["tid"]))
            current_av = await auth_store.get_auth_version(tenant_id, identity_id)
    except UnauthorizedError:
        raise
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

    identity = (
        await session.execute(
            select(Identity).where(Identity.id == identity_id, Identity.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if identity is None or identity.status != "active":
        raise UnauthorizedError("Your session has expired or is invalid. Please sign in again.")
    if session_scope == "platform" and not identity.is_platform_admin:
        raise ForbiddenError(
            "Only a Platform Owner may open the Platform Console.",
            code="PLATFORM_ADMIN_REQUIRED",
        )
    if session_scope == "platform" and not identity.mfa_enabled:
        raise ForbiddenError(
            "Platform Owner must use MFA before opening the Platform Console.",
            code="MFA_REQUIRED_FOR_PLATFORM_CONSOLE",
        )

    rl_bucket = f"{client_ip}:{identity.email.strip().lower()}"
    if await auth_store.get_failed_attempts("pw_change", rl_bucket) >= AUTH_MAX_FAILED_ATTEMPTS:
        raise RateLimitError(
            "Too many invalid password attempts. Please wait 5 minutes before trying again.",
            retry_after_seconds=AUTH_LOCKOUT_WINDOW_SECONDS,
        )
    if not verify_password(current_password, identity.password_hash):
        await auth_store.record_failed_attempt(
            "pw_change", rl_bucket, ttl_seconds=AUTH_LOCKOUT_WINDOW_SECONDS
        )
        raise ForbiddenError("Current password is incorrect.", code="INVALID_CURRENT_PASSWORD")
    if new_password == current_password:
        raise ValidationError(
            "Choose a new password that is different from the current password.",
            code="PASSWORD_UNCHANGED",
        )
    assert_new_password_policy(new_password)

    identity.password_hash = hash_password(new_password)
    identity.must_change_password = False
    await auth_store.clear_failed_attempts("pw_change", rl_bucket)
    await _invalidate_identity_sessions(
        session=session,
        auth_store=auth_store,
        identity=identity,
        client_ip=client_ip,
        audit_action="auth.password_changed",
    )

    if session_scope == "platform":
        return await _issue_platform_tokens(session=session, auth_store=auth_store, identity=identity)

    tenant_id = uuid.UUID(str(payload["tid"]))
    membership_id = uuid.UUID(str(payload["mid"]))
    role_raw = payload.get("role")
    active_role = str(role_raw).strip().lower() if role_raw else None
    workspaces = await _load_workspaces_for_identity(session, identity.id)
    selected = next((ws for ws in workspaces if ws.tenant_id == tenant_id), None)
    if selected is None or selected.membership_id != membership_id:
        raise ForbiddenError("You do not have access to the selected workspace.")
    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role,
    )


async def switch_tenant_workspace(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    identity_id: uuid.UUID,
    target_tenant_id: uuid.UUID,
) -> tuple[AuthTokenResponse, str | None]:
    await activate_auth_bootstrap(session)
    identity = (await session.execute(select(Identity).where(Identity.id == identity_id))).scalar_one()
    workspaces = await _load_workspaces_for_identity(session, identity_id)
    selected = next((w for w in workspaces if w.tenant_id == target_tenant_id), None)
    if selected is None:
        membership_id = await _membership_id_for_identity_tenant(session, identity_id, target_tenant_id)
        if membership_id is not None and await membership_access_blocked(
            session, tenant_id=target_tenant_id, membership_id=membership_id
        ):
            raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code="ACCESS_TEMPORARILY_DISABLED")
        raise ForbiddenError("You do not have access to the selected workspace.")

    if identity.mfa_enabled or selected.requires_mfa:
        if not identity.mfa_enabled or not identity.mfa_secret_enc:
            await auth_store.clear_mfa_pending_secret(identity.id)
        challenge = await _issue_bound_mfa_challenge(
            auth_store, identity_id=identity.id, tenant_id=selected.tenant_id
        )
        status_str = "mfa_required" if identity.mfa_enabled else "mfa_enrollment_required"
        return (
            AuthTokenResponse(status=status_str, mfa_challenge_token=challenge, workspaces=[selected]),
            None,
        )

    role_raw = None
    active_role = resolve_requested_role(selected.role_codes, role_raw)
    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role if len(selectable_account_roles(selected.role_codes)) == 1 else None,
    )


async def switch_account_role(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    identity_id: uuid.UUID,
    tenant_id: uuid.UUID,
    role_code: str,
) -> tuple[AuthTokenResponse, str]:
    await activate_auth_bootstrap(session)
    identity = (await session.execute(select(Identity).where(Identity.id == identity_id))).scalar_one()
    workspaces = await _load_workspaces_for_identity(session, identity_id)
    selected = next((w for w in workspaces if w.tenant_id == tenant_id), None)
    if selected is None:
        raise ForbiddenError("You do not have access to the selected workspace.")
    active_role = resolve_requested_role(selected.role_codes, role_code)
    if active_role is None:
        raise ForbiddenError("Choose which account to use.", code="ACCOUNT_REQUIRED")
    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role,
    )


async def refresh_session(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    refresh_token: str,
) -> tuple[AuthTokenResponse, str]:
    await activate_auth_bootstrap(session)
    unverified_type = None
    try:
        from src.core.security import decode_token as _decode

        unverified_type = _decode(refresh_token, expected_type="platform_refresh").get("type")
    except UnauthorizedError:
        unverified_type = None
    if unverified_type == "platform_refresh":
        return await _refresh_platform_session(
            session=session, auth_store=auth_store, refresh_token=refresh_token
        )

    payload = decode_token(refresh_token, expected_type="refresh")
    old_jti = str(payload["jti"])
    identity_id = uuid.UUID(str(payload["sub"]))
    tenant_id = uuid.UUID(str(payload["tid"]))
    token_av = int(payload["av"])
    if not await auth_store.is_refresh_jti_active(old_jti):
        reused_identity = await auth_store.reused_refresh_identity(old_jti)
        if reused_identity is not None:
            await auth_store.revoke_all_refresh_jtis(reused_identity)
            await activate_tenant_rls(session, tenant_id=tenant_id)
            membership = (
                await session.execute(
                    select(TenantMembership).where(
                        TenantMembership.identity_id == reused_identity,
                        TenantMembership.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if membership is not None:
                membership.auth_version += 1
                await auth_store.set_auth_version(tenant_id, reused_identity, membership.auth_version)
        raise UnauthorizedError("Refresh session expired or revoked.", code="REFRESH_REVOKED")

    await auth_store.revoke_refresh_jti(old_jti, identity_id=identity_id)

    identity = (await session.execute(select(Identity).where(Identity.id == identity_id))).scalar_one()
    workspaces = await _load_workspaces_for_identity(session, identity_id)
    selected = next((w for w in workspaces if w.tenant_id == tenant_id), None)
    if selected is None:
        membership_id = await _membership_id_for_identity_tenant(session, identity_id, tenant_id)
        if membership_id is not None and await membership_access_blocked(
            session, tenant_id=tenant_id, membership_id=membership_id
        ):
            raise ForbiddenError(ACCESS_TEMPORARILY_DISABLED, code="ACCESS_TEMPORARILY_DISABLED")
        raise UnauthorizedError("Workspace membership is no longer active.")

    await activate_tenant_rls(session, tenant_id=tenant_id)
    membership = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.id == selected.membership_id,
                TenantMembership.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None or membership.status != "active" or membership.auth_version != token_av:
        raise UnauthorizedError("Refresh session expired or revoked.", code="REFRESH_REVOKED")

    role_raw = payload.get("role")
    requested = str(role_raw) if role_raw else None
    accounts = selectable_account_roles(selected.role_codes)
    if requested and requested.strip().lower() not in accounts:
        requested = accounts[0] if len(accounts) == 1 else None
    active_role = resolve_requested_role(selected.role_codes, requested)
    if active_role is None and len(accounts) > 1 and requested is None and payload.get("role"):
        raise UnauthorizedError("This account is no longer available. Please sign in again.")

    return await _issue_tokens_for_workspace(
        session=session,
        auth_store=auth_store,
        identity=identity,
        workspace=selected,
        active_role=active_role if (requested or len(accounts) == 1) else None,
    )


async def build_auth_me(
    *,
    tenant_session: AsyncSession,
    ctx: TenantContext,
) -> AuthMeResponse:
    from sqlalchemy import func

    from src.attendance.models import Shift
    from src.employees.models import Employee
    from src.identity.dependencies import load_actor_grants
    from src.leave.models import LeaveType
    from src.org.models import Branch
    from src.payroll.models import PayrollRun

    identity = (
        await tenant_session.execute(select(Identity).where(Identity.id == ctx.identity_id))
    ).scalar_one()
    tenant = (
        await tenant_session.execute(select(Tenant).where(Tenant.id == ctx.tenant_id))
    ).scalar_one()

    grants = await load_actor_grants(tenant_session, ctx)
    perms: set[str] = set()
    flags: set[str] = set()
    role_codes: list[str] = []
    for g in grants:
        role_codes.append(g.role_code)
        perms.update(g.permissions)
        flags.update(g.sensitive_flags)

    assigned_role_codes = list(
        (
            await tenant_session.execute(
                select(Role.code)
                .join(
                    UserRoleAssignment,
                    (UserRoleAssignment.role_id == Role.id)
                    & (UserRoleAssignment.tenant_id == Role.tenant_id),
                )
                .where(
                    UserRoleAssignment.tenant_id == ctx.tenant_id,
                    UserRoleAssignment.membership_id == ctx.membership_id,
                    UserRoleAssignment.deleted_at.is_(None),
                    Role.deleted_at.is_(None),
                )
            )
        ).scalars().all()
    )
    accounts = account_choices(assigned_role_codes)
    active_role = ctx.active_role
    if active_role is None and len(accounts) == 1:
        active_role = accounts[0].role_code

    linked_emp_id = (
        await tenant_session.execute(
            select(Employee.id)
            .where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if linked_emp_id is None:
        unlinked_emp = (
            await tenant_session.execute(
                select(Employee)
                .where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.membership_id.is_(None),
                    func.lower(Employee.work_email) == identity.email.lower(),
                    Employee.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if unlinked_emp is not None:
            unlinked_emp.membership_id = ctx.membership_id
            linked_emp_id = unlinked_emp.id

    branch_cnt = int(
        (
            await tenant_session.execute(
                select(func.count()).select_from(Branch).where(
                    Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )
    shift_cnt = int(
        (
            await tenant_session.execute(
                select(func.count()).select_from(Shift).where(
                    Shift.tenant_id == ctx.tenant_id, Shift.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )
    leave_cnt = int(
        (
            await tenant_session.execute(
                select(func.count()).select_from(LeaveType).where(
                    LeaveType.tenant_id == ctx.tenant_id, LeaveType.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )
    emp_cnt = int(
        (
            await tenant_session.execute(
                select(func.count()).select_from(Employee).where(
                    Employee.tenant_id == ctx.tenant_id, Employee.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )
    run_cnt = int(
        (
            await tenant_session.execute(
                select(func.count()).select_from(PayrollRun).where(
                    PayrollRun.tenant_id == ctx.tenant_id, PayrollRun.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )

    checklist = [
        SetupChecklistItem(
            id="legal_entity",
            title="Legal Entity, Workspace & Default RBAC Templates Provisioned",
            completed=True,
            phase="Organization",
        ),
        SetupChecklistItem(
            id="org_policies",
            title="Branches, Departments, Shifts & Leave Policies Configured",
            completed=(branch_cnt > 0 and shift_cnt > 0 and leave_cnt > 0),
            phase="Policies & Shifts",
        ),
        SetupChecklistItem(
            id="employee_import",
            title="Employees Onboarded / Bulk Imported into Directory",
            completed=(emp_cnt > 1),
            phase="Workforce",
        ),
        SetupChecklistItem(
            id="dry_run_payroll",
            title="Run First Sandbox Dry-Run or Live Monthly Payroll",
            completed=(run_cnt > 0),
            phase="India Payroll",
        ),
    ]

    return AuthMeResponse(
        identity_id=identity.id,
        email=identity.email,
        full_name=identity.full_name,
        mfa_enabled=identity.mfa_enabled,
        tenant_id=tenant.id,
        tenant_slug=tenant.slug,
        tenant_name=tenant.name,
        multi_entity_enabled=tenant.multi_entity_enabled,
        membership_id=ctx.membership_id,
        employee_id=linked_emp_id,
        role_codes=role_codes,
        active_role=active_role,
        accounts=accounts,
        permissions=sorted(perms),
        sensitive_flags=sorted(flags),
        workspaces=[
            WorkspaceSummary(
                tenant_id=tenant.id,
                tenant_slug=tenant.slug,
                tenant_name=tenant.name,
                membership_id=ctx.membership_id,
                role_codes=role_codes,
                requires_mfa=identity.mfa_enabled or ctx.support_grant_id is not None,
            )
        ],
        setup_checklist=checklist,
        server_time_utc=datetime.now(UTC),
        is_platform_admin=identity.is_platform_admin,
    )


async def write_audit_log(
    *,
    session: AsyncSession,
    tenant_id: uuid.UUID,
    actor_identity_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    before_jsonb: dict[str, object] | None = None,
    after_jsonb: dict[str, object] | None = None,
    ip_address: str | None = None,
    support_grant_id: uuid.UUID | None = None,
) -> None:
    """Append an immutable entry to audit_logs."""
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_identity_id=actor_identity_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_jsonb=before_jsonb,
            after_jsonb=after_jsonb,
            ip_address=ip_address,
            support_grant_id=support_grant_id,
        )
    )


async def _accept_totp(
    auth_store: AuthVersionStore,
    identity_id: uuid.UUID,
    secret: str,
    code: str,
) -> bool:
    timestep = matching_totp_timestep(secret, code)
    if timestep is None:
        return False
    return await auth_store.remember_totp_step(identity_id, timestep)


async def _audit_auth_event(
    session: AsyncSession,
    *,
    identity_id: uuid.UUID,
    action: str,
    client_ip: str,
) -> None:
    workspaces = await _load_workspaces_for_identity(session, identity_id)
    for ws in workspaces:
        await activate_tenant_rls(session, tenant_id=ws.tenant_id)
        await write_audit_log(
            session=session,
            tenant_id=ws.tenant_id,
            actor_identity_id=identity_id,
            action=action,
            entity_type="identity",
            entity_id=identity_id,
            ip_address=client_ip,
        )


async def revoke_session_on_logout(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    refresh_token: str | None,
    access_token: str | None,
    client_ip: str,
) -> None:
    await activate_auth_bootstrap(session)
    identity_id: uuid.UUID | None = None
    tenant_id: uuid.UUID | None = None
    if refresh_token:
        payload: dict[str, object] | None = None
        try:
            payload = decode_token(refresh_token, expected_type="refresh")
        except UnauthorizedError:
            try:
                payload = decode_token(refresh_token, expected_type="platform_refresh")
            except UnauthorizedError:
                payload = None
        if payload is not None:
            identity_id = uuid.UUID(str(payload["sub"]))
            await auth_store.revoke_refresh_jti(str(payload["jti"]), identity_id=identity_id)
            tid = payload.get("tid")
            tenant_id = uuid.UUID(str(tid)) if tid else None
    if access_token:
        try:
            access_payload = decode_token(access_token, expected_type="access")
        except UnauthorizedError:
            try:
                access_payload = decode_token(access_token, expected_type="platform_access")
            except UnauthorizedError:
                access_payload = None
        if access_payload is not None:
            identity_id = uuid.UUID(str(access_payload["sub"]))
            exp = int(access_payload.get("exp") or 0)
            ttl = max(1, exp - int(datetime.now(UTC).timestamp()))
            await auth_store.deny_access_jti(str(access_payload["jti"]), ttl_seconds=ttl)
            tid = access_payload.get("tid")
            if tid:
                tenant_id = uuid.UUID(str(tid))
    if identity_id is None:
        return
    await auth_store.revoke_all_refresh_jtis(identity_id)
    if tenant_id is not None:
        await activate_tenant_rls(session, tenant_id=tenant_id)
        membership = (
            await session.execute(
                select(TenantMembership).where(
                    TenantMembership.identity_id == identity_id,
                    TenantMembership.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if membership is not None:
            membership.auth_version += 1
            await auth_store.set_auth_version(tenant_id, identity_id, membership.auth_version)
        await write_audit_log(
            session=session,
            tenant_id=tenant_id,
            actor_identity_id=identity_id,
            action="auth.logout",
            entity_type="identity",
            entity_id=identity_id,
            ip_address=client_ip,
        )
    else:
        current_av = await auth_store.get_platform_auth_version(identity_id) or 1
        await auth_store.set_platform_auth_version(identity_id, current_av + 1)
