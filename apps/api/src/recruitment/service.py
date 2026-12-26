"""Recruitment & ATS Transactional Service Layer (REQ-REC-001..002, ST-801).

Covers Manpower Requisitions, Job Openings, Public Hosted Careers Portal, Candidate Pipeline,
Employee Referrals, Interview Scorecards, Offer Letters (%PDF-1.4), and 1-Click Pre-Joiner Handoff.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext, activate_auth_bootstrap, activate_tenant_rls
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.employees.models import Employee
from src.identity.dependencies import load_actor_grants
from src.identity.models import TenantMembership
from src.identity.rbac import (
    RoleGrantTuple,
    TargetResourceContext,
    evaluate_tuple_permission,
    has_capability_grant,
)
from src.identity.service import write_audit_log
from src.notifications.service import dispatch_notification
from src.onboarding.models import LetterTemplate, PreJoiner
from src.onboarding.service import deliver_pre_joiner_invite, render_safe_letter
from src.org.models import Branch, Department, Designation, LegalEntity
from src.payroll.exports import build_payslip_pdf_bytes
from src.platform.models import Tenant
from src.recruitment.engine import (
    DEFAULT_PIPELINE_STAGES,
    compute_scorecard_summary,
    evaluate_offer_budget_guardrail,
    slugify_job_title,
    validate_ctc_budget_range,
    validate_pipeline_stage_transition,
    verify_offer_portal_token,
)
from src.recruitment.models import (
    Candidate,
    CandidateInterview,
    JobOffer,
    JobPosting,
    JobRequisition,
)
from src.recruitment.schemas import (
    CandidateCreateRequest,
    CandidateResponse,
    CandidateStageUpdateRequest,
    InterviewResponse,
    InterviewScheduleRequest,
    InterviewScorecardSubmitRequest,
    JobOfferCreateRequest,
    JobOfferResponse,
    JobPostingCreateRequest,
    JobPostingResponse,
    JobPostingStatusUpdateRequest,
    PublicCareerApplyRequest,
    PublicCareerJobItem,
    PublicOfferDecisionRequest,
    RequisitionCreateRequest,
    RequisitionDecisionRequest,
    RequisitionResponse,
)
from src.workflows.service import cancel_approval_instance, start_approval_instance

ZERO = Decimal("0.00")


def _has_comp_flag(grants: list[RoleGrantTuple], required_permission: str | None = None) -> bool:
    if required_permission is not None:
        return has_capability_grant(
            grants,
            required_permission=required_permission,
            required_sensitive_flag="emp.compensation.view",
        )
    return any("emp.compensation.view" in g.sensitive_flags for g in grants)


async def _resolve_default_entity_id(session: AsyncSession, tenant_id: uuid.UUID) -> uuid.UUID:
    ent = (
        await session.execute(
            select(LegalEntity.id)
            .where(
                LegalEntity.tenant_id == tenant_id,
                LegalEntity.is_default.is_(True),
                LegalEntity.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if ent is None:
        raise NotFoundError("Default legal entity not found.")
    return ent


def _to_req_response(req: JobRequisition, *, show_comp: bool) -> RequisitionResponse:
    return RequisitionResponse(
        id=req.id,
        req_code=req.req_code,
        legal_entity_id=req.legal_entity_id,
        branch_id=req.branch_id,
        dept_id=req.dept_id,
        designation_id=req.designation_id,
        title=req.title,
        employment_type=req.employment_type,
        headcount=req.headcount,
        hired_count=req.hired_count,
        budget_min_ctc=req.budget_min_ctc if show_comp else None,
        budget_max_ctc=req.budget_max_ctc if show_comp else None,
        target_hire_date=req.target_hire_date,
        justification=req.justification,
        status=req.status,
        approved_at=req.approved_at,
        created_at=req.created_at,
    )


def _to_job_response(job: JobPosting) -> JobPostingResponse:
    return JobPostingResponse(
        id=job.id,
        requisition_id=job.requisition_id,
        branch_id=job.branch_id,
        dept_id=job.dept_id,
        designation_id=job.designation_id,
        slug=job.slug,
        title=job.title,
        employment_type=job.employment_type,
        work_mode=job.work_mode,
        experience_min_years=job.experience_min_years,
        experience_max_years=job.experience_max_years,
        description=job.description,
        skills=list(job.skills_jsonb or []),
        pipeline_stages=list(job.pipeline_stages_jsonb or DEFAULT_PIPELINE_STAGES),
        openings_count=job.openings_count,
        is_internal_referral_open=job.is_internal_referral_open,
        status=job.status,
        published_at=job.published_at,
        created_at=job.created_at,
    )


def _to_candidate_response(
    cand: Candidate, job_title: str, *, show_comp: bool
) -> CandidateResponse:
    return CandidateResponse(
        id=cand.id,
        job_posting_id=cand.job_posting_id,
        job_title=job_title,
        referred_by_employee_id=cand.referred_by_employee_id,
        full_name=cand.full_name,
        email=cand.email,
        phone=cand.phone,
        source=cand.source,
        current_company=cand.current_company,
        total_experience_years=cand.total_experience_years,
        current_ctc=cand.current_ctc if show_comp else None,
        expected_ctc=cand.expected_ctc if show_comp else None,
        notice_period_days=cand.notice_period_days,
        resume_s3_key=cand.resume_s3_key,
        stage=cand.stage,
        rejection_reason=cand.rejection_reason,
        overall_score=cand.overall_score,
        notes=cand.notes,
        created_at=cand.created_at,
    )


# ---------------------------------------------------------------------------
# 1. Manpower Requisitions
# ---------------------------------------------------------------------------
async def list_requisitions(
    session: AsyncSession, ctx: TenantContext
) -> list[RequisitionResponse]:
    grants = await load_actor_grants(session, ctx)
    show_comp = _has_comp_flag(grants)
    rows = (
        await session.execute(
            select(JobRequisition)
            .where(
                JobRequisition.tenant_id == ctx.tenant_id,
                JobRequisition.deleted_at.is_(None),
            )
            .order_by(JobRequisition.created_at.desc())
        )
    ).scalars().all()

    visible: list[RequisitionResponse] = []
    for req in rows:
        target = TargetResourceContext(
            target_membership_id=req.requested_by_membership_id,
            target_entity_id=req.legal_entity_id,
            target_branch_id=req.branch_id,
            target_dept_id=req.dept_id,
        )
        if req.requested_by_membership_id == ctx.membership_id or evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission="recruitment.view",
            target=target,
        ):
            visible.append(_to_req_response(req, show_comp=show_comp))
    return visible


async def create_requisition(
    session: AsyncSession,
    ctx: TenantContext,
    payload: RequisitionCreateRequest,
) -> RequisitionResponse:
    validate_ctc_budget_range(payload.budget_min_ctc, payload.budget_max_ctc)
    entity_id = payload.legal_entity_id or await _resolve_default_entity_id(session, ctx.tenant_id)

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=entity_id,
        target_branch_id=payload.branch_id,
        target_dept_id=payload.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.create",
        target=target,
    ):
        raise ForbiddenError(
            "You do not have permission to raise a manpower requisition for this branch/department."
        )

    req_code = f"REQ-{datetime.now(UTC).year}-{str(uuid.uuid4())[:6].upper()}"
    req = JobRequisition(
        tenant_id=ctx.tenant_id,
        legal_entity_id=entity_id,
        branch_id=payload.branch_id,
        dept_id=payload.dept_id,
        designation_id=payload.designation_id,
        requested_by_membership_id=ctx.membership_id,
        req_code=req_code,
        title=payload.title.strip(),
        employment_type=payload.employment_type,
        headcount=payload.headcount,
        hired_count=0,
        budget_min_ctc=payload.budget_min_ctc,
        budget_max_ctc=payload.budget_max_ctc,
        target_hire_date=payload.target_hire_date,
        justification=payload.justification.strip(),
        status="pending_approval",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(req)
    await session.flush()

    await start_approval_instance(
        session=session,
        tenant_id=ctx.tenant_id,
        entity_type="job_requisition",
        entity_id=req.id,
        requester_membership_id=ctx.membership_id,
        candidate_approvers=[],
        context_payload={
            "headcount": req.headcount,
            "amount": str(req.budget_max_ctc or ZERO),
        },
    )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="recruitment.requisition.created",
        entity_type="job_requisition",
        entity_id=req.id,
        after_jsonb={"req_code": req.req_code, "headcount": req.headcount},
    )
    return _to_req_response(req, show_comp=_has_comp_flag(grants))


async def finalize_requisition_decision(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    req_id: uuid.UUID,
    approved: bool,
) -> None:
    """Callback invoked by Unified Task Inbox or direct requisition approval."""
    req = (
        await session.execute(
            select(JobRequisition).where(
                JobRequisition.tenant_id == ctx.tenant_id,
                JobRequisition.id == req_id,
                JobRequisition.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if req is None or req.status != "pending_approval":
        return
    req.status = "approved" if approved else "rejected"
    if approved:
        req.approved_by_membership_id = ctx.membership_id
        req.approved_at = datetime.now(UTC)
    req.updated_by = ctx.identity_id


async def decide_requisition(
    session: AsyncSession,
    ctx: TenantContext,
    req_id: uuid.UUID,
    payload: RequisitionDecisionRequest,
) -> RequisitionResponse:
    req = (
        await session.execute(
            select(JobRequisition).where(
                JobRequisition.tenant_id == ctx.tenant_id,
                JobRequisition.id == req_id,
                JobRequisition.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if req is None:
        raise NotFoundError("Manpower requisition not found.")
    if req.status != "pending_approval":
        raise ConflictError(
            f"Requisition is already '{req.status}'.",
            code="REQUISITION_ALREADY_DECIDED",
        )
    if req.requested_by_membership_id == ctx.membership_id:
        raise ForbiddenError(
            "Self-approval of your own manpower requisition is prohibited.",
            code="SELF_APPROVAL_BLOCKED",
        )

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=req.legal_entity_id,
        target_branch_id=req.branch_id,
        target_dept_id=req.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.approve",
        target=target,
    ):
        raise ForbiddenError("You do not have requisition approval scope for this department.")

    approved = payload.decision == "approve"
    await finalize_requisition_decision(session=session, ctx=ctx, req_id=req.id, approved=approved)
    await cancel_approval_instance(
        session=session,
        tenant_id=ctx.tenant_id,
        entity_type="job_requisition",
        entity_id=req.id,
    )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action=f"recruitment.requisition.{req.status}",
        entity_type="job_requisition",
        entity_id=req.id,
        after_jsonb={"remarks": payload.remarks},
    )
    await session.flush()
    return _to_req_response(req, show_comp=_has_comp_flag(grants))


# ---------------------------------------------------------------------------
# 2. Job Openings & Hosted Public Careers Portal
# ---------------------------------------------------------------------------
async def list_job_postings(
    session: AsyncSession, ctx: TenantContext
) -> list[JobPostingResponse]:
    grants = await load_actor_grants(session, ctx)
    has_referral = any("recruitment.referral" in g.permissions for g in grants)

    stmt = select(JobPosting).where(
        JobPosting.tenant_id == ctx.tenant_id,
        JobPosting.deleted_at.is_(None),
    )
    rows = (await session.execute(stmt.order_by(JobPosting.created_at.desc()))).scalars().all()
    out: list[JobPostingResponse] = []
    for j in rows:
        target = TargetResourceContext(
            target_entity_id=j.legal_entity_id,
            target_branch_id=j.branch_id,
            target_dept_id=j.dept_id,
        )
        can_view_scoped = evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission="recruitment.view",
            target=target,
        )
        is_referral_eligible = (
            has_referral and j.status == "published" and j.is_internal_referral_open
        )
        if can_view_scoped or is_referral_eligible:
            out.append(_to_job_response(j))
    return out


async def create_job_posting(
    session: AsyncSession,
    ctx: TenantContext,
    payload: JobPostingCreateRequest,
) -> JobPostingResponse:
    entity_id = payload.legal_entity_id or await _resolve_default_entity_id(session, ctx.tenant_id)
    if payload.requisition_id is not None:
        req = (
            await session.execute(
                select(JobRequisition).where(
                    JobRequisition.tenant_id == ctx.tenant_id,
                    JobRequisition.id == payload.requisition_id,
                    JobRequisition.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if req is None:
            raise NotFoundError("Linked manpower requisition not found.")
        if req.status != "approved":
            raise ConflictError(
                "Manpower requisition must be approved before publishing a job opening.",
                code="REQUISITION_NOT_APPROVED",
            )
        entity_id = req.legal_entity_id

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=entity_id,
        target_branch_id=payload.branch_id,
        target_dept_id=payload.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.create",
        target=target,
    ):
        raise ForbiddenError("You do not have permission to create job openings in this branch/department.")

    now = datetime.now(UTC)
    slug = slugify_job_title(payload.title, str(uuid.uuid4())[:6])
    job = JobPosting(
        tenant_id=ctx.tenant_id,
        requisition_id=payload.requisition_id,
        legal_entity_id=entity_id,
        branch_id=payload.branch_id,
        dept_id=payload.dept_id,
        designation_id=payload.designation_id,
        slug=slug,
        title=payload.title.strip(),
        employment_type=payload.employment_type,
        work_mode=payload.work_mode,
        experience_min_years=payload.experience_min_years,
        experience_max_years=payload.experience_max_years,
        description=payload.description.strip(),
        skills_jsonb=[s.strip() for s in payload.skills if s.strip()],
        pipeline_stages_jsonb=list(DEFAULT_PIPELINE_STAGES),
        openings_count=payload.openings_count,
        is_internal_referral_open=payload.is_internal_referral_open,
        status="published" if payload.publish_immediately else "draft",
        published_at=now if payload.publish_immediately else None,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(job)
    await session.flush()
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="recruitment.job.created",
        entity_type="job_posting",
        entity_id=job.id,
        after_jsonb={"slug": job.slug, "status": job.status},
    )
    return _to_job_response(job)


async def update_job_posting_status(
    session: AsyncSession,
    ctx: TenantContext,
    job_id: uuid.UUID,
    payload: JobPostingStatusUpdateRequest,
) -> JobPostingResponse:
    job = (
        await session.execute(
            select(JobPosting).where(
                JobPosting.tenant_id == ctx.tenant_id,
                JobPosting.id == job_id,
                JobPosting.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise NotFoundError("Job posting not found.")

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.edit",
        target=target,
    ):
        raise ForbiddenError("You do not have permission to update this job posting.")

    now = datetime.now(UTC)
    job.status = payload.status
    if payload.status == "published" and job.published_at is None:
        job.published_at = now
    if payload.status == "closed":
        job.closed_at = now
    job.updated_by = ctx.identity_id
    await session.flush()
    return _to_job_response(job)


async def list_public_careers_jobs(
    session: AsyncSession,
    tenant_slug: str,
) -> list[PublicCareerJobItem]:
    """Public hosted company Careers Page feed (strictly tenant-isolated via FORCE RLS)."""
    await activate_auth_bootstrap(session)
    tenant = (
        await session.execute(
            select(Tenant).where(
                Tenant.slug == tenant_slug.strip().lower(),
                Tenant.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Careers workspace not found.")

    await activate_tenant_rls(session, tenant_id=tenant.id)
    rows = (
        await session.execute(
            select(JobPosting, Branch.name, Department.name)
            .join(
                Branch,
                (Branch.id == JobPosting.branch_id) & (Branch.tenant_id == JobPosting.tenant_id),
            )
            .join(
                Department,
                (Department.id == JobPosting.dept_id)
                & (Department.tenant_id == JobPosting.tenant_id),
            )
            .where(
                JobPosting.tenant_id == tenant.id,
                JobPosting.status == "published",
                JobPosting.deleted_at.is_(None),
            )
            .order_by(JobPosting.published_at.desc())
        )
    ).all()

    return [
        PublicCareerJobItem(
            id=j.id,
            slug=j.slug,
            title=j.title,
            branch_name=b_name,
            department_name=d_name,
            employment_type=j.employment_type,
            work_mode=j.work_mode,
            experience_min_years=j.experience_min_years,
            experience_max_years=j.experience_max_years,
            description=j.description,
            skills=list(j.skills_jsonb or []),
            openings_count=j.openings_count,
            published_at=j.published_at,
        )
        for j, b_name, d_name in rows
    ]


async def apply_public_career_job(
    session: AsyncSession,
    *,
    tenant_slug: str,
    job_id: uuid.UUID,
    payload: PublicCareerApplyRequest,
) -> CandidateResponse:
    await activate_auth_bootstrap(session)
    tenant = (
        await session.execute(
            select(Tenant).where(
                Tenant.slug == tenant_slug.strip().lower(),
                Tenant.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Careers workspace not found.")

    await activate_tenant_rls(session, tenant_id=tenant.id)
    job = (
        await session.execute(
            select(JobPosting).where(
                JobPosting.tenant_id == tenant.id,
                JobPosting.id == job_id,
                JobPosting.status == "published",
                JobPosting.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise NotFoundError("Published job opening not found.")

    norm_email = str(payload.email).strip().lower()
    dup = (
        await session.execute(
            select(Candidate.id)
            .where(
                Candidate.tenant_id == tenant.id,
                Candidate.job_posting_id == job.id,
                func.lower(Candidate.email) == norm_email,
                Candidate.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(
            "An application with this email has already been submitted for this opening.",
            code="DUPLICATE_CANDIDATE_APPLICATION",
        )

    cand = Candidate(
        tenant_id=tenant.id,
        job_posting_id=job.id,
        full_name=payload.full_name.strip(),
        email=norm_email,
        phone=payload.phone.strip() if payload.phone else None,
        source="careers_page",
        current_company=payload.current_company,
        total_experience_years=payload.total_experience_years,
        expected_ctc=payload.expected_ctc,
        notice_period_days=payload.notice_period_days,
        resume_s3_key=payload.resume_s3_key,
        stage="applied",
        notes=payload.notes,
    )
    session.add(cand)
    await session.flush()
    return _to_candidate_response(cand, job.title, show_comp=False)


# ---------------------------------------------------------------------------
# 3. Applicant Tracking System (ATS) Candidates & Referrals
# ---------------------------------------------------------------------------
async def list_candidates(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    job_posting_id: uuid.UUID | None = None,
    stage: str | None = None,
) -> list[CandidateResponse]:
    grants = await load_actor_grants(session, ctx)
    show_comp = _has_comp_flag(grants)

    stmt = (
        select(Candidate, JobPosting)
        .join(
            JobPosting,
            (JobPosting.id == Candidate.job_posting_id)
            & (JobPosting.tenant_id == Candidate.tenant_id),
        )
        .where(
            Candidate.tenant_id == ctx.tenant_id,
            Candidate.deleted_at.is_(None),
        )
    )
    if job_posting_id is not None:
        stmt = stmt.where(Candidate.job_posting_id == job_posting_id)
    if stage:
        stmt = stmt.where(Candidate.stage == stage.strip().lower())

    rows = (await session.execute(stmt.order_by(Candidate.created_at.desc()))).all()
    out: list[CandidateResponse] = []
    for cand, job in rows:
        target = TargetResourceContext(
            target_entity_id=job.legal_entity_id,
            target_branch_id=job.branch_id,
            target_dept_id=job.dept_id,
        )
        if evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission="recruitment.view",
            target=target,
        ):
            out.append(_to_candidate_response(cand, job.title, show_comp=show_comp))
    return out


async def create_candidate(
    session: AsyncSession,
    ctx: TenantContext,
    payload: CandidateCreateRequest,
) -> CandidateResponse:
    job = (
        await session.execute(
            select(JobPosting).where(
                JobPosting.tenant_id == ctx.tenant_id,
                JobPosting.id == payload.job_posting_id,
                JobPosting.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise NotFoundError("Job posting not found.")

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    can_hr_create = evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.create",
        target=target,
    )

    referrer_emp_id: uuid.UUID | None = None
    source = payload.source
    if not can_hr_create:
        # Must be an Employee Referral
        if not job.is_internal_referral_open or job.status != "published":
            raise ConflictError(
                "Internal employee referrals are closed for this job opening.",
                code="REFERRALS_CLOSED",
            )
        actor_emp = (
            await session.execute(
                select(Employee.id)
                .where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.membership_id == ctx.membership_id,
                    Employee.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if actor_emp is None:
            raise ForbiddenError("Only an active employee profile may submit an internal referral.")
        referrer_emp_id = actor_emp
        source = "referral"

    norm_email = str(payload.email).strip().lower()
    dup = (
        await session.execute(
            select(Candidate.id)
            .where(
                Candidate.tenant_id == ctx.tenant_id,
                Candidate.job_posting_id == job.id,
                func.lower(Candidate.email) == norm_email,
                Candidate.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(
            "Candidate email already exists for this job opening.",
            code="DUPLICATE_CANDIDATE_APPLICATION",
        )

    cand = Candidate(
        tenant_id=ctx.tenant_id,
        job_posting_id=job.id,
        referred_by_employee_id=referrer_emp_id,
        full_name=payload.full_name.strip(),
        email=norm_email,
        phone=payload.phone.strip() if payload.phone else None,
        source=source,
        current_company=payload.current_company,
        total_experience_years=payload.total_experience_years,
        current_ctc=payload.current_ctc,
        expected_ctc=payload.expected_ctc,
        notice_period_days=payload.notice_period_days,
        resume_s3_key=payload.resume_s3_key,
        stage="applied",
        notes=payload.notes,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(cand)
    await session.flush()
    return _to_candidate_response(
        cand,
        job.title,
        show_comp=_has_comp_flag(grants) and can_hr_create,
    )


async def advance_candidate_stage(
    session: AsyncSession,
    ctx: TenantContext,
    candidate_id: uuid.UUID,
    payload: CandidateStageUpdateRequest,
) -> CandidateResponse:
    row = (
        await session.execute(
            select(Candidate, JobPosting)
            .join(
                JobPosting,
                (JobPosting.id == Candidate.job_posting_id)
                & (JobPosting.tenant_id == Candidate.tenant_id),
            )
            .where(
                Candidate.tenant_id == ctx.tenant_id,
                Candidate.id == candidate_id,
                Candidate.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Candidate not found.")
    cand, job = row

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.edit",
        target=target,
    ):
        raise ForbiddenError("You do not have permission to move candidates in this job opening.")

    next_stage = validate_pipeline_stage_transition(
        current_stage=cand.stage,
        target_stage=payload.target_stage,
        allowed_stages=list(job.pipeline_stages_jsonb or DEFAULT_PIPELINE_STAGES),
        rejection_reason=payload.rejection_reason,
    )
    prev_stage = cand.stage
    cand.stage = next_stage
    if next_stage == "rejected":
        cand.rejection_reason = (payload.rejection_reason or "").strip()
    if payload.notes:
        cand.notes = payload.notes.strip()
    cand.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="recruitment.candidate.stage_changed",
        entity_type="candidate",
        entity_id=cand.id,
        before_jsonb={"stage": prev_stage},
        after_jsonb={"stage": next_stage},
    )
    await session.flush()
    return _to_candidate_response(cand, job.title, show_comp=_has_comp_flag(grants))


# ---------------------------------------------------------------------------
# 4. Interview Scheduling & Structured Scorecards
# ---------------------------------------------------------------------------
def _to_interview_response(
    iv: CandidateInterview, cand_name: str, job_title: str
) -> InterviewResponse:
    return InterviewResponse(
        id=iv.id,
        candidate_id=iv.candidate_id,
        candidate_name=cand_name,
        job_title=job_title,
        interviewer_membership_id=iv.interviewer_membership_id,
        round_name=iv.round_name,
        scheduled_at=iv.scheduled_at,
        duration_mins=iv.duration_mins,
        mode=iv.mode,
        meeting_link_or_location=iv.meeting_link_or_location,
        status=iv.status,
        rating=iv.rating,
        competency_scores={str(k): str(v) for k, v in (iv.competency_scores_jsonb or {}).items()},
        recommendation=iv.recommendation,
        feedback=iv.feedback,
        submitted_at=iv.submitted_at,
    )


async def list_interviews(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    candidate_id: uuid.UUID | None = None,
) -> list[InterviewResponse]:
    grants = await load_actor_grants(session, ctx)
    stmt = (
        select(CandidateInterview, Candidate, JobPosting)
        .join(
            Candidate,
            (Candidate.id == CandidateInterview.candidate_id)
            & (Candidate.tenant_id == CandidateInterview.tenant_id),
        )
        .join(
            JobPosting,
            (JobPosting.id == Candidate.job_posting_id)
            & (JobPosting.tenant_id == Candidate.tenant_id),
        )
        .where(
            CandidateInterview.tenant_id == ctx.tenant_id,
            CandidateInterview.deleted_at.is_(None),
        )
    )
    if candidate_id is not None:
        stmt = stmt.where(CandidateInterview.candidate_id == candidate_id)

    rows = (await session.execute(stmt.order_by(CandidateInterview.scheduled_at.desc()))).all()
    out: list[InterviewResponse] = []
    for iv, cand, job in rows:
        is_assigned_interviewer = iv.interviewer_membership_id == ctx.membership_id
        target = TargetResourceContext(
            target_entity_id=job.legal_entity_id,
            target_branch_id=job.branch_id,
            target_dept_id=job.dept_id,
        )
        if is_assigned_interviewer or evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission="recruitment.view",
            target=target,
        ):
            out.append(_to_interview_response(iv, cand.full_name, job.title))
    return out


async def schedule_interview(
    session: AsyncSession,
    ctx: TenantContext,
    payload: InterviewScheduleRequest,
) -> InterviewResponse:
    row = (
        await session.execute(
            select(Candidate, JobPosting)
            .join(
                JobPosting,
                (JobPosting.id == Candidate.job_posting_id)
                & (JobPosting.tenant_id == Candidate.tenant_id),
            )
            .where(
                Candidate.tenant_id == ctx.tenant_id,
                Candidate.id == payload.candidate_id,
                Candidate.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Candidate not found.")
    cand, job = row

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.edit",
        target=target,
    ):
        raise ForbiddenError("You do not have permission to schedule interviews for this job.")

    interviewer_ok = (
        await session.execute(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == ctx.tenant_id,
                TenantMembership.id == payload.interviewer_membership_id,
                TenantMembership.status == "active",
                TenantMembership.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if interviewer_ok is None:
        raise NotFoundError("Active interviewer workspace membership not found.")

    iv = CandidateInterview(
        tenant_id=ctx.tenant_id,
        candidate_id=cand.id,
        interviewer_membership_id=payload.interviewer_membership_id,
        round_name=payload.round_name.strip(),
        scheduled_at=payload.scheduled_at,
        duration_mins=payload.duration_mins,
        mode=payload.mode,
        meeting_link_or_location=payload.meeting_link_or_location,
        status="scheduled",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(iv)
    if cand.stage in {"applied", "screening"}:
        cand.stage = "interview"
        cand.updated_by = ctx.identity_id

    await dispatch_notification(
        session=session,
        tenant_id=ctx.tenant_id,
        recipient_membership_id=payload.interviewer_membership_id,
        event_type="recruitment.interview.scheduled",
        title=f"Interview Scheduled: {cand.full_name}",
        body=f"{iv.round_name} for {job.title} at {iv.scheduled_at.isoformat()}.",
    )
    await session.flush()
    return _to_interview_response(iv, cand.full_name, job.title)


async def submit_interview_scorecard(
    session: AsyncSession,
    ctx: TenantContext,
    interview_id: uuid.UUID,
    payload: InterviewScorecardSubmitRequest,
) -> InterviewResponse:
    row = (
        await session.execute(
            select(CandidateInterview, Candidate, JobPosting)
            .join(
                Candidate,
                (Candidate.id == CandidateInterview.candidate_id)
                & (Candidate.tenant_id == CandidateInterview.tenant_id),
            )
            .join(
                JobPosting,
                (JobPosting.id == Candidate.job_posting_id)
                & (JobPosting.tenant_id == Candidate.tenant_id),
            )
            .where(
                CandidateInterview.tenant_id == ctx.tenant_id,
                CandidateInterview.id == interview_id,
                CandidateInterview.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Interview round not found.")
    iv, cand, job = row

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    can_hr_edit = evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.edit",
        target=target,
    )
    if iv.interviewer_membership_id != ctx.membership_id and not can_hr_edit:
        raise ForbiddenError(
            "Only the assigned interviewer or authorized HR recruiter may submit this scorecard."
        )

    # Validate scorecard bounds before persisting
    compute_scorecard_summary([payload.rating], [payload.competency_scores])

    iv.rating = payload.rating
    iv.competency_scores_jsonb = {str(k): str(v) for k, v in payload.competency_scores.items()}
    iv.recommendation = payload.recommendation
    iv.feedback = payload.feedback.strip()
    iv.status = "completed"
    iv.submitted_at = datetime.now(UTC)
    iv.updated_by = ctx.identity_id
    await session.flush()

    all_completed = (
        await session.execute(
            select(CandidateInterview).where(
                CandidateInterview.tenant_id == ctx.tenant_id,
                CandidateInterview.candidate_id == cand.id,
                CandidateInterview.status == "completed",
                CandidateInterview.rating.is_not(None),
                CandidateInterview.deleted_at.is_(None),
            )
        )
    ).scalars().all()

    overall, _comp_avg = compute_scorecard_summary(
        [r.rating for r in all_completed if r.rating is not None],
        [dict(r.competency_scores_jsonb or {}) for r in all_completed],
    )
    cand.overall_score = overall
    cand.updated_by = ctx.identity_id
    await session.flush()
    return _to_interview_response(iv, cand.full_name, job.title)


# ---------------------------------------------------------------------------
# 5. Offer Letters, PDF Rendering & Candidate Acceptance -> Pre-Joiner Handoff
# ---------------------------------------------------------------------------
def _to_offer_response(
    offer: JobOffer,
    *,
    cand_name: str,
    job_title: str,
    show_comp: bool,
    warnings: list[str] | None = None,
    raw_token: str | None = None,
) -> JobOfferResponse:
    return JobOfferResponse(
        id=offer.id,
        offer_number=offer.offer_number,
        candidate_id=offer.candidate_id,
        candidate_name=cand_name,
        job_posting_id=offer.job_posting_id,
        job_title=job_title,
        pre_joiner_id=offer.pre_joiner_id,
        offered_annual_ctc=offer.offered_annual_ctc if show_comp else None,
        joining_bonus=offer.joining_bonus if show_comp else None,
        proposed_doj=offer.proposed_doj,
        offer_expires_at=offer.offer_expires_at,
        status=offer.status,
        budget_warnings=warnings or [],
        candidate_portal_token=raw_token,
        responded_at=offer.responded_at,
        decline_reason=offer.decline_reason,
        created_at=offer.created_at,
    )


async def list_offers(session: AsyncSession, ctx: TenantContext) -> list[JobOfferResponse]:
    grants = await load_actor_grants(session, ctx)
    show_comp = _has_comp_flag(grants)

    rows = (
        await session.execute(
            select(JobOffer, Candidate, JobPosting)
            .join(
                Candidate,
                (Candidate.id == JobOffer.candidate_id) & (Candidate.tenant_id == JobOffer.tenant_id),
            )
            .join(
                JobPosting,
                (JobPosting.id == JobOffer.job_posting_id)
                & (JobPosting.tenant_id == JobOffer.tenant_id),
            )
            .where(JobOffer.tenant_id == ctx.tenant_id, JobOffer.deleted_at.is_(None))
            .order_by(JobOffer.created_at.desc())
        )
    ).all()

    out: list[JobOfferResponse] = []
    for offer, cand, job in rows:
        target = TargetResourceContext(
            target_entity_id=job.legal_entity_id,
            target_branch_id=job.branch_id,
            target_dept_id=job.dept_id,
        )
        if evaluate_tuple_permission(
            grants,
            actor_membership_id=ctx.membership_id,
            required_permission="recruitment.view",
            target=target,
        ):
            out.append(
                _to_offer_response(
                    offer,
                    cand_name=cand.full_name,
                    job_title=job.title,
                    show_comp=show_comp,
                )
            )
    return out


async def create_job_offer(
    session: AsyncSession,
    ctx: TenantContext,
    payload: JobOfferCreateRequest,
) -> JobOfferResponse:
    row = (
        await session.execute(
            select(Candidate, JobPosting)
            .join(
                JobPosting,
                (JobPosting.id == Candidate.job_posting_id)
                & (JobPosting.tenant_id == Candidate.tenant_id),
            )
            .where(
                Candidate.tenant_id == ctx.tenant_id,
                Candidate.id == payload.candidate_id,
                Candidate.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Candidate not found.")
    cand, job = row

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.create",
        required_sensitive_flag="emp.compensation.view",
        target=target,
    ):
        raise ForbiddenError(
            "You lack scoped recruitment.create + emp.compensation.view rights for this job."
        )

    if cand.stage in {"rejected", "hired"}:
        raise ConflictError(
            f"Cannot issue offer for a candidate in stage '{cand.stage}'.",
            code="INVALID_CANDIDATE_STAGE",
        )

    budget_max: Decimal | None = None
    if job.requisition_id is not None:
        req = (
            await session.execute(
                select(JobRequisition).where(
                    JobRequisition.tenant_id == ctx.tenant_id,
                    JobRequisition.id == job.requisition_id,
                )
            )
        ).scalar_one_or_none()
        if req is not None:
            budget_max = req.budget_max_ctc

    warnings = evaluate_offer_budget_guardrail(
        offered_annual_ctc=payload.offered_annual_ctc,
        budget_max_ctc=budget_max,
    )

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == job.legal_entity_id,
            )
        )
    ).scalar_one()
    desig = (
        await session.execute(
            select(Designation).where(
                Designation.tenant_id == ctx.tenant_id,
                Designation.id == job.designation_id,
            )
        )
    ).scalar_one_or_none()

    tpl_body = payload.custom_letter_template
    if not tpl_body:
        tpl = (
            await session.execute(
                select(LetterTemplate)
                .where(
                    LetterTemplate.tenant_id == ctx.tenant_id,
                    LetterTemplate.legal_entity_id == entity.id,
                    LetterTemplate.template_code == "appointment",
                    LetterTemplate.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        tpl_body = (
            tpl.body_template
            if tpl
            else (
                "Dear {{candidate_name}}, We are pleased to offer you the position of "
                "{{designation}} at {{company_name}} with an Annual CTC of INR {{annual_ctc}} "
                "and proposed joining date {{proposed_doj}}."
            )
        )

    rendered_letter = render_safe_letter(
        tpl_body,
        {
            "candidate_name": cand.full_name,
            "designation": desig.name if desig else job.title,
            "company_name": entity.name,
            "annual_ctc": f"{payload.offered_annual_ctc:.2f}",
            "joining_bonus": f"{payload.joining_bonus:.2f}",
            "proposed_doj": payload.proposed_doj.isoformat(),
        },
    )

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    offer_no = f"OFF-{now.year}-{str(uuid.uuid4())[:6].upper()}"

    offer = JobOffer(
        tenant_id=ctx.tenant_id,
        candidate_id=cand.id,
        job_posting_id=job.id,
        offer_number=offer_no,
        offered_annual_ctc=payload.offered_annual_ctc,
        joining_bonus=payload.joining_bonus,
        proposed_doj=payload.proposed_doj,
        offer_expires_at=now + timedelta(days=payload.valid_days),
        portal_token_hash=token_hash,
        letter_body=rendered_letter,
        status="sent",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(offer)
    cand.stage = "offered"
    cand.updated_by = ctx.identity_id
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="recruitment.offer.issued",
        entity_type="job_offer",
        entity_id=offer.id,
        after_jsonb={"offer_number": offer.offer_number, "proposed_doj": offer.proposed_doj.isoformat()},
    )
    return _to_offer_response(
        offer,
        cand_name=cand.full_name,
        job_title=job.title,
        show_comp=True,
        warnings=warnings,
        raw_token=raw_token,
    )


async def generate_offer_letter_pdf(
    session: AsyncSession,
    ctx: TenantContext,
    offer_id: uuid.UUID,
) -> bytes:
    row = (
        await session.execute(
            select(JobOffer, Candidate, JobPosting)
            .join(
                Candidate,
                (Candidate.id == JobOffer.candidate_id) & (Candidate.tenant_id == JobOffer.tenant_id),
            )
            .join(
                JobPosting,
                (JobPosting.id == JobOffer.job_posting_id)
                & (JobPosting.tenant_id == JobOffer.tenant_id),
            )
            .where(
                JobOffer.tenant_id == ctx.tenant_id,
                JobOffer.id == offer_id,
                JobOffer.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Job offer not found.")
    offer, cand, job = row

    grants = await load_actor_grants(session, ctx)
    target = TargetResourceContext(
        target_entity_id=job.legal_entity_id,
        target_branch_id=job.branch_id,
        target_dept_id=job.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="recruitment.view",
        required_sensitive_flag="emp.compensation.view",
        target=target,
    ):
        raise ForbiddenError("You lack scoped compensation visibility for this offer letter.")

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == job.legal_entity_id,
            )
        )
    ).scalar_one()

    pseudo_snapshot = {
        "watermark": f"OFFER LETTER | {offer.offer_number}",
        "pay_year": offer.proposed_doj.year,
        "pay_month": offer.proposed_doj.month,
        "emp_name": cand.full_name,
        "emp_code": offer.offer_number,
        "state_code": job.title,
        "segment_start": offer.proposed_doj.isoformat(),
        "segment_end": offer.proposed_doj.isoformat(),
        "paid_days": "0",
        "lop_days": "0",
        "denominator_days": "0",
        "gross_pay": f"{offer.offered_annual_ctc:.2f}",
        "total_deductions": "0.00",
        "net_pay": f"{offer.offered_annual_ctc + offer.joining_bonus:.2f}",
        "tax_regime": offer.status,
        "lines": [
            {"name": offer.letter_body[i : i + 38], "category": "OFFER", "amount": "-"}
            for i in range(0, len(offer.letter_body), 38)
        ],
    }
    return build_payslip_pdf_bytes(pseudo_snapshot, company_name=entity.name)


async def respond_to_public_offer(
    session: AsyncSession,
    offer_id: uuid.UUID,
    payload: PublicOfferDecisionRequest,
) -> JobOfferResponse:
    """Candidate tokenized Offer Acceptance/Decline -> automatic Pre-Joiner KYC provisioning."""
    await activate_tenant_rls(session, tenant_id=payload.tenant_id)
    row = (
        await session.execute(
            select(JobOffer, Candidate, JobPosting)
            .join(
                Candidate,
                (Candidate.id == JobOffer.candidate_id) & (Candidate.tenant_id == JobOffer.tenant_id),
            )
            .join(
                JobPosting,
                (JobPosting.id == JobOffer.job_posting_id)
                & (JobPosting.tenant_id == JobOffer.tenant_id),
            )
            .where(
                JobOffer.tenant_id == payload.tenant_id,
                JobOffer.id == offer_id,
                JobOffer.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Job offer not found.")
    offer, cand, job = row

    now = datetime.now(UTC)
    verify_offer_portal_token(
        raw_token=payload.portal_token,
        expected_token_hash=offer.portal_token_hash,
        offer_expires_at=offer.offer_expires_at,
        status=offer.status,
        now=now,
    )

    offer.responded_at = now
    if payload.decision == "decline":
        offer.status = "declined"
        offer.decline_reason = (payload.decline_reason or "Declined by candidate").strip()
        cand.stage = "rejected"
        cand.rejection_reason = f"Offer declined: {offer.decline_reason}"
        await session.flush()
        return _to_offer_response(
            offer,
            cand_name=cand.full_name,
            job_title=job.title,
            show_comp=True,
        )

    # Candidate accepted -> move to hired, update requisition headcount & create Pre-Joiner!
    offer.status = "accepted"
    cand.stage = "hired"

    if job.requisition_id is not None:
        req = (
            await session.execute(
                select(JobRequisition).where(
                    JobRequisition.tenant_id == payload.tenant_id,
                    JobRequisition.id == job.requisition_id,
                )
            )
        ).scalar_one_or_none()
        if req is not None:
            req.hired_count += 1
            if req.hired_count >= req.headcount:
                req.status = "closed"

    pj_raw_token = secrets.token_urlsafe(32)
    pj = PreJoiner(
        tenant_id=payload.tenant_id,
        legal_entity_id=job.legal_entity_id,
        branch_id=job.branch_id,
        dept_id=job.dept_id,
        designation_id=job.designation_id,
        email=cand.email,
        full_name=cand.full_name,
        expected_doj=offer.proposed_doj,
        portal_token_hash=hashlib.sha256(pj_raw_token.encode("utf-8")).hexdigest(),
        token_expires_at=now + timedelta(days=14),
        status="invited",
        submitted_data_jsonb={"phone": cand.phone} if cand.phone else {},
    )
    session.add(pj)
    await session.flush()
    await deliver_pre_joiner_invite(pj, pj_raw_token)
    offer.pre_joiner_id = pj.id

    await write_audit_log(
        session=session,
        tenant_id=payload.tenant_id,
        actor_identity_id=None,
        action="recruitment.offer.accepted_prejoiner_created",
        entity_type="job_offer",
        entity_id=offer.id,
        after_jsonb={"pre_joiner_id": str(pj.id), "offer_number": offer.offer_number},
    )
    await session.flush()
    return _to_offer_response(
        offer,
        cand_name=cand.full_name,
        job_title=job.title,
        show_comp=True,
    )
