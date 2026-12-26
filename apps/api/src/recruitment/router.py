"""FastAPI router for Version 2 Recruitment, ATS, Scorecards, Public Careers & Offers."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.client_ip import extract_client_ip
from src.core.database import TenantContext, get_platform_db
from src.core.rate_limit import enforce_rate_limit
from src.core.redis import AuthVersionStore, get_auth_store
from src.identity.dependencies import (
    get_tenant_db,
    require_any_permission,
    require_permission,
)
from src.recruitment import service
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

router = APIRouter(prefix="/recruitment", tags=["Recruitment & ATS (Version 2)"])


# ---------------------------------------------------------------------------
# 1. Manpower Requisitions
# ---------------------------------------------------------------------------
@router.get("/requisitions", response_model=list[RequisitionResponse])
async def get_requisitions(
    ctx: TenantContext = Depends(
        require_any_permission("recruitment.view", "recruitment.create")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[RequisitionResponse]:
    return await service.list_requisitions(session, ctx)


@router.post(
    "/requisitions",
    response_model=RequisitionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_requisition(
    payload: RequisitionCreateRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> RequisitionResponse:
    return await service.create_requisition(session, ctx, payload)


@router.post("/requisitions/{req_id}/decision", response_model=RequisitionResponse)
async def decide_requisition(
    req_id: uuid.UUID,
    payload: RequisitionDecisionRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.approve")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> RequisitionResponse:
    return await service.decide_requisition(session, ctx, req_id, payload)


# ---------------------------------------------------------------------------
# 2. Job Openings & Public Hosted Careers Portal
# ---------------------------------------------------------------------------
@router.get("/jobs", response_model=list[JobPostingResponse])
async def get_job_postings(
    ctx: TenantContext = Depends(
        require_any_permission("recruitment.view", "recruitment.referral")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[JobPostingResponse]:
    return await service.list_job_postings(session, ctx)


@router.post("/jobs", response_model=JobPostingResponse, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobPostingCreateRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> JobPostingResponse:
    return await service.create_job_posting(session, ctx, payload)


@router.post("/jobs/{job_id}/status", response_model=JobPostingResponse)
async def change_job_status(
    job_id: uuid.UUID,
    payload: JobPostingStatusUpdateRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> JobPostingResponse:
    return await service.update_job_posting_status(session, ctx, job_id, payload)


@router.get("/public/careers/{tenant_slug}/jobs", response_model=list[PublicCareerJobItem])
async def get_public_careers_jobs(
    tenant_slug: str,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
) -> list[PublicCareerJobItem]:
    return await service.list_public_careers_jobs(session, tenant_slug)


@router.post(
    "/public/careers/{tenant_slug}/jobs/{job_id}/apply",
    response_model=CandidateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def apply_to_public_job(
    tenant_slug: str,
    job_id: uuid.UUID,
    payload: PublicCareerApplyRequest,
    request: Request,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> CandidateResponse:
    await enforce_rate_limit(
        auth_store,
        scope="careers_apply",
        identifier=extract_client_ip(request),
        limit=10,
        ttl_seconds=3600,
        message="Too many applications from this network. Please wait before trying again.",
    )
    return await service.apply_public_career_job(
        session, tenant_slug=tenant_slug, job_id=job_id, payload=payload
    )


# ---------------------------------------------------------------------------
# 3. Candidates & Employee Referrals
# ---------------------------------------------------------------------------
@router.get("/candidates", response_model=list[CandidateResponse])
async def get_candidates(
    job_posting_id: uuid.UUID | None = Query(default=None),
    stage: str | None = Query(default=None),
    ctx: TenantContext = Depends(require_permission("recruitment.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[CandidateResponse]:
    return await service.list_candidates(
        session, ctx, job_posting_id=job_posting_id, stage=stage
    )


@router.post(
    "/candidates",
    response_model=CandidateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_candidate_or_referral(
    payload: CandidateCreateRequest,
    ctx: TenantContext = Depends(
        require_any_permission("recruitment.create", "recruitment.referral")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CandidateResponse:
    return await service.create_candidate(session, ctx, payload)


@router.post("/candidates/{candidate_id}/stage", response_model=CandidateResponse)
async def move_candidate_stage(
    candidate_id: uuid.UUID,
    payload: CandidateStageUpdateRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> CandidateResponse:
    return await service.advance_candidate_stage(session, ctx, candidate_id, payload)


# ---------------------------------------------------------------------------
# 4. Interview Scheduling & Structured Scorecards
# ---------------------------------------------------------------------------
@router.get("/interviews", response_model=list[InterviewResponse])
async def get_interviews(
    candidate_id: uuid.UUID | None = Query(default=None),
    ctx: TenantContext = Depends(
        require_any_permission("recruitment.view", "recruitment.feedback")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[InterviewResponse]:
    return await service.list_interviews(session, ctx, candidate_id=candidate_id)


@router.post(
    "/interviews",
    response_model=InterviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def schedule_candidate_interview(
    payload: InterviewScheduleRequest,
    ctx: TenantContext = Depends(require_permission("recruitment.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> InterviewResponse:
    return await service.schedule_interview(session, ctx, payload)


@router.post("/interviews/{interview_id}/scorecard", response_model=InterviewResponse)
async def submit_scorecard(
    interview_id: uuid.UUID,
    payload: InterviewScorecardSubmitRequest,
    ctx: TenantContext = Depends(
        require_any_permission("recruitment.feedback", "recruitment.edit")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> InterviewResponse:
    return await service.submit_interview_scorecard(session, ctx, interview_id, payload)


# ---------------------------------------------------------------------------
# 5. Job Offers, Branded Offer PDF & Candidate Acceptance Portal
# ---------------------------------------------------------------------------
@router.get("/offers", response_model=list[JobOfferResponse])
async def get_offers(
    ctx: TenantContext = Depends(require_permission("recruitment.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[JobOfferResponse]:
    return await service.list_offers(session, ctx)


@router.post("/offers", response_model=JobOfferResponse, status_code=status.HTTP_201_CREATED)
async def issue_offer(
    payload: JobOfferCreateRequest,
    ctx: TenantContext = Depends(
        require_permission("recruitment.create", sensitive_flag="emp.compensation.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> JobOfferResponse:
    return await service.create_job_offer(session, ctx, payload)


@router.get("/offers/{offer_id}/pdf")
async def download_offer_pdf(
    offer_id: uuid.UUID,
    ctx: TenantContext = Depends(
        require_permission("recruitment.view", sensitive_flag="emp.compensation.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> Response:
    pdf_bytes = await service.generate_offer_letter_pdf(session, ctx, offer_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="offer_{offer_id}.pdf"'},
    )


@router.post("/public/offers/{offer_id}/respond", response_model=JobOfferResponse)
async def respond_public_offer(
    offer_id: uuid.UUID,
    payload: PublicOfferDecisionRequest,
    session: AsyncSession = Depends(get_platform_db, scope="function"),
) -> JobOfferResponse:
    return await service.respond_to_public_offer(session, offer_id, payload)
