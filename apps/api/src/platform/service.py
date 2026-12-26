"""Platform service: Platform-owner tenant signup, role template seeding, and Support Access."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.database import TenantContext, activate_auth_bootstrap, activate_tenant_rls
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.passwords import assert_new_password_policy
from src.core.redis import AuthVersionStore
from src.core.security import create_access_token, decrypt_secret, hash_password, verify_totp
from src.identity.models import Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES, DataScope
from src.identity.service import write_audit_log
from src.org.models import LegalEntity
from src.platform.models import Subscription, SubscriptionPlan, SupportAccessGrant, Tenant
from src.platform.schemas import (
    PlanSummary,
    SupportAccessAssumeResponse,
    SupportAccessGrantCreateRequest,
    SupportAccessGrantResponse,
    TenantSignupRequest,
    TenantSignupResponse,
)


async def signup_tenant(
    *,
    session: AsyncSession,
    auth_store: AuthVersionStore,
    payload: TenantSignupRequest,
    ip_address: str | None = None,
) -> TenantSignupResponse:
    """Provision an isolated tenant, default legal entity, 10 RBAC templates, and owner membership."""
    await activate_auth_bootstrap(session)
    assert_new_password_policy(payload.password)
    existing_slug = (
        await session.execute(select(Tenant).where(Tenant.slug == payload.company_slug))
    ).scalar_one_or_none()
    if existing_slug is not None:
        raise ConflictError(
            f"Workspace URL '{payload.company_slug}' is already taken. Please choose another.",
            code="SLUG_TAKEN",
        )

    plan = (
        await session.execute(
            select(SubscriptionPlan).where(SubscriptionPlan.code == payload.plan_code)
        )
    ).scalar_one_or_none()
    if plan is None:
        raise NotFoundError(f"Subscription plan '{payload.plan_code}' was not found.")

    normalized_email = payload.owner_email.strip().lower()
    identity = (
        await session.execute(select(Identity).where(Identity.email == normalized_email))
    ).scalar_one_or_none()
    if identity is not None:
        raise ConflictError(
            "An account with this email already exists. Please sign in to create a new workspace.",
            code="EMAIL_EXISTS",
        )

    identity = Identity(
        email=normalized_email,
        full_name=payload.owner_name.strip(),
        password_hash=hash_password(payload.password),
        mfa_enabled=False,
    )
    session.add(identity)
    await session.flush()

    tenant = Tenant(
        slug=payload.company_slug,
        name=payload.company_name.strip(),
        status="trial",
        country_code="IN",
        multi_entity_enabled=False,
    )
    session.add(tenant)
    await session.flush()

    subscription = Subscription(
        tenant_id=tenant.id,
        plan_id=plan.id,
        billing_cycle="monthly",
        billed_seats=1,
        status="trialing",
        gstin=payload.gstin,
        current_period_end=datetime.now(UTC) + timedelta(days=14),
    )
    session.add(subscription)

    # Activate RLS context for tenant-scoped inserts
    await activate_tenant_rls(session, tenant_id=tenant.id)

    legal_entity = LegalEntity(
        tenant_id=tenant.id,
        name=tenant.name,
        is_default=True,
        created_by=identity.id,
        updated_by=identity.id,
    )
    session.add(legal_entity)

    membership = TenantMembership(
        tenant_id=tenant.id,
        identity_id=identity.id,
        status="active",
        auth_version=1,
        created_by=identity.id,
        updated_by=identity.id,
    )
    session.add(membership)
    await session.flush()

    # Seed all 10 default tenant RBAC role templates
    seeded_roles: dict[str, Role] = {}
    for tpl in DEFAULT_ROLE_TEMPLATES:
        role = Role(
            tenant_id=tenant.id,
            code=tpl.code,
            name=tpl.name,
            is_system_template=True,
            requires_mfa=tpl.requires_mfa,
            permissions_jsonb=list(tpl.permissions),
            sensitive_flags_jsonb=list(tpl.sensitive_flags),
            created_by=identity.id,
            updated_by=identity.id,
        )
        session.add(role)
        seeded_roles[tpl.code] = role
    await session.flush()

    # Assign Company Owner (TENANT_ALL) + Employee (SELF)
    for code, scope in (("company_owner", DataScope.TENANT_ALL), ("employee", DataScope.SELF)):
        session.add(
            UserRoleAssignment(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=seeded_roles[code].id,
                data_scope=scope.value,
                created_by=identity.id,
                updated_by=identity.id,
            )
        )

    await write_audit_log(
        session=session,
        tenant_id=tenant.id,
        actor_identity_id=identity.id,
        action="tenant.signup",
        entity_type="tenant",
        entity_id=tenant.id,
        after_jsonb={"plan_code": plan.code, "slug": tenant.slug},
        ip_address=ip_address,
    )

    await auth_store.set_auth_version(tenant.id, identity.id, membership.auth_version)
    access_token = create_access_token(
        identity_id=identity.id,
        tenant_id=tenant.id,
        membership_id=membership.id,
        auth_version=membership.auth_version,
    )

    return TenantSignupResponse(
        tenant_id=tenant.id,
        tenant_slug=tenant.slug,
        legal_entity_id=legal_entity.id,
        membership_id=membership.id,
        plan_code=plan.code,
        access_token=access_token,
        expires_in_seconds=settings.access_token_ttl_minutes * 60,
    )


async def list_plans(session: AsyncSession) -> list[PlanSummary]:
    await activate_auth_bootstrap(session)
    plans = (
        await session.execute(select(SubscriptionPlan).order_by(SubscriptionPlan.base_fee_inr))
    ).scalars().all()
    return [
        PlanSummary(
            code=p.code,
            name=p.name,
            base_fee_inr=p.base_fee_inr,
            included_seats=p.included_seats,
            pepm_inr=p.pepm_inr,
        )
        for p in plans
    ]


async def create_support_grant(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: SupportAccessGrantCreateRequest,
    ip_address: str | None = None,
) -> SupportAccessGrantResponse:
    if payload.access_level == "edit":
        identity = (
            await session.execute(select(Identity).where(Identity.id == ctx.identity_id))
        ).scalar_one_or_none()
        if (
            identity is None
            or not identity.mfa_enabled
            or not identity.mfa_secret_enc
            or not payload.mfa_code
            or not verify_totp(decrypt_secret(identity.mfa_secret_enc), payload.mfa_code)
        ):
            raise ForbiddenError(
                "Write support access requires a current authenticator code.",
                code="SUPPORT_WRITE_MFA_REQUIRED",
            )
    grant = SupportAccessGrant(
        tenant_id=ctx.tenant_id,
        granted_by_identity_id=ctx.identity_id,
        access_level=payload.access_level,
        reason=payload.reason.strip(),
        expires_at=datetime.now(UTC) + timedelta(hours=payload.duration_hours),
    )
    session.add(grant)
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="support_access.granted",
        entity_type="support_access_grant",
        entity_id=grant.id,
        after_jsonb={"access_level": grant.access_level, "duration_hours": payload.duration_hours},
        ip_address=ip_address,
    )
    return SupportAccessGrantResponse(
        id=grant.id,
        tenant_id=grant.tenant_id,
        access_level=grant.access_level,
        reason=grant.reason,
        expires_at=grant.expires_at,
        revoked_at=grant.revoked_at,
        created_at=grant.created_at,
    )


async def revoke_support_grant(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    grant_id: uuid.UUID,
    ip_address: str | None = None,
) -> SupportAccessGrantResponse:
    grant = (
        await session.execute(
            select(SupportAccessGrant).where(
                SupportAccessGrant.id == grant_id,
                SupportAccessGrant.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if grant is None:
        raise NotFoundError("Support access grant not found.")

    grant.revoked_at = datetime.now(UTC)
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="support_access.revoked",
        entity_type="support_access_grant",
        entity_id=grant.id,
        ip_address=ip_address,
    )
    return SupportAccessGrantResponse(
        id=grant.id,
        tenant_id=grant.tenant_id,
        access_level=grant.access_level,
        reason=grant.reason,
        expires_at=grant.expires_at,
        revoked_at=grant.revoked_at,
        created_at=grant.created_at,
    )


async def list_support_grants(
    *,
    session: AsyncSession,
    ctx: TenantContext,
) -> list[SupportAccessGrantResponse]:
    grants = (
        await session.execute(
            select(SupportAccessGrant)
            .where(SupportAccessGrant.tenant_id == ctx.tenant_id)
            .order_by(SupportAccessGrant.created_at.desc())
        )
    ).scalars().all()
    return [
        SupportAccessGrantResponse(
            id=g.id,
            tenant_id=g.tenant_id,
            access_level=g.access_level,
            reason=g.reason,
            expires_at=g.expires_at,
            revoked_at=g.revoked_at,
            created_at=g.created_at,
        )
        for g in grants
    ]


async def assume_support_grant(
    *,
    session: AsyncSession,
    actor_identity_id: uuid.UUID,
    grant_id: uuid.UUID,
    ip_address: str | None = None,
) -> SupportAccessAssumeResponse:
    """BUG-110: Exchange an active tenant-consented SupportAccessGrant for a bounded support JWT."""
    await activate_auth_bootstrap(session)
    identity = (
        await session.execute(select(Identity).where(Identity.id == actor_identity_id))
    ).scalar_one_or_none()
    if identity is None or identity.status != "active" or not identity.is_platform_admin:
        raise ForbiddenError(
            "Only an active Platform Super Admin may assume a Support Access grant.",
            code="PLATFORM_ADMIN_REQUIRED",
        )
    if not identity.mfa_enabled:
        raise ForbiddenError(
            "Platform Super Admin must have MFA enabled before assuming a Support Access session.",
            code="MFA_REQUIRED_FOR_SUPPORT_ACCESS",
        )

    grant = (
        await session.execute(select(SupportAccessGrant).where(SupportAccessGrant.id == grant_id))
    ).scalar_one_or_none()
    if grant is None:
        raise NotFoundError("Support access grant not found.")

    now = datetime.now(UTC)
    if grant.revoked_at is not None or grant.expires_at <= now:
        raise ForbiddenError(
            "Support access grant is expired or revoked.",
            code="SUPPORT_ACCESS_INVALID",
        )
    if grant.super_admin_identity_id is not None and grant.super_admin_identity_id != identity.id:
        raise ForbiddenError(
            "Support access grant is bound to a different Platform Super Admin.",
            code="SUPPORT_ACCESS_BOUND_OTHER",
        )

    grant.super_admin_identity_id = identity.id
    remaining_secs = max(60, int((grant.expires_at - now).total_seconds()))
    ttl_mins = max(1, min(settings.access_token_ttl_minutes, remaining_secs // 60))

    # Activate tenant RLS (without read_only lock yet) to record immutable tenant-visible audit log
    await activate_tenant_rls(session, tenant_id=grant.tenant_id)
    await write_audit_log(
        session=session,
        tenant_id=grant.tenant_id,
        actor_identity_id=identity.id,
        action="support_access.assumed",
        entity_type="support_access_grant",
        entity_id=grant.id,
        after_jsonb={"access_level": grant.access_level, "ttl_minutes": ttl_mins},
        ip_address=ip_address,
        support_grant_id=grant.id,
    )

    support_jwt = create_access_token(
        identity_id=identity.id,
        tenant_id=grant.tenant_id,
        membership_id=identity.id,
        auth_version=1,
        support_grant_id=grant.id,
        ttl_minutes=ttl_mins,
    )
    return SupportAccessAssumeResponse(
        grant_id=grant.id,
        tenant_id=grant.tenant_id,
        access_level=grant.access_level,
        expires_at=grant.expires_at,
        access_token=support_jwt,
        expires_in_seconds=ttl_mins * 60,
    )
