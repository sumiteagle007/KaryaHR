"""Onboarding, Pre-Joiner KYC, Assets, Disciplinary Vault, Rotational Rosters & Clearances."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import re
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.database import TenantContext, activate_auth_bootstrap, activate_tenant_rls
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.core.kyc_vault import decrypt_kyc_payload, encrypt_kyc_payload, mask_kyc_payload
from src.core.security import encrypt_secret, hash_password
from src.employees.models import DpdpConsent, Employee, EmployeeJobHistory, EmployeeSensitiveData
from src.employees.service import _next_emp_code
from src.employees.validation import extract_aadhaar_last4
from src.identity.dependencies import (
    actor_can_access_employee,
    list_visible_employee_ids,
    load_actor_grants,
    load_actor_reporting_sets,
)
from src.identity.models import Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.rbac import DataScope, RoleGrantTuple
from src.identity.service import write_audit_log
from src.notifications.mailer import send_transactional_email
from src.onboarding.models import (
    AssetType,
    EmployeeAsset,
    EmployeeDisciplinaryRecord,
    ExitClearance,
    LetterTemplate,
    OnboardingTask,
    PreJoiner,
    ShiftRoster,
)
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
    PublicPreJoinerPortalResponse,
    ShiftRosterBulkRequest,
    ShiftRosterResponse,
)

DISCIPLINARY_ALLOWED_ROLES: frozenset[str] = frozenset({"company_owner", "hr_head"})


def assert_disciplinary_access(actor_role_codes: set[str]) -> None:
    """Strictly restrict disciplinary/POSH records to HR Head and Company Owner (MVP 1B)."""
    if not (actor_role_codes & DISCIPLINARY_ALLOWED_ROLES):
        raise ForbiddenError(
            "Disciplinary and compliance records are strictly restricted to HR Head and Company Owner.",
            code="DISCIPLINARY_ACCESS_RESTRICTED",
        )


def render_safe_letter(body_template: str, variables: dict[str, str]) -> str:
    """Safely substitute {{key}} placeholders without code execution."""
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        return str(variables.get(key, f"{{{{{key}}}}}"))

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _replace, body_template)


def _pre_joiner_response(
    pj: PreJoiner,
    *,
    invite_token: str | None = None,
    invite_url: str | None = None,
) -> PreJoinerResponse:
    return PreJoinerResponse(
        id=pj.id,
        email=pj.email,
        full_name=pj.full_name,
        expected_doj=pj.expected_doj,
        status=pj.status,
        submitted_data=mask_kyc_payload(dict(pj.submitted_data_jsonb or {})),
        converted_employee_id=pj.converted_employee_id,
        invite_token=invite_token,
        invite_url=invite_url,
        invite_email_status=pj.invite_email_status,
        invite_email_error=pj.invite_email_error,
        invite_sent_at=pj.invite_sent_at,
        token_expires_at=pj.token_expires_at,
    )


def build_pre_joiner_invite_url(*, pre_joiner_id: uuid.UUID, tenant_id: uuid.UUID, raw_token: str) -> str:
    base = settings.public_app_url.rstrip("/")
    return (
        f"{base}/join/{pre_joiner_id}"
        f"?tenant={tenant_id}&token={quote(raw_token, safe='')}"
    )


async def deliver_pre_joiner_invite(pj: PreJoiner, raw_token: str) -> str:
    """Email the candidate a KYC link and record whether delivery succeeded."""
    invite_url = build_pre_joiner_invite_url(
        pre_joiner_id=pj.id,
        tenant_id=pj.tenant_id,
        raw_token=raw_token,
    )
    expires = pj.token_expires_at.astimezone(UTC).strftime("%d %b %Y")
    safe_name = html.escape(pj.full_name)
    safe_url = html.escape(invite_url)
    subject = "Complete your KaryaHR joining KYC"
    text_body = (
        f"Hello {pj.full_name},\n\n"
        "You have been invited to complete your joining KYC on KaryaHR.\n"
        f"Expected date of joining: {pj.expected_doj.isoformat()}\n"
        f"This link expires on {expires}.\n\n"
        f"{invite_url}\n\n"
        "If you were not expecting this invitation, you can ignore this email.\n"
    )
    html_body = (
        f"<p>Hello {safe_name},</p>"
        "<p>You have been invited to complete your joining KYC on KaryaHR.</p>"
        f"<p>Expected date of joining: {pj.expected_doj.isoformat()}<br>"
        f"This link expires on {expires}.</p>"
        f'<p><a href="{safe_url}">Open your KYC form</a></p>'
        "<p>If you were not expecting this invitation, you can ignore this email.</p>"
    )
    result = await asyncio.to_thread(
        send_transactional_email,
        to_email=pj.email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )
    pj.invite_email_status = result.status
    pj.invite_email_error = result.error
    pj.invite_sent_at = datetime.now(UTC) if result.status in {"sent", "logged"} else None
    return invite_url


def verify_pre_joiner_invite_token(
    *,
    raw_token: str,
    expected_token_hash: str,
    token_expires_at: datetime,
    status: str,
    now: datetime,
) -> None:
    """BUG-107: Constant-time verification of Pre-Joiner invite token & 14-day expiry."""
    if status in {"converted", "withdrawn"}:
        raise ConflictError("Pre-joiner portal link is no longer active.", code="ALREADY_CONVERTED")
    supplied_hash = hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()
    if not hmac.compare_digest(supplied_hash, expected_token_hash):
        raise ForbiddenError(
            "Invalid Pre-Joiner portal invite token.",
            code="PRE_JOINER_TOKEN_INVALID",
        )
    if now >= token_expires_at:
        raise ForbiddenError(
            "Pre-Joiner portal invite link has expired. Please request a fresh invite from HR.",
            code="PRE_JOINER_TOKEN_EXPIRED",
        )


# ---------------------------------------------------------------------------
# 1. Pre-Joiner Self-Service KYC & 1-Click Convert to Employee
# ---------------------------------------------------------------------------
async def create_pre_joiner(
    session: AsyncSession, ctx: TenantContext, payload: PreJoinerCreateRequest
) -> PreJoinerResponse:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    expires_at = datetime.now(UTC) + timedelta(days=14)

    pj = PreJoiner(
        tenant_id=ctx.tenant_id,
        legal_entity_id=payload.legal_entity_id,
        branch_id=payload.branch_id,
        dept_id=payload.dept_id,
        designation_id=payload.designation_id,
        email=str(payload.email).lower(),
        full_name=payload.full_name.strip(),
        expected_doj=payload.expected_doj,
        portal_token_hash=token_hash,
        token_expires_at=expires_at,
        status="invited",
        submitted_data_jsonb={},
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(pj)
    await session.flush()
    invite_url = await deliver_pre_joiner_invite(pj, raw_token)
    await session.flush()
    return _pre_joiner_response(pj, invite_url=invite_url if pj.invite_email_status == "failed" else None)


async def list_pre_joiners(session: AsyncSession, ctx: TenantContext) -> list[PreJoinerResponse]:
    rows = (
        await session.execute(
            select(PreJoiner)
            .where(PreJoiner.tenant_id == ctx.tenant_id, PreJoiner.deleted_at.is_(None))
            .order_by(PreJoiner.expected_doj.asc())
        )
    ).scalars().all()
    return [_pre_joiner_response(p) for p in rows]


async def resend_pre_joiner_invite(
    session: AsyncSession, ctx: TenantContext, pre_joiner_id: uuid.UUID
) -> PreJoinerResponse:
    pj = (
        await session.execute(
            select(PreJoiner).where(
                PreJoiner.tenant_id == ctx.tenant_id,
                PreJoiner.id == pre_joiner_id,
                PreJoiner.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pj is None:
        raise NotFoundError("Pre-joiner record not found.")
    if pj.status in {"converted", "withdrawn"}:
        raise ConflictError("Pre-joiner portal link is no longer active.", code="ALREADY_CONVERTED")

    raw_token = secrets.token_urlsafe(32)
    pj.portal_token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    pj.token_expires_at = datetime.now(UTC) + timedelta(days=14)
    pj.updated_by = ctx.identity_id
    invite_url = await deliver_pre_joiner_invite(pj, raw_token)
    await session.flush()
    return _pre_joiner_response(pj, invite_url=invite_url if pj.invite_email_status == "failed" else None)


async def get_public_pre_joiner_portal(
    session: AsyncSession,
    pre_joiner_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    invite_token: str,
) -> PublicPreJoinerPortalResponse:
    await activate_auth_bootstrap(session)
    await activate_tenant_rls(session, tenant_id=tenant_id)
    pj = (
        await session.execute(
            select(PreJoiner).where(
                PreJoiner.tenant_id == tenant_id,
                PreJoiner.id == pre_joiner_id,
                PreJoiner.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pj is None:
        raise NotFoundError("Pre-joiner record not found.")
    verify_pre_joiner_invite_token(
        raw_token=invite_token,
        expected_token_hash=pj.portal_token_hash,
        token_expires_at=pj.token_expires_at,
        status=pj.status,
        now=datetime.now(UTC),
    )
    return PublicPreJoinerPortalResponse(
        id=pj.id,
        full_name=pj.full_name,
        email=pj.email,
        expected_doj=pj.expected_doj,
        status=pj.status,
        token_expires_at=pj.token_expires_at,
    )


async def submit_pre_joiner_kyc(
    session: AsyncSession,
    ctx: TenantContext,
    pre_joiner_id: uuid.UUID,
    payload: PreJoinerKycSubmitRequest,
) -> PreJoinerResponse:
    pj = (
        await session.execute(
            select(PreJoiner).where(
                PreJoiner.tenant_id == ctx.tenant_id,
                PreJoiner.id == pre_joiner_id,
                PreJoiner.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pj is None:
        raise NotFoundError("Pre-joiner record not found.")
    if pj.status == "converted":
        raise ConflictError("Pre-joiner has already been converted.", code="ALREADY_CONVERTED")
    if not payload.dpdp_consent:
        raise ValidationError(
            "DPDP consent is required before KYC details can be stored.",
            code="DPDP_CONSENT_REQUIRED",
        )
    submitted = dict(payload.submitted_data)
    submitted["dpdp_consent"] = True
    submitted["dpdp_notice_version"] = settings.dpdp_notice_version
    pj.submitted_data_jsonb = encrypt_kyc_payload(submitted)
    pj.status = "docs_submitted"
    pj.updated_by = ctx.identity_id
    await session.flush()
    return _pre_joiner_response(pj)


async def submit_public_pre_joiner_kyc(
    session: AsyncSession,
    pre_joiner_id: uuid.UUID,
    payload: PublicPreJoinerKycSubmitRequest,
) -> PublicPreJoinerKycResponse:
    """BUG-107 / REQ-ONB-001: Public token-authenticated Pre-Joiner KYC submission (no HR login required)."""
    await activate_auth_bootstrap(session)
    await activate_tenant_rls(session, tenant_id=payload.tenant_id)
    pj = (
        await session.execute(
            select(PreJoiner).where(
                PreJoiner.tenant_id == payload.tenant_id,
                PreJoiner.id == pre_joiner_id,
                PreJoiner.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pj is None:
        raise NotFoundError("Pre-joiner record not found.")

    verify_pre_joiner_invite_token(
        raw_token=payload.invite_token,
        expected_token_hash=pj.portal_token_hash,
        token_expires_at=pj.token_expires_at,
        status=pj.status,
        now=datetime.now(UTC),
    )
    if not payload.dpdp_consent:
        raise ValidationError(
            "DPDP consent is required before KYC details can be stored.",
            code="DPDP_CONSENT_REQUIRED",
        )
    submitted = dict(payload.submitted_data)
    submitted["dpdp_consent"] = True
    submitted["dpdp_notice_version"] = settings.dpdp_notice_version
    pj.submitted_data_jsonb = encrypt_kyc_payload(submitted)
    pj.status = "docs_submitted"
    await session.flush()
    return PublicPreJoinerKycResponse(id=pj.id, full_name=pj.full_name, status=pj.status)


async def convert_pre_joiner_to_employee(
    session: AsyncSession, ctx: TenantContext, pre_joiner_id: uuid.UUID
) -> PreJoinerResponse:
    pj = (
        await session.execute(
            select(PreJoiner).where(
                PreJoiner.tenant_id == ctx.tenant_id,
                PreJoiner.id == pre_joiner_id,
                PreJoiner.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pj is None:
        raise NotFoundError("Pre-joiner record not found.")
    if pj.status == "converted":
        raise ConflictError("Pre-joiner is already converted to an employee.", code="ALREADY_CONVERTED")

    sub_plain = decrypt_kyc_payload(dict(pj.submitted_data_jsonb or {}))
    name_parts = pj.full_name.strip().split(" ", 1)
    first_name = name_parts[0]
    last_name = name_parts[1] if len(name_parts) > 1 else "-"
    # BUG-107 / REQ-ONB-002: Generate Employee ID from configured entity series
    emp_code = await _next_emp_code(
        session,
        tenant_id=ctx.tenant_id,
        legal_entity_id=pj.legal_entity_id,
        employment_type="full_time",
    )

    # Provision ESS login Identity + TenantMembership + SELF Employee role assignment
    norm_email = pj.email.strip().lower()
    identity = (
        await session.execute(select(Identity).where(Identity.email == norm_email))
    ).scalar_one_or_none()
    if identity is None:
        identity = Identity(
            email=norm_email,
            full_name=pj.full_name.strip(),
            password_hash=hash_password(secrets.token_urlsafe(24)),
            mfa_enabled=False,
        )
        session.add(identity)
        await session.flush()

    membership = (
        await session.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.identity_id == identity.id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        membership = TenantMembership(
            tenant_id=ctx.tenant_id,
            identity_id=identity.id,
            status="active",
            auth_version=1,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(membership)
        await session.flush()

        emp_role = (
            await session.execute(
                select(Role).where(
                    Role.tenant_id == ctx.tenant_id,
                    Role.code == "employee",
                    Role.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if emp_role is not None:
            session.add(
                UserRoleAssignment(
                    tenant_id=ctx.tenant_id,
                    membership_id=membership.id,
                    role_id=emp_role.id,
                    data_scope=DataScope.SELF.value,
                    created_by=ctx.identity_id,
                    updated_by=ctx.identity_id,
                )
            )

    sub = sub_plain
    emp = Employee(
        tenant_id=ctx.tenant_id,
        legal_entity_id=pj.legal_entity_id,
        membership_id=membership.id,
        branch_id=pj.branch_id,
        dept_id=pj.dept_id,
        designation_id=pj.designation_id,
        emp_code=emp_code,
        first_name=first_name,
        last_name=last_name,
        work_email=norm_email,
        phone=str(sub["phone"]).strip() if sub.get("phone") else None,
        status="probation",
        doj=pj.expected_doj,
        probation_end_date=pj.expected_doj + timedelta(days=90),
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(emp)
    await session.flush()
    if sub.get("dpdp_consent"):
        session.add(
            DpdpConsent(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                notice_version=str(sub.get("dpdp_notice_version") or settings.dpdp_notice_version),
                consent_scope="kyc",
                accepted_at=datetime.now(UTC),
            )
        )

    # Carry over verified KYC & bank fields into encrypted EmployeeSensitiveData vault
    pan_raw = str(sub.get("pan") or "").strip().upper() or None
    bank_acc_raw = str(sub.get("bank_account") or "").strip() or None
    bank_ifsc_raw = str(sub.get("bank_ifsc") or "").strip().upper() or None
    aadhaar_last4 = extract_aadhaar_last4(str(sub["aadhaar"])) if sub.get("aadhaar") else None
    if any((pan_raw, bank_acc_raw, bank_ifsc_raw, aadhaar_last4, sub.get("uan"), sub.get("esic_no"))):
        session.add(
            EmployeeSensitiveData(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                pan_enc=encrypt_secret(pan_raw) if pan_raw else None,
                aadhaar_last4=aadhaar_last4,
                uan=str(sub["uan"]).strip() if sub.get("uan") else None,
                esic_no=str(sub["esic_no"]).strip() if sub.get("esic_no") else None,
                bank_account_enc=encrypt_secret(bank_acc_raw) if bank_acc_raw else None,
                bank_ifsc=bank_ifsc_raw,
                bank_name=str(sub["bank_name"]).strip() if sub.get("bank_name") else None,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )

    session.add(
        EmployeeJobHistory(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            effective_from=emp.doj,
            branch_id=emp.branch_id,
            dept_id=emp.dept_id,
            designation_id=emp.designation_id,
            change_reason="pre_joiner_conversion",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )

    for title, cat, offset in (
        ("Verify KYC, PAN & Bank Details", "HR", 1),
        ("Provision Laptop, Email & Access Badge", "IT", 1),
        ("Conduct Role Induction & First-Week Goals", "Manager", 5),
        ("Acknowledge Employee Handbook & POSH Policy", "Employee", 7),
    ):
        session.add(
            OnboardingTask(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                title=title,
                category=cat,
                due_date=emp.doj + timedelta(days=offset),
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )

    pj.status = "converted"
    pj.converted_employee_id = emp.id
    pj.updated_by = ctx.identity_id
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="onboarding.pre_joiner.converted",
        entity_type="pre_joiner",
        entity_id=pj.id,
        after_jsonb={"employee_id": str(emp.id), "emp_code": emp.emp_code},
    )
    await session.flush()
    return _pre_joiner_response(pj)


# ---------------------------------------------------------------------------
# 2. Onboarding Tasks & Asset Register
# ---------------------------------------------------------------------------
def _has_non_self_permission(grants: list[RoleGrantTuple], permission: str) -> bool:
    return any(
        permission in grant.permissions and grant.data_scope != DataScope.SELF for grant in grants
    )


async def _load_onboarding_employee(
    session: AsyncSession, ctx: TenantContext, employee_id: uuid.UUID
) -> Employee:
    employee = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id == employee_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if employee is None:
        raise NotFoundError("Employee not found.")
    return employee


async def _can_complete_onboarding_task(
    session: AsyncSession,
    ctx: TenantContext,
    task: OnboardingTask,
    employee: Employee,
) -> bool:
    if task.completed_at is not None:
        return False
    actor_emp_id, _direct_ids, _subtree_ids = await load_actor_reporting_sets(session, ctx)
    is_self = actor_emp_id is not None and actor_emp_id == employee.id
    grants = await load_actor_grants(session, ctx)
    if task.category == "Employee":
        if is_self:
            return True
        if not _has_non_self_permission(grants, "emp.edit"):
            return False
        return await actor_can_access_employee(session, ctx, employee, "emp.edit")

    if is_self:
        return False
    visible_ids = await list_visible_employee_ids(session, ctx, "emp.view")
    if employee.id not in visible_ids:
        return False
    is_reporting_manager = actor_emp_id is not None and employee.manager_id == actor_emp_id
    if is_reporting_manager:
        return True
    if not _has_non_self_permission(grants, "emp.edit"):
        return False
    return await actor_can_access_employee(session, ctx, employee, "emp.edit")


def _task_response(task: OnboardingTask, *, can_complete: bool) -> OnboardingTaskResponse:
    return OnboardingTaskResponse(
        id=task.id,
        employee_id=task.employee_id,
        title=task.title,
        category=task.category,
        due_date=task.due_date,
        completed_at=task.completed_at,
        can_complete=can_complete,
    )


async def list_onboarding_tasks(
    session: AsyncSession, ctx: TenantContext, employee_id: uuid.UUID | None = None
) -> list[OnboardingTaskResponse]:
    visible_ids = await list_visible_employee_ids(session, ctx, "emp.view")
    if employee_id is not None and employee_id not in visible_ids:
        raise ForbiddenError("You cannot view onboarding tasks for this employee.")
    if not visible_ids:
        return []

    stmt = select(OnboardingTask).where(
        OnboardingTask.tenant_id == ctx.tenant_id,
        OnboardingTask.deleted_at.is_(None),
        OnboardingTask.employee_id.in_(visible_ids),
    )
    if employee_id:
        stmt = stmt.where(OnboardingTask.employee_id == employee_id)
    rows = (await session.execute(stmt.order_by(OnboardingTask.due_date.asc()))).scalars().all()
    if not rows:
        return []
    employees = {
        emp.id: emp
        for emp in (
            await session.execute(
                select(Employee).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.id.in_({task.employee_id for task in rows}),
                )
            )
        ).scalars().all()
    }
    responses: list[OnboardingTaskResponse] = []
    for task in rows:
        employee = employees.get(task.employee_id)
        can_complete = False
        if employee is not None:
            can_complete = await _can_complete_onboarding_task(session, ctx, task, employee)
        responses.append(_task_response(task, can_complete=can_complete))
    return responses


async def complete_onboarding_task(
    session: AsyncSession, ctx: TenantContext, task_id: uuid.UUID
) -> OnboardingTaskResponse:
    task = (
        await session.execute(
            select(OnboardingTask).where(
                OnboardingTask.tenant_id == ctx.tenant_id,
                OnboardingTask.id == task_id,
                OnboardingTask.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError("Onboarding task not found.")
    employee = await _load_onboarding_employee(session, ctx, task.employee_id)
    if task.completed_at is not None:
        return _task_response(task, can_complete=False)
    if not await _can_complete_onboarding_task(session, ctx, task, employee):
        raise ForbiddenError("You cannot complete this onboarding task.")
    task.completed_at = datetime.now(UTC)
    task.updated_by = ctx.identity_id
    await session.flush()
    return _task_response(task, can_complete=False)


_SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,119}$")
_DEFAULT_ASSET_TYPES: tuple[tuple[str, str], ...] = (
    ("LAPTOP", "Laptop"),
    ("MONITOR", "Monitor"),
    ("MOBILE", "Mobile"),
    ("ID_CARD", "ID Card"),
    ("ACCESSORIES", "Accessories"),
)
_ACTIVE_EMPLOYEE_STATUSES = frozenset({"probation", "active", "notice"})


async def _ensure_default_asset_types(session: AsyncSession, ctx: TenantContext) -> None:
    existing = (
        await session.execute(
            select(AssetType.id).where(
                AssetType.tenant_id == ctx.tenant_id,
                AssetType.deleted_at.is_(None),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return
    for code, name in _DEFAULT_ASSET_TYPES:
        session.add(
            AssetType(
                tenant_id=ctx.tenant_id,
                code=code,
                name=name,
                is_active=True,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )
    await session.flush()


async def list_asset_types(session: AsyncSession, ctx: TenantContext) -> list[AssetTypeResponse]:
    await _ensure_default_asset_types(session, ctx)
    rows = (
        await session.execute(
            select(AssetType)
            .where(
                AssetType.tenant_id == ctx.tenant_id,
                AssetType.deleted_at.is_(None),
                AssetType.is_active.is_(True),
            )
            .order_by(AssetType.name)
        )
    ).scalars().all()
    return [AssetTypeResponse(id=row.id, code=row.code, name=row.name, is_active=row.is_active) for row in rows]


async def create_asset_type(
    session: AsyncSession, ctx: TenantContext, payload: AssetTypeCreateRequest
) -> AssetTypeResponse:
    await _ensure_default_asset_types(session, ctx)
    name = payload.name.strip()
    code = (payload.code or name).strip().upper().replace(" ", "_")
    if not re.fullmatch(r"[A-Z0-9_]{2,64}", code):
        raise ValidationError("Asset type code must be letters, numbers, or underscores.")
    dup = (
        await session.execute(
            select(AssetType).where(
                AssetType.tenant_id == ctx.tenant_id,
                AssetType.code == code,
                AssetType.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Asset type '{name}' already exists.", code="DUPLICATE_ASSET_TYPE")
    row = AssetType(
        tenant_id=ctx.tenant_id,
        code=code,
        name=name,
        is_active=True,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(row)
    await session.flush()
    return AssetTypeResponse(id=row.id, code=row.code, name=row.name, is_active=row.is_active)


async def _creator_names(
    session: AsyncSession, identity_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not identity_ids:
        return {}
    rows = (
        await session.execute(select(Identity).where(Identity.id.in_(identity_ids)))
    ).scalars().all()
    return {row.id: row.full_name for row in rows}


async def list_assets(session: AsyncSession, ctx: TenantContext) -> list[AssetResponse]:
    visible_ids = await list_visible_employee_ids(session, ctx, "emp.view")
    if not visible_ids:
        return []
    rows = (
        await session.execute(
            select(EmployeeAsset, Employee)
            .join(
                Employee,
                (Employee.id == EmployeeAsset.employee_id)
                & (Employee.tenant_id == EmployeeAsset.tenant_id),
            )
            .where(
                EmployeeAsset.tenant_id == ctx.tenant_id,
                EmployeeAsset.deleted_at.is_(None),
                EmployeeAsset.employee_id.in_(visible_ids),
            )
            .order_by(EmployeeAsset.issued_date.desc())
        )
    ).all()
    creators = await _creator_names(
        session, {a.created_by for a, _e in rows if a.created_by is not None}
    )
    return [
        AssetResponse(
            id=a.id,
            employee_id=a.employee_id,
            emp_code=e.emp_code,
            emp_name=f"{e.first_name} {e.last_name}".strip(),
            asset_type=a.asset_type,
            serial_no=a.serial_no,
            issued_date=a.issued_date,
            returned_date=a.returned_date,
            return_condition=a.return_condition,
            status=a.status,
            created_by_name=creators.get(a.created_by) if a.created_by else None,
        )
        for a, e in rows
    ]


async def issue_asset(
    session: AsyncSession, ctx: TenantContext, payload: AssetCreateRequest
) -> AssetResponse:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id, Employee.id == payload.employee_id
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")
    if emp.status not in _ACTIVE_EMPLOYEE_STATUSES:
        raise ValidationError("Assets can be assigned only to an active employee.")
    grants = await load_actor_grants(session, ctx)
    if not _has_non_self_permission(grants, "emp.edit"):
        raise ForbiddenError("You cannot issue assets for this employee.")
    if not await actor_can_access_employee(session, ctx, emp, "emp.edit"):
        raise ForbiddenError("You cannot issue assets for this employee.")

    serial = payload.serial_no.strip().upper()
    if not _SERIAL_RE.fullmatch(serial):
        raise ValidationError(
            "Serial number must be 2 to 120 letters, numbers, dots, slashes, underscores, or hyphens."
        )
    if payload.returned_date is not None and payload.returned_date < payload.issued_date:
        raise ValidationError("Return date must be on or after the issue date.")

    await _ensure_default_asset_types(session, ctx)
    asset_type = (
        await session.execute(
            select(AssetType).where(
                AssetType.tenant_id == ctx.tenant_id,
                AssetType.deleted_at.is_(None),
                AssetType.is_active.is_(True),
                (AssetType.name == payload.asset_type.strip())
                | (AssetType.code == payload.asset_type.strip().upper()),
            )
        )
    ).scalar_one_or_none()
    if asset_type is None:
        raise ValidationError("Select an asset type from the configured list.")

    dup = (
        await session.execute(
            select(EmployeeAsset.id).where(
                EmployeeAsset.tenant_id == ctx.tenant_id,
                EmployeeAsset.serial_no == serial,
                EmployeeAsset.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Serial number '{serial}' is already in use.", code="DUPLICATE_SERIAL")

    returned = payload.returned_date is not None
    asset = EmployeeAsset(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        asset_type=asset_type.name,
        serial_no=serial,
        issued_date=payload.issued_date,
        returned_date=payload.returned_date,
        status="returned" if returned else "issued",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(asset)
    await session.flush()
    creator = (
        await session.execute(select(Identity).where(Identity.id == ctx.identity_id))
    ).scalar_one_or_none()
    return AssetResponse(
        id=asset.id,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        asset_type=asset.asset_type,
        serial_no=asset.serial_no,
        issued_date=asset.issued_date,
        returned_date=asset.returned_date,
        return_condition=asset.return_condition,
        status=asset.status,
        created_by_name=creator.full_name if creator else None,
    )


async def return_asset(
    session: AsyncSession,
    ctx: TenantContext,
    asset_id: uuid.UUID,
    payload: AssetReturnRequest,
) -> AssetResponse:
    row = (
        await session.execute(
            select(EmployeeAsset, Employee)
            .join(
                Employee,
                (Employee.id == EmployeeAsset.employee_id)
                & (Employee.tenant_id == EmployeeAsset.tenant_id),
            )
            .where(EmployeeAsset.tenant_id == ctx.tenant_id, EmployeeAsset.id == asset_id)
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Asset record not found.")
    asset, emp = row
    grants = await load_actor_grants(session, ctx)
    if not _has_non_self_permission(grants, "emp.edit"):
        raise ForbiddenError("You cannot return this asset.")
    if not await actor_can_access_employee(session, ctx, emp, "emp.edit"):
        raise ForbiddenError("You cannot return this asset.")
    if payload.returned_date < asset.issued_date:
        raise ValidationError("Return date must be on or after the issue date.")
    asset.returned_date = payload.returned_date
    asset.return_condition = payload.return_condition
    asset.status = "returned" if payload.return_condition == "good" else payload.return_condition
    asset.updated_by = ctx.identity_id
    await session.flush()
    return AssetResponse(
        id=asset.id,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        asset_type=asset.asset_type,
        serial_no=asset.serial_no,
        issued_date=asset.issued_date,
        returned_date=asset.returned_date,
        return_condition=asset.return_condition,
        status=asset.status,
    )


# ---------------------------------------------------------------------------
# 3. Disciplinary & Compliance Records (HR Head & Company Owner ONLY)
# ---------------------------------------------------------------------------
async def list_disciplinary_records(
    session: AsyncSession, ctx: TenantContext
) -> list[DisciplinaryResponse]:
    grants = await load_actor_grants(session, ctx)
    assert_disciplinary_access({g.role_code for g in grants})

    rows = (
        await session.execute(
            select(EmployeeDisciplinaryRecord, Employee)
            .join(
                Employee,
                (Employee.id == EmployeeDisciplinaryRecord.employee_id)
                & (Employee.tenant_id == EmployeeDisciplinaryRecord.tenant_id),
            )
            .where(
                EmployeeDisciplinaryRecord.tenant_id == ctx.tenant_id,
                EmployeeDisciplinaryRecord.deleted_at.is_(None),
            )
            .order_by(EmployeeDisciplinaryRecord.incident_date.desc())
        )
    ).all()
    return [
        DisciplinaryResponse(
            id=d.id,
            employee_id=d.employee_id,
            emp_code=e.emp_code,
            emp_name=f"{e.first_name} {e.last_name}".strip(),
            record_type=d.record_type,
            incident_date=d.incident_date,
            summary=d.summary,
            status=d.status,
            created_at=d.created_at,
        )
        for d, e in rows
    ]


async def create_disciplinary_record(
    session: AsyncSession, ctx: TenantContext, payload: DisciplinaryCreateRequest
) -> DisciplinaryResponse:
    grants = await load_actor_grants(session, ctx)
    assert_disciplinary_access({g.role_code for g in grants})

    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id, Employee.id == payload.employee_id
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    rec = EmployeeDisciplinaryRecord(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        recorded_by_membership_id=ctx.membership_id,
        record_type=payload.record_type,
        incident_date=payload.incident_date,
        summary=payload.summary.strip(),
        attachment_s3_key=payload.attachment_s3_key,
        status="open",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(rec)
    await session.flush()
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="disciplinary.record.created",
        entity_type="employee_disciplinary_record",
        entity_id=rec.id,
        after_jsonb={"record_type": rec.record_type},
    )
    return DisciplinaryResponse(
        id=rec.id,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        record_type=rec.record_type,
        incident_date=rec.incident_date,
        summary=rec.summary,
        status=rec.status,
        created_at=rec.created_at,
    )


# ---------------------------------------------------------------------------
# 4. Bulk Rotational Shift Rosters, Exit Clearances & Letter Templates
# ---------------------------------------------------------------------------
async def upsert_shift_rosters_bulk(
    session: AsyncSession, ctx: TenantContext, payload: ShiftRosterBulkRequest
) -> list[ShiftRosterResponse]:
    out: list[ShiftRosterResponse] = []
    for entry in payload.entries:
        existing = (
            await session.execute(
                select(ShiftRoster).where(
                    ShiftRoster.tenant_id == ctx.tenant_id,
                    ShiftRoster.employee_id == entry.employee_id,
                    ShiftRoster.roster_date == entry.roster_date,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            rec = ShiftRoster(
                tenant_id=ctx.tenant_id,
                employee_id=entry.employee_id,
                shift_id=entry.shift_id,
                roster_date=entry.roster_date,
                is_weekly_off=entry.is_weekly_off,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
            session.add(rec)
        else:
            rec = existing
            rec.shift_id = entry.shift_id
            rec.is_weekly_off = entry.is_weekly_off
            rec.deleted_at = None
            rec.updated_by = ctx.identity_id
        await session.flush()
        out.append(
            ShiftRosterResponse(
                id=rec.id,
                employee_id=rec.employee_id,
                shift_id=rec.shift_id,
                roster_date=rec.roster_date,
                is_weekly_off=rec.is_weekly_off,
            )
        )
    return out


async def list_shift_rosters(
    session: AsyncSession,
    ctx: TenantContext,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[ShiftRosterResponse]:
    stmt = select(ShiftRoster).where(
        ShiftRoster.tenant_id == ctx.tenant_id, ShiftRoster.deleted_at.is_(None)
    )
    if date_from:
        stmt = stmt.where(ShiftRoster.roster_date >= date_from)
    if date_to:
        stmt = stmt.where(ShiftRoster.roster_date <= date_to)
    rows = (await session.execute(stmt.order_by(ShiftRoster.roster_date.asc()))).scalars().all()
    return [
        ShiftRosterResponse(
            id=r.id,
            employee_id=r.employee_id,
            shift_id=r.shift_id,
            roster_date=r.roster_date,
            is_weekly_off=r.is_weekly_off,
        )
        for r in rows
    ]


async def ensure_and_list_exit_clearances(
    session: AsyncSession, ctx: TenantContext, exit_request_id: uuid.UUID
) -> list[ExitClearanceResponse]:
    rows = list(
        (
            await session.execute(
                select(ExitClearance).where(
                    ExitClearance.tenant_id == ctx.tenant_id,
                    ExitClearance.exit_request_id == exit_request_id,
                    ExitClearance.deleted_at.is_(None),
                )
            )
        ).scalars().all()
    )
    existing_depts = {r.department for r in rows}
    for dept in ("Manager", "IT", "Finance", "HR"):
        if dept not in existing_depts:
            clr = ExitClearance(
                tenant_id=ctx.tenant_id,
                exit_request_id=exit_request_id,
                department=dept,
                status="pending",
                recovery_amount=Decimal("0.00"),
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
            session.add(clr)
            rows.append(clr)
    await session.flush()
    return [
        ExitClearanceResponse(
            id=r.id,
            exit_request_id=r.exit_request_id,
            department=r.department,
            status=r.status,
            recovery_amount=r.recovery_amount,
            remarks=r.remarks,
            acted_at=r.acted_at,
        )
        for r in rows
    ]


async def act_on_exit_clearance(
    session: AsyncSession,
    ctx: TenantContext,
    clearance_id: uuid.UUID,
    payload: ExitClearanceActionRequest,
) -> ExitClearanceResponse:
    clr = (
        await session.execute(
            select(ExitClearance).where(
                ExitClearance.tenant_id == ctx.tenant_id, ExitClearance.id == clearance_id
            )
        )
    ).scalar_one_or_none()
    if clr is None:
        raise NotFoundError("Exit clearance item not found.")
    clr.status = payload.status
    clr.recovery_amount = payload.recovery_amount
    clr.remarks = payload.remarks
    clr.approver_membership_id = ctx.membership_id
    clr.acted_at = datetime.now(UTC)
    clr.updated_by = ctx.identity_id
    await session.flush()
    return ExitClearanceResponse(
        id=clr.id,
        exit_request_id=clr.exit_request_id,
        department=clr.department,
        status=clr.status,
        recovery_amount=clr.recovery_amount,
        remarks=clr.remarks,
        acted_at=clr.acted_at,
    )


async def upsert_letter_template(
    session: AsyncSession, ctx: TenantContext, payload: LetterTemplateCreateRequest
) -> LetterTemplateResponse:
    existing = (
        await session.execute(
            select(LetterTemplate).where(
                LetterTemplate.tenant_id == ctx.tenant_id,
                LetterTemplate.legal_entity_id == payload.legal_entity_id,
                LetterTemplate.template_code == payload.template_code,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        tpl = LetterTemplate(
            tenant_id=ctx.tenant_id,
            legal_entity_id=payload.legal_entity_id,
            template_code=payload.template_code,
            name=payload.name.strip(),
            body_template=payload.body_template,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(tpl)
    else:
        tpl = existing
        tpl.name = payload.name.strip()
        tpl.body_template = payload.body_template
        tpl.deleted_at = None
        tpl.updated_by = ctx.identity_id
    await session.flush()
    return LetterTemplateResponse(
        id=tpl.id,
        legal_entity_id=tpl.legal_entity_id,
        template_code=tpl.template_code,
        name=tpl.name,
        body_template=tpl.body_template,
        is_active=tpl.is_active,
    )


async def list_letter_templates(
    session: AsyncSession, ctx: TenantContext
) -> list[LetterTemplateResponse]:
    rows = (
        await session.execute(
            select(LetterTemplate).where(
                LetterTemplate.tenant_id == ctx.tenant_id, LetterTemplate.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    return [
        LetterTemplateResponse(
            id=t.id,
            legal_entity_id=t.legal_entity_id,
            template_code=t.template_code,
            name=t.name,
            body_template=t.body_template,
            is_active=t.is_active,
        )
        for t in rows
    ]
