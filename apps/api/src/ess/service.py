"""ESS Portal Service: Targeting, Profile Changes, Unified Requests, Policies, Directory & HR Queries."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.models import AttendanceRegularization
from src.core.config import settings
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.core.security import encrypt_secret
from src.employees.models import DpdpConsent, Employee, EmployeeContactNominee, EmployeeSensitiveData
from src.ess.models import (
    Announcement,
    EmployeeProfileChangeRequest,
    HrQuery,
    PolicyAcknowledgment,
    PolicyDocument,
)
from src.ess.schemas import (
    AnnouncementCreateRequest,
    AnnouncementResponse,
    DirectoryMemberResponse,
    DpdpConsentCreateRequest,
    DpdpConsentResponse,
    HrQueryCreateRequest,
    HrQueryReplyRequest,
    HrQueryResponse,
    HrQueryStatusUpdateRequest,
    InstantProfileUpdateRequest,
    MyRequestTimelineItem,
    PolicyAckComplianceResponse,
    PolicyCreateRequest,
    PolicyResponse,
    ProfileChangeCreateRequest,
    ProfileChangeResponse,
    ProfileChangeReviewRequest,
)
from src.exits.models import ExitRequest
from src.identity.dependencies import (
    actor_can_access_employee,
    list_visible_employee_ids,
    load_actor_grants,
)
from src.identity.service import write_audit_log
from src.leave.models import LeaveRequest
from src.notifications.service import dispatch_notification
from src.org.models import Branch, Department, Designation

SENSITIVE_PROFILE_FIELDS: frozenset[str] = frozenset(
    {"first_name", "last_name", "pan", "bank_account", "bank_ifsc", "bank_name", "uan", "esic_no"}
)


def matches_target_scope(
    target_scope_jsonb: dict[str, Any] | None,
    *,
    legal_entity_id: uuid.UUID,
    branch_id: uuid.UUID,
    dept_id: uuid.UUID,
) -> bool:
    """Evaluate Announcement / Policy targeting scope (all | entity | branch | dept)."""
    cfg = target_scope_jsonb or {"scope": "all"}
    scope = str(cfg.get("scope", "all")).lower()
    if scope == "all":
        return True
    ids = {str(x) for x in cfg.get("ids", [])}
    if not ids:
        return True
    if scope == "entity":
        return str(legal_entity_id) in ids
    if scope == "branch":
        return str(branch_id) in ids
    if scope == "dept":
        return str(dept_id) in ids
    return False


async def _get_actor_emp_optional(session: AsyncSession, ctx: TenantContext) -> Employee | None:
    return (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def _get_actor_emp(session: AsyncSession, ctx: TenantContext) -> Employee:
    emp = await _get_actor_emp_optional(session, ctx)
    if emp is None:
        raise NotFoundError("No employee profile linked to your workspace membership.")
    return emp


# ---------------------------------------------------------------------------
# 1. Profile Self-Updates (Instant vs. Approval-Gated)
# ---------------------------------------------------------------------------
async def apply_instant_profile_update(
    session: AsyncSession, ctx: TenantContext, payload: InstantProfileUpdateRequest
) -> dict[str, str]:
    emp = await _get_actor_emp(session, ctx)
    if payload.phone is not None:
        emp.phone = payload.phone.strip()
        emp.updated_by = ctx.identity_id

    if payload.emergency_contact_name and payload.emergency_contact_relation:
        existing = (
            await session.execute(
                select(EmployeeContactNominee).where(
                    EmployeeContactNominee.tenant_id == ctx.tenant_id,
                    EmployeeContactNominee.employee_id == emp.id,
                    EmployeeContactNominee.record_type == "emergency",
                    EmployeeContactNominee.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                EmployeeContactNominee(
                    tenant_id=ctx.tenant_id,
                    employee_id=emp.id,
                    record_type="emergency",
                    name=payload.emergency_contact_name.strip(),
                    relation=payload.emergency_contact_relation.strip(),
                    phone=(payload.emergency_contact_phone or "").strip() or None,
                    created_by=ctx.identity_id,
                    updated_by=ctx.identity_id,
                )
            )
        else:
            existing.name = payload.emergency_contact_name.strip()
            existing.relation = payload.emergency_contact_relation.strip()
            existing.phone = (payload.emergency_contact_phone or "").strip() or None
            existing.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="ess.profile.instant_updated",
        entity_type="employee",
        entity_id=emp.id,
    )
    await session.flush()
    return {"status": "updated"}


async def submit_profile_change_request(
    session: AsyncSession, ctx: TenantContext, payload: ProfileChangeCreateRequest
) -> ProfileChangeResponse:
    emp = await _get_actor_emp(session, ctx)
    if not payload.proposed_values:
        raise ValidationError("proposed_values cannot be empty.")

    req = EmployeeProfileChangeRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        field_group=payload.field_group,
        proposed_values_jsonb=dict(payload.proposed_values),
        supporting_doc_s3_key=payload.supporting_doc_s3_key,
        status="pending",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(req)
    await session.flush()
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="ess.profile_change.submitted",
        entity_type="employee_profile_change_request",
        entity_id=req.id,
        after_jsonb={"field_group": req.field_group},
    )
    return ProfileChangeResponse(
        id=req.id,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        field_group=req.field_group,
        proposed_values=dict(req.proposed_values_jsonb),
        supporting_doc_s3_key=req.supporting_doc_s3_key,
        status=req.status,
        remarks=req.remarks,
        created_at=req.created_at,
        reviewed_at=req.reviewed_at,
    )


async def list_profile_change_requests(
    session: AsyncSession, ctx: TenantContext
) -> list[ProfileChangeResponse]:
    grants = await load_actor_grants(session, ctx)
    is_hr = any("emp.edit" in g.permissions and g.data_scope.value != "SELF" for g in grants)

    stmt = (
        select(EmployeeProfileChangeRequest, Employee)
        .join(
            Employee,
            (Employee.id == EmployeeProfileChangeRequest.employee_id)
            & (Employee.tenant_id == EmployeeProfileChangeRequest.tenant_id),
        )
        .where(
            EmployeeProfileChangeRequest.tenant_id == ctx.tenant_id,
            EmployeeProfileChangeRequest.deleted_at.is_(None),
        )
        .order_by(EmployeeProfileChangeRequest.created_at.desc())
    )
    if not is_hr:
        emp = await _get_actor_emp_optional(session, ctx)
        if emp is None:
            return []
        stmt = stmt.where(EmployeeProfileChangeRequest.employee_id == emp.id)

    rows = (await session.execute(stmt)).all()
    return [
        ProfileChangeResponse(
            id=r.id,
            employee_id=r.employee_id,
            emp_code=e.emp_code,
            emp_name=f"{e.first_name} {e.last_name}".strip(),
            field_group=r.field_group,
            proposed_values=dict(r.proposed_values_jsonb or {}),
            supporting_doc_s3_key=r.supporting_doc_s3_key,
            status=r.status,
            remarks=r.remarks,
            created_at=r.created_at,
            reviewed_at=r.reviewed_at,
        )
        for r, e in rows
    ]


async def review_profile_change_request(
    session: AsyncSession,
    ctx: TenantContext,
    request_id: uuid.UUID,
    payload: ProfileChangeReviewRequest,
) -> ProfileChangeResponse:
    row = (
        await session.execute(
            select(EmployeeProfileChangeRequest, Employee)
            .join(
                Employee,
                (Employee.id == EmployeeProfileChangeRequest.employee_id)
                & (Employee.tenant_id == EmployeeProfileChangeRequest.tenant_id),
            )
            .where(
                EmployeeProfileChangeRequest.tenant_id == ctx.tenant_id,
                EmployeeProfileChangeRequest.id == request_id,
                EmployeeProfileChangeRequest.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Profile change request not found.")
    req, emp = row
    if req.status != "pending":
        raise ConflictError("Profile change request has already been reviewed.", code="ALREADY_REVIEWED")

    if emp.membership_id is not None and emp.membership_id == ctx.membership_id:
        raise ForbiddenError(
            "Cannot self-approve your own sensitive profile change.",
            code="SELF_APPROVAL_BLOCKED",
        )

    req.status = payload.decision
    req.remarks = payload.remarks
    req.reviewed_by_membership_id = ctx.membership_id
    req.reviewed_at = datetime.now(UTC)
    req.updated_by = ctx.identity_id

    if payload.decision == "approved":
        vals = dict(req.proposed_values_jsonb or {})
        if req.field_group == "legal_name":
            if vals.get("first_name"):
                emp.first_name = str(vals["first_name"]).strip()
            if vals.get("last_name"):
                emp.last_name = str(vals["last_name"]).strip()
            emp.updated_by = ctx.identity_id
        else:
            sens = (
                await session.execute(
                    select(EmployeeSensitiveData).where(
                        EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                        EmployeeSensitiveData.employee_id == emp.id,
                    )
                )
            ).scalar_one_or_none()
            if sens is None:
                sens = EmployeeSensitiveData(tenant_id=ctx.tenant_id, employee_id=emp.id)
                session.add(sens)
            if req.field_group == "pan" and vals.get("pan"):
                sens.pan_enc = encrypt_secret(str(vals["pan"]).strip().upper())
            elif req.field_group == "bank_account":
                if vals.get("bank_account"):
                    sens.bank_account_enc = encrypt_secret(str(vals["bank_account"]).strip())
                if vals.get("bank_ifsc"):
                    sens.bank_ifsc = str(vals["bank_ifsc"]).strip().upper()
                if vals.get("bank_name"):
                    sens.bank_name = str(vals["bank_name"]).strip()
            elif req.field_group == "statutory_ids":
                if vals.get("uan"):
                    sens.uan = str(vals["uan"]).strip()
                if vals.get("esic_no"):
                    sens.esic_no = str(vals["esic_no"]).strip()

    if emp.membership_id is not None:
        await dispatch_notification(
            session=session,
            tenant_id=ctx.tenant_id,
            recipient_membership_id=emp.membership_id,
            event_type=f"profile_change.{payload.decision}",
            title=f"Profile change {payload.decision}",
            body=f"Your {req.field_group.replace('_', ' ')} update request was {payload.decision}.",
            payload={"request_id": str(req.id)},
            send_email=True,
        )

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action=f"ess.profile_change.{payload.decision}",
        entity_type="employee_profile_change_request",
        entity_id=req.id,
    )
    await session.flush()
    return ProfileChangeResponse(
        id=req.id,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        field_group=req.field_group,
        proposed_values=dict(req.proposed_values_jsonb or {}),
        supporting_doc_s3_key=req.supporting_doc_s3_key,
        status=req.status,
        remarks=req.remarks,
        created_at=req.created_at,
        reviewed_at=req.reviewed_at,
    )


# ---------------------------------------------------------------------------
# 2. Unified My Requests Tracker & Privacy-Safe Directory
# ---------------------------------------------------------------------------
async def list_my_requests(
    session: AsyncSession, ctx: TenantContext
) -> list[MyRequestTimelineItem]:
    emp = await _get_actor_emp_optional(session, ctx)
    if emp is None:
        return []

    items: list[MyRequestTimelineItem] = []

    leaves = (
        await session.execute(
            select(LeaveRequest).where(
                LeaveRequest.tenant_id == ctx.tenant_id,
                LeaveRequest.employee_id == emp.id,
                LeaveRequest.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for lr in leaves:
        items.append(
            MyRequestTimelineItem(
                request_id=lr.id,
                category="leave",
                title=f"Leave ({lr.start_date} to {lr.end_date})",
                subtitle=f"{lr.chargeable_days} chargeable day(s)",
                status=lr.status,
                submitted_at=lr.created_at,
            )
        )

    regs = (
        await session.execute(
            select(AttendanceRegularization).where(
                AttendanceRegularization.tenant_id == ctx.tenant_id,
                AttendanceRegularization.employee_id == emp.id,
                AttendanceRegularization.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for rg in regs:
        items.append(
            MyRequestTimelineItem(
                request_id=rg.id,
                category="attendance_regularization",
                title=f"Attendance Regularization ({rg.work_date})",
                subtitle=rg.reason[:120],
                status=rg.approval_status,
                submitted_at=rg.created_at,
            )
        )

    prof_reqs = (
        await session.execute(
            select(EmployeeProfileChangeRequest).where(
                EmployeeProfileChangeRequest.tenant_id == ctx.tenant_id,
                EmployeeProfileChangeRequest.employee_id == emp.id,
                EmployeeProfileChangeRequest.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for pr in prof_reqs:
        items.append(
            MyRequestTimelineItem(
                request_id=pr.id,
                category="profile_change",
                title=f"Profile Change: {pr.field_group.replace('_', ' ').title()}",
                subtitle=pr.remarks or "Submitted for HR verification",
                status=pr.status,
                submitted_at=pr.created_at,
            )
        )

    exits = (
        await session.execute(
            select(ExitRequest).where(
                ExitRequest.tenant_id == ctx.tenant_id,
                ExitRequest.employee_id == emp.id,
                ExitRequest.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for ex in exits:
        items.append(
            MyRequestTimelineItem(
                request_id=ex.id,
                category="exit",
                title=f"Separation ({ex.separation_type.replace('_', ' ').title()})",
                subtitle=f"LWD: {(ex.approved_lwd or ex.calculated_lwd).isoformat()}",
                status=ex.status,
                submitted_at=ex.created_at,
            )
        )

    items.sort(key=lambda item: item.submitted_at, reverse=True)
    return items


async def list_privacy_safe_directory(
    session: AsyncSession, ctx: TenantContext, search: str | None = None
) -> list[DirectoryMemberResponse]:
    """Return privacy-safe org directory strictly omitting CTC, bank, PAN, Aadhaar, and DOB."""
    stmt = (
        select(Employee, Branch.name, Department.name, Designation.name)
        .join(Branch, (Branch.id == Employee.branch_id) & (Branch.tenant_id == Employee.tenant_id))
        .join(Department, (Department.id == Employee.dept_id) & (Department.tenant_id == Employee.tenant_id))
        .join(
            Designation,
            (Designation.id == Employee.designation_id) & (Designation.tenant_id == Employee.tenant_id),
        )
        .where(
            Employee.tenant_id == ctx.tenant_id,
            Employee.status.in_(["probation", "active", "notice"]),
            Employee.deleted_at.is_(None),
        )
        .order_by(Employee.first_name.asc(), Employee.last_name.asc())
    )
    from src.identity.dependencies import list_visible_employee_ids, load_actor_grants
    from src.identity.rbac import DataScope

    grants = await load_actor_grants(session, ctx)
    tenant_wide = any(g.data_scope == DataScope.TENANT_ALL and "org.view" in g.permissions for g in grants)
    visible_ids = None if tenant_wide else await list_visible_employee_ids(session, ctx, "emp.view")
    rows = (await session.execute(stmt)).all()
    q = (search or "").strip().lower()
    results: list[DirectoryMemberResponse] = []
    for emp, branch_name, dept_name, desig_name in rows:
        if visible_ids is not None and emp.id not in visible_ids:
            continue
        full_name = f"{emp.first_name} {emp.last_name}".strip()
        if q and not any(
            q in text_val.lower()
            for text_val in (full_name, emp.emp_code, emp.work_email, dept_name, desig_name, branch_name)
        ):
            continue
        results.append(
            DirectoryMemberResponse(
                id=emp.id,
                emp_code=emp.emp_code,
                full_name=full_name,
                work_email=emp.work_email,
                branch_name=branch_name,
                dept_name=dept_name,
                designation_name=desig_name,
                manager_id=emp.manager_id,
                status=emp.status,
            )
        )
    return results


# ---------------------------------------------------------------------------
# 3. Announcements & Policies/SOPs Library (with Read-Ack Tracking)
# ---------------------------------------------------------------------------
async def create_announcement(
    session: AsyncSession, ctx: TenantContext, payload: AnnouncementCreateRequest
) -> AnnouncementResponse:
    ann = Announcement(
        tenant_id=ctx.tenant_id,
        title=payload.title.strip(),
        content=payload.content.strip(),
        target_scope_jsonb=payload.target_scope.model_dump(),
        is_pinned=payload.is_pinned,
        expires_at=payload.expires_at,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(ann)
    await session.flush()
    return AnnouncementResponse(
        id=ann.id,
        title=ann.title,
        content=ann.content,
        target_scope=dict(ann.target_scope_jsonb),
        is_pinned=ann.is_pinned,
        published_at=ann.published_at,
        expires_at=ann.expires_at,
    )


async def list_announcements(
    session: AsyncSession, ctx: TenantContext
) -> list[AnnouncementResponse]:
    emp = await _get_actor_emp_optional(session, ctx)
    now = datetime.now(UTC)
    rows = (
        await session.execute(
            select(Announcement)
            .where(
                Announcement.tenant_id == ctx.tenant_id,
                Announcement.deleted_at.is_(None),
                (Announcement.expires_at.is_(None)) | (Announcement.expires_at >= now),
            )
            .order_by(Announcement.is_pinned.desc(), Announcement.published_at.desc())
        )
    ).scalars().all()

    out: list[AnnouncementResponse] = []
    for ann in rows:
        if emp is not None and not matches_target_scope(
            ann.target_scope_jsonb,
            legal_entity_id=emp.legal_entity_id,
            branch_id=emp.branch_id,
            dept_id=emp.dept_id,
        ):
            continue
        out.append(
            AnnouncementResponse(
                id=ann.id,
                title=ann.title,
                content=ann.content,
                target_scope=dict(ann.target_scope_jsonb or {}),
                is_pinned=ann.is_pinned,
                published_at=ann.published_at,
                expires_at=ann.expires_at,
            )
        )
    return out


async def create_policy(
    session: AsyncSession, ctx: TenantContext, payload: PolicyCreateRequest
) -> PolicyResponse:
    pol = PolicyDocument(
        tenant_id=ctx.tenant_id,
        title=payload.title.strip(),
        category=payload.category.strip(),
        version_label=payload.version_label.strip(),
        content_or_s3_key=payload.content_or_s3_key.strip(),
        target_scope_jsonb=payload.target_scope.model_dump(),
        requires_ack=payload.requires_ack,
        is_active=True,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(pol)
    await session.flush()
    return PolicyResponse(
        id=pol.id,
        title=pol.title,
        category=pol.category,
        version_label=pol.version_label,
        content_or_s3_key=pol.content_or_s3_key,
        target_scope=dict(pol.target_scope_jsonb),
        requires_ack=pol.requires_ack,
        acknowledged=False,
        acknowledged_at=None,
    )


async def list_policies(session: AsyncSession, ctx: TenantContext) -> list[PolicyResponse]:
    emp = await _get_actor_emp_optional(session, ctx)
    rows = (
        await session.execute(
            select(PolicyDocument)
            .where(
                PolicyDocument.tenant_id == ctx.tenant_id,
                PolicyDocument.is_active.is_(True),
                PolicyDocument.deleted_at.is_(None),
            )
            .order_by(PolicyDocument.created_at.desc())
        )
    ).scalars().all()

    acks_by_policy: dict[uuid.UUID, datetime] = {}
    if emp is not None:
        ack_rows = (
            await session.execute(
                select(PolicyAcknowledgment).where(
                    PolicyAcknowledgment.tenant_id == ctx.tenant_id,
                    PolicyAcknowledgment.employee_id == emp.id,
                )
            )
        ).scalars().all()
        acks_by_policy = {a.policy_id: a.acknowledged_at for a in ack_rows}

    out: list[PolicyResponse] = []
    for pol in rows:
        if emp is not None and not matches_target_scope(
            pol.target_scope_jsonb,
            legal_entity_id=emp.legal_entity_id,
            branch_id=emp.branch_id,
            dept_id=emp.dept_id,
        ):
            continue
        ack_ts = acks_by_policy.get(pol.id)
        out.append(
            PolicyResponse(
                id=pol.id,
                title=pol.title,
                category=pol.category,
                version_label=pol.version_label,
                content_or_s3_key=pol.content_or_s3_key,
                target_scope=dict(pol.target_scope_jsonb or {}),
                requires_ack=pol.requires_ack,
                acknowledged=ack_ts is not None,
                acknowledged_at=ack_ts,
            )
        )
    return out


async def acknowledge_policy(
    session: AsyncSession,
    ctx: TenantContext,
    policy_id: uuid.UUID,
    ip_address: str | None,
) -> PolicyResponse:
    emp = await _get_actor_emp(session, ctx)
    pol = (
        await session.execute(
            select(PolicyDocument).where(
                PolicyDocument.tenant_id == ctx.tenant_id,
                PolicyDocument.id == policy_id,
                PolicyDocument.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pol is None:
        raise NotFoundError("Policy document not found.")

    existing = (
        await session.execute(
            select(PolicyAcknowledgment).where(
                PolicyAcknowledgment.tenant_id == ctx.tenant_id,
                PolicyAcknowledgment.policy_id == pol.id,
                PolicyAcknowledgment.employee_id == emp.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = PolicyAcknowledgment(
            tenant_id=ctx.tenant_id,
            policy_id=pol.id,
            employee_id=emp.id,
            ip_address=ip_address,
        )
        session.add(existing)
        await session.flush()

    return PolicyResponse(
        id=pol.id,
        title=pol.title,
        category=pol.category,
        version_label=pol.version_label,
        content_or_s3_key=pol.content_or_s3_key,
        target_scope=dict(pol.target_scope_jsonb or {}),
        requires_ack=pol.requires_ack,
        acknowledged=True,
        acknowledged_at=existing.acknowledged_at,
    )


async def get_policy_ack_compliance(
    session: AsyncSession, ctx: TenantContext, policy_id: uuid.UUID
) -> PolicyAckComplianceResponse:
    pol = (
        await session.execute(
            select(PolicyDocument).where(
                PolicyDocument.tenant_id == ctx.tenant_id,
                PolicyDocument.id == policy_id,
                PolicyDocument.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pol is None:
        raise NotFoundError("Policy document not found.")

    emps = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.status.in_(["probation", "active", "notice"]),
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    eligible = [
        e
        for e in emps
        if matches_target_scope(
            pol.target_scope_jsonb,
            legal_entity_id=e.legal_entity_id,
            branch_id=e.branch_id,
            dept_id=e.dept_id,
        )
    ]

    ack_rows = (
        await session.execute(
            select(PolicyAcknowledgment, Employee)
            .join(
                Employee,
                (Employee.id == PolicyAcknowledgment.employee_id)
                & (Employee.tenant_id == PolicyAcknowledgment.tenant_id),
            )
            .where(
                PolicyAcknowledgment.tenant_id == ctx.tenant_id,
                PolicyAcknowledgment.policy_id == pol.id,
            )
        )
    ).all()

    acked_list = [
        {
            "employee_id": str(e.id),
            "emp_code": e.emp_code,
            "emp_name": f"{e.first_name} {e.last_name}".strip(),
            "acknowledged_at": a.acknowledged_at.isoformat(),
        }
        for a, e in ack_rows
    ]
    total_el = len(eligible)
    ack_cnt = len(acked_list)
    return PolicyAckComplianceResponse(
        policy_id=pol.id,
        title=pol.title,
        total_eligible=total_el,
        acknowledged_count=ack_cnt,
        pending_count=max(0, total_el - ack_cnt),
        acknowledged_employees=acked_list,
    )


# ---------------------------------------------------------------------------
# 4. Lightweight HR Query Tickets (Open -> In Progress -> Resolved)
# ---------------------------------------------------------------------------
async def create_hr_query(
    session: AsyncSession, ctx: TenantContext, payload: HrQueryCreateRequest
) -> HrQueryResponse:
    emp = await _get_actor_emp(session, ctx)
    short_code = str(uuid.uuid4())[:6].upper()
    ticket_no = f"HRQ-{datetime.now(UTC).year}-{short_code}"

    q = HrQuery(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        ticket_no=ticket_no,
        category=payload.category,
        subject=payload.subject.strip(),
        status="open",
        messages_jsonb=[
            {
                "sender_membership_id": str(ctx.membership_id),
                "sender_name": f"{emp.first_name} {emp.last_name}".strip(),
                "message": payload.message.strip(),
                "sent_at": datetime.now(UTC).isoformat(),
            }
        ],
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(q)
    await session.flush()
    return HrQueryResponse(
        id=q.id,
        ticket_no=q.ticket_no,
        employee_id=emp.id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        category=q.category,
        subject=q.subject,
        status=q.status,
        messages=list(q.messages_jsonb),
        created_at=q.created_at,
        resolved_at=q.resolved_at,
    )


async def _visible_hr_query_employee_ids(
    session: AsyncSession, ctx: TenantContext
) -> set[uuid.UUID]:
    visible = await list_visible_employee_ids(session, ctx, "emp.edit")
    visible |= await list_visible_employee_ids(session, ctx, "emp.view")
    actor = await _get_actor_emp_optional(session, ctx)
    if actor is not None:
        visible.add(actor.id)
    return visible


async def list_hr_queries(session: AsyncSession, ctx: TenantContext) -> list[HrQueryResponse]:
    visible_ids = await _visible_hr_query_employee_ids(session, ctx)
    if not visible_ids:
        return []

    stmt = (
        select(HrQuery, Employee)
        .join(
            Employee,
            (Employee.id == HrQuery.employee_id) & (Employee.tenant_id == HrQuery.tenant_id),
        )
        .where(
            HrQuery.tenant_id == ctx.tenant_id,
            HrQuery.deleted_at.is_(None),
            HrQuery.employee_id.in_(visible_ids),
        )
        .order_by(HrQuery.created_at.desc())
    )

    rows = (await session.execute(stmt)).all()
    return [
        HrQueryResponse(
            id=q.id,
            ticket_no=q.ticket_no,
            employee_id=q.employee_id,
            emp_code=e.emp_code,
            emp_name=f"{e.first_name} {e.last_name}".strip(),
            category=q.category,
            subject=q.subject,
            status=q.status,
            messages=list(q.messages_jsonb or []),
            created_at=q.created_at,
            resolved_at=q.resolved_at,
        )
        for q, e in rows
    ]


async def reply_to_hr_query(
    session: AsyncSession,
    ctx: TenantContext,
    query_id: uuid.UUID,
    payload: HrQueryReplyRequest,
) -> HrQueryResponse:
    row = (
        await session.execute(
            select(HrQuery, Employee)
            .join(
                Employee,
                (Employee.id == HrQuery.employee_id) & (Employee.tenant_id == HrQuery.tenant_id),
            )
            .where(
                HrQuery.tenant_id == ctx.tenant_id,
                HrQuery.id == query_id,
                HrQuery.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("HR query ticket not found.")
    q, emp = row
    is_owner = emp.membership_id == ctx.membership_id
    can_staff_reply = await actor_can_access_employee(
        session, ctx, emp, "emp.edit"
    ) or await actor_can_access_employee(session, ctx, emp, "emp.view")
    if not is_owner and not can_staff_reply:
        raise ForbiddenError("You do not have permission to reply to this HR query.")

    msgs = list(q.messages_jsonb or [])
    msgs.append(
        {
            "sender_membership_id": str(ctx.membership_id),
            "sender_name": "HR / Support" if not is_owner else emp.first_name,
            "message": payload.message.strip(),
            "sent_at": datetime.now(UTC).isoformat(),
        }
    )
    q.messages_jsonb = msgs
    if q.status == "open" and not is_owner:
        q.status = "in_progress"
    q.updated_by = ctx.identity_id

    if emp.membership_id is not None and emp.membership_id != ctx.membership_id:
        await dispatch_notification(
            session=session,
            tenant_id=ctx.tenant_id,
            recipient_membership_id=emp.membership_id,
            event_type="hr_query.replied",
            title=f"Reply on {q.ticket_no}",
            body=payload.message.strip()[:160],
            payload={"query_id": str(q.id)},
        )

    await session.flush()
    return HrQueryResponse(
        id=q.id,
        ticket_no=q.ticket_no,
        employee_id=q.employee_id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        category=q.category,
        subject=q.subject,
        status=q.status,
        messages=list(q.messages_jsonb),
        created_at=q.created_at,
        resolved_at=q.resolved_at,
    )


async def update_hr_query_status(
    session: AsyncSession,
    ctx: TenantContext,
    query_id: uuid.UUID,
    payload: HrQueryStatusUpdateRequest,
) -> HrQueryResponse:
    row = (
        await session.execute(
            select(HrQuery, Employee)
            .join(
                Employee,
                (Employee.id == HrQuery.employee_id) & (Employee.tenant_id == HrQuery.tenant_id),
            )
            .where(
                HrQuery.tenant_id == ctx.tenant_id,
                HrQuery.id == query_id,
                HrQuery.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("HR query ticket not found.")
    q, emp = row
    if not await actor_can_access_employee(session, ctx, emp, "emp.edit"):
        raise ForbiddenError("You do not have permission to update this HR query.")
    q.status = payload.status
    if payload.status == "resolved":
        q.resolved_at = datetime.now(UTC)
    q.updated_by = ctx.identity_id

    if emp.membership_id is not None:
        await dispatch_notification(
            session=session,
            tenant_id=ctx.tenant_id,
            recipient_membership_id=emp.membership_id,
            event_type=f"hr_query.{payload.status}",
            title=f"Ticket {q.ticket_no} marked {payload.status.replace('_', ' ')}",
            body=f"Your query '{q.subject}' is now {payload.status.replace('_', ' ')}.",
            payload={"query_id": str(q.id)},
        )
    await session.flush()
    return HrQueryResponse(
        id=q.id,
        ticket_no=q.ticket_no,
        employee_id=q.employee_id,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        category=q.category,
        subject=q.subject,
        status=q.status,
        messages=list(q.messages_jsonb or []),
        created_at=q.created_at,
        resolved_at=q.resolved_at,
    )


async def list_my_dpdp_consents(
    session: AsyncSession, ctx: TenantContext
) -> list[DpdpConsentResponse]:
    emp = await _get_actor_emp(session, ctx)
    rows = (
        await session.execute(
            select(DpdpConsent)
            .where(
                DpdpConsent.tenant_id == ctx.tenant_id,
                DpdpConsent.employee_id == emp.id,
            )
            .order_by(DpdpConsent.accepted_at.desc())
        )
    ).scalars().all()
    return [
        DpdpConsentResponse(
            id=row.id,
            employee_id=row.employee_id,
            notice_version=row.notice_version,
            consent_scope=row.consent_scope,
            accepted_at=row.accepted_at,
        )
        for row in rows
    ]


async def record_my_dpdp_consent(
    session: AsyncSession,
    ctx: TenantContext,
    payload: DpdpConsentCreateRequest,
    *,
    ip_address: str | None,
) -> DpdpConsentResponse:
    emp = await _get_actor_emp(session, ctx)
    notice_version = (payload.notice_version or settings.dpdp_notice_version).strip()
    existing = (
        await session.execute(
            select(DpdpConsent).where(
                DpdpConsent.tenant_id == ctx.tenant_id,
                DpdpConsent.employee_id == emp.id,
                DpdpConsent.consent_scope == payload.consent_scope,
                DpdpConsent.notice_version == notice_version,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return DpdpConsentResponse(
            id=existing.id,
            employee_id=existing.employee_id,
            notice_version=existing.notice_version,
            consent_scope=existing.consent_scope,
            accepted_at=existing.accepted_at,
        )
    row = DpdpConsent(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        notice_version=notice_version,
        consent_scope=payload.consent_scope,
        accepted_at=datetime.now(UTC),
        ip_address=ip_address,
    )
    session.add(row)
    await session.flush()
    return DpdpConsentResponse(
        id=row.id,
        employee_id=row.employee_id,
        notice_version=row.notice_version,
        consent_scope=row.consent_scope,
        accepted_at=row.accepted_at,
    )
