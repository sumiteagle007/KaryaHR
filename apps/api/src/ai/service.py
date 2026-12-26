"""RBAC-Enforced AI HR Co-Pilot & Zero-Raw-SQL Conversational Analytics Service (ST-806)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ai.engine import (
    aggregate_report_rows_decimal,
    build_communication_draft,
    classify_copilot_intent,
    evaluate_ai_guardrails,
    rank_policy_citations,
    redact_pii_for_llm,
    suggested_prompts_for_permissions,
    translate_nl_to_analytics_spec,
)
from src.ai.models import AiConversation, AiDraftProposal, AiMessage
from src.ai.schemas import (
    AiAskRequest,
    AiAskResponse,
    AiConversationItem,
    AiDataPreviewRow,
    AiDraftDecisionRequest,
    AiDraftResponse,
    AiDraftSummary,
    AiMessageItem,
    ConversationalAnalyticsRequest,
    ConversationalAnalyticsResponse,
    PolicyCitationItem,
)
from src.attendance.models import AttendanceDaily
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.employees.models import Employee, EmployeeDocument
from src.ess.models import Announcement, PolicyDocument
from src.identity.dependencies import (
    build_employee_target_context,
    load_actor_grants,
    load_actor_reporting_sets,
)
from src.identity.rbac import DataScope, evaluate_tuple_permission, has_capability_grant
from src.identity.service import write_audit_log
from src.leave.models import LeaveRequest, LeaveType
from src.onboarding.models import OnboardingTask, PreJoiner
from src.org.models import LegalEntity
from src.payroll.models import PayrollItem, PayrollRun
from src.reports.service import run_standard_report


async def _resolve_company_name(session: AsyncSession, tenant_id: uuid.UUID) -> str:
    name = (
        await session.execute(
            select(LegalEntity.name)
            .where(
                LegalEntity.tenant_id == tenant_id,
                LegalEntity.deleted_at.is_(None),
            )
            .order_by(LegalEntity.is_default.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return name or "KaryaHR Workspace"


async def get_suggested_prompts(session: AsyncSession, ctx: TenantContext) -> list[str]:
    grants = await load_actor_grants(session, ctx)
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    return suggested_prompts_for_permissions(perms, flags)


async def list_conversations(
    session: AsyncSession, ctx: TenantContext
) -> list[AiConversationItem]:
    rows = (
        await session.execute(
            select(AiConversation)
            .where(
                AiConversation.tenant_id == ctx.tenant_id,
                AiConversation.membership_id == ctx.membership_id,
                AiConversation.deleted_at.is_(None),
            )
            .order_by(AiConversation.updated_at.desc())
            .limit(30)
        )
    ).scalars().all()
    return [
        AiConversationItem(
            id=c.id,
            title=c.title,
            context_module=c.context_module,
            updated_at=c.updated_at,
        )
        for c in rows
    ]


async def list_conversation_messages(
    session: AsyncSession,
    ctx: TenantContext,
    conversation_id: uuid.UUID,
) -> list[AiMessageItem]:
    conv = (
        await session.execute(
            select(AiConversation).where(
                AiConversation.tenant_id == ctx.tenant_id,
                AiConversation.id == conversation_id,
                AiConversation.membership_id == ctx.membership_id,
                AiConversation.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        raise NotFoundError("AI conversation not found.")

    msgs = (
        await session.execute(
            select(AiMessage)
            .where(
                AiMessage.tenant_id == ctx.tenant_id,
                AiMessage.conversation_id == conv.id,
                AiMessage.deleted_at.is_(None),
            )
            .order_by(AiMessage.created_at.asc())
        )
    ).scalars().all()
    return [
        AiMessageItem(
            id=m.id,
            role=m.role,
            intent_code=m.intent_code,
            guardrail_status=m.guardrail_status,
            redacted_content=m.redacted_content,
            structured_payload=dict(m.structured_payload_jsonb or {}),
            created_at=m.created_at,
        )
        for m in msgs
    ]


async def list_pending_drafts(
    session: AsyncSession, ctx: TenantContext
) -> list[AiDraftResponse]:
    rows = (
        await session.execute(
            select(AiDraftProposal)
            .where(
                AiDraftProposal.tenant_id == ctx.tenant_id,
                AiDraftProposal.deleted_at.is_(None),
            )
            .order_by(AiDraftProposal.created_at.desc())
            .limit(25)
        )
    ).scalars().all()
    return [
        AiDraftResponse(
            id=d.id,
            draft_type=d.draft_type,
            title=d.title,
            body=d.body,
            status=d.status,
            published_entity_id=d.published_entity_id,
            confirmed_at=d.confirmed_at,
            created_at=d.created_at,
        )
        for d in rows
    ]


async def ask_copilot(
    session: AsyncSession,
    ctx: TenantContext,
    payload: AiAskRequest,
) -> AiAskResponse:
    """Process an AI HR Co-Pilot prompt with PII redaction, guardrails & RBAC tool calling."""
    grants = await load_actor_grants(session, ctx)
    non_self_grants = [g for g in grants if g.data_scope != DataScope.SELF]
    perms = {p for g in grants for p in g.permissions}
    flags = {f for g in grants for f in g.sensitive_flags}
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)

    redacted_prompt = redact_pii_for_llm(payload.prompt.strip())
    followups = suggested_prompts_for_permissions(perms, flags)

    conv: AiConversation | None = None
    if payload.conversation_id is not None:
        conv = (
            await session.execute(
                select(AiConversation).where(
                    AiConversation.tenant_id == ctx.tenant_id,
                    AiConversation.id == payload.conversation_id,
                    AiConversation.membership_id == ctx.membership_id,
                    AiConversation.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if conv is None:
            raise NotFoundError("AI conversation not found.")
    else:
        conv = AiConversation(
            tenant_id=ctx.tenant_id,
            membership_id=ctx.membership_id,
            title=redacted_prompt[:90],
            context_module=payload.context_module.strip() or "general",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(conv)
        await session.flush()

    guardrail_state, block_reason = evaluate_ai_guardrails(payload.prompt)
    intent = (
        "guardrail_intercept"
        if guardrail_state != "allowed"
        else classify_copilot_intent(payload.prompt)
    )

    session.add(
        AiMessage(
            tenant_id=ctx.tenant_id,
            conversation_id=conv.id,
            membership_id=ctx.membership_id,
            role="user",
            intent_code=intent,
            redacted_content=redacted_prompt,
            structured_payload_jsonb={},
            guardrail_status=guardrail_state,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )

    citations: list[PolicyCitationItem] = []
    data_rows: list[AiDataPreviewRow] = []
    draft_summary: AiDraftSummary | None = None
    final_guardrail: str = guardrail_state
    answer_md = block_reason or ""

    today = datetime.now(UTC).date()

    if guardrail_state == "allowed":
        if intent == "policy_qa":
            pols = (
                await session.execute(
                    select(PolicyDocument).where(
                        PolicyDocument.tenant_id == ctx.tenant_id,
                        PolicyDocument.is_active.is_(True),
                        PolicyDocument.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            ranked = rank_policy_citations(
                redacted_prompt,
                [
                    {
                        "id": p.id,
                        "title": p.title,
                        "version_label": p.version_label,
                        "category": p.category,
                        "content": p.content_or_s3_key,
                    }
                    for p in pols
                ],
            )
            citations = [PolicyCitationItem(**c) for c in ranked]
            if not citations:
                answer_md = (
                    "I could not find an active company policy document matching your question. "
                    "Please check **ESS & Policies** or submit an HR Query so HR can clarify."
                )
            else:
                top = citations[0]
                answer_md = (
                    f"Based on **{top.title} ({top.version_label})**:\n\n"
                    f"> {top.excerpt}\n\n"
                    f"Source citation(s) verified from your workspace Policy Library ({len(citations)} match)."
                )

        elif intent == "onboarding_incomplete":
            if not non_self_grants or not any(
                "emp.view" in g.permissions or "emp.edit" in g.permissions
                for g in non_self_grants
            ):
                final_guardrail = "blocked_rbac"
                answer_md = (
                    "Access Restricted: Viewing organization-wide incomplete onboarding and "
                    "pre-joiner KYC records requires HR or Manager permissions."
                )
            else:
                pjs = (
                    await session.execute(
                        select(PreJoiner).where(
                            PreJoiner.tenant_id == ctx.tenant_id,
                            PreJoiner.status != "converted",
                            PreJoiner.deleted_at.is_(None),
                        )
                    )
                ).scalars().all()
                for pj in pjs[:10]:
                    data_rows.append(
                        AiDataPreviewRow(
                            label=pj.full_name,
                            detail=f"Pre-Joiner KYC ({pj.status}) • Expected DOJ {pj.expected_doj}",
                            badge=pj.status,
                            href="/onboarding",
                        )
                    )
                tasks = (
                    await session.execute(
                        select(OnboardingTask, Employee)
                        .join(
                            Employee,
                            (Employee.id == OnboardingTask.employee_id)
                            & (Employee.tenant_id == OnboardingTask.tenant_id),
                        )
                        .where(
                            OnboardingTask.tenant_id == ctx.tenant_id,
                            OnboardingTask.completed_at.is_(None),
                            OnboardingTask.deleted_at.is_(None),
                        )
                    )
                ).all()
                for tsk, emp in tasks:
                    target = build_employee_target_context(
                        target_membership_id=emp.membership_id,
                        target_entity_id=emp.legal_entity_id,
                        target_branch_id=emp.branch_id,
                        target_dept_id=emp.dept_id,
                        target_emp_id=emp.id,
                        direct_report_ids=direct_ids,
                        subtree_ids=subtree_ids,
                    )
                    if evaluate_tuple_permission(
                        non_self_grants,
                        actor_membership_id=ctx.membership_id,
                        required_permission="emp.view",
                        target=target,
                    ):
                        data_rows.append(
                            AiDataPreviewRow(
                                label=f"{emp.first_name} {emp.last_name} ({emp.emp_code})",
                                detail=f"Pending {tsk.category.upper()} checklist: {tsk.title}",
                                badge="incomplete",
                                href="/onboarding",
                            )
                        )
                        if len(data_rows) >= 15:
                            break
                answer_md = (
                    f"Found **{len(data_rows)}** open pre-joiner / onboarding checklist item(s) "
                    "within your authorized scope."
                )

        elif intent == "probation_or_doc_expiry":
            horizon = today + timedelta(days=45)
            emps = (
                await session.execute(
                    select(Employee).where(
                        Employee.tenant_id == ctx.tenant_id,
                        Employee.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            emp_map = {e.id: e for e in emps}
            for emp in emps:
                if (
                    emp.status == "probation"
                    and emp.probation_end_date is not None
                    and emp.probation_end_date <= horizon
                ):
                    target = build_employee_target_context(
                        target_membership_id=emp.membership_id,
                        target_entity_id=emp.legal_entity_id,
                        target_branch_id=emp.branch_id,
                        target_dept_id=emp.dept_id,
                        target_emp_id=emp.id,
                        direct_report_ids=direct_ids,
                        subtree_ids=subtree_ids,
                    )
                    if evaluate_tuple_permission(
                        grants,
                        actor_membership_id=ctx.membership_id,
                        required_permission="emp.view",
                        target=target,
                    ):
                        data_rows.append(
                            AiDataPreviewRow(
                                label=f"{emp.first_name} {emp.last_name} ({emp.emp_code})",
                                detail=f"Probation ending on {emp.probation_end_date.isoformat()}",
                                badge="probation",
                                href="/employees",
                            )
                        )
            docs = (
                await session.execute(
                    select(EmployeeDocument).where(
                        EmployeeDocument.tenant_id == ctx.tenant_id,
                        EmployeeDocument.expiry_date.is_not(None),
                        EmployeeDocument.expiry_date <= horizon,
                        EmployeeDocument.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            for doc in docs:
                emp_obj = emp_map.get(doc.employee_id)
                if emp_obj is None:
                    continue
                target = build_employee_target_context(
                    target_membership_id=emp_obj.membership_id,
                    target_entity_id=emp_obj.legal_entity_id,
                    target_branch_id=emp_obj.branch_id,
                    target_dept_id=emp_obj.dept_id,
                    target_emp_id=emp_obj.id,
                    direct_report_ids=direct_ids,
                    subtree_ids=subtree_ids,
                )
                if evaluate_tuple_permission(
                    grants,
                    actor_membership_id=ctx.membership_id,
                    required_permission="emp.view",
                    target=target,
                ):
                    exp_str = doc.expiry_date.isoformat() if doc.expiry_date else ""
                    data_rows.append(
                        AiDataPreviewRow(
                            label=f"{emp_obj.first_name} {emp_obj.last_name} ({emp_obj.emp_code})",
                            detail=f"Document '{doc.doc_type}' expires on {exp_str}",
                            badge="expiring_doc",
                            href="/employees",
                        )
                    )
            answer_md = (
                f"Identified **{len(data_rows)}** upcoming probation confirmation(s) or expiring "
                f"document(s) due within the next 45 days (through {horizon.isoformat()})."
            )

        elif intent == "attendance_irregularities":
            window_start = today - timedelta(days=30)
            att_rows = (
                await session.execute(
                    select(AttendanceDaily, Employee)
                    .join(
                        Employee,
                        (Employee.id == AttendanceDaily.employee_id)
                        & (Employee.tenant_id == AttendanceDaily.tenant_id),
                    )
                    .where(
                        AttendanceDaily.tenant_id == ctx.tenant_id,
                        AttendanceDaily.work_date >= window_start,
                    )
                    .order_by(AttendanceDaily.work_date.desc())
                )
            ).all()
            for att, emp in att_rows:
                if att.status not in {"missing_punch", "absent"} and att.late_mins <= 0:
                    continue
                target = build_employee_target_context(
                    target_membership_id=emp.membership_id,
                    target_entity_id=emp.legal_entity_id,
                    target_branch_id=emp.branch_id,
                    target_dept_id=emp.dept_id,
                    target_emp_id=emp.id,
                    direct_report_ids=direct_ids,
                    subtree_ids=subtree_ids,
                )
                if evaluate_tuple_permission(
                    grants,
                    actor_membership_id=ctx.membership_id,
                    required_permission="attendance.view",
                    target=target,
                ):
                    data_rows.append(
                        AiDataPreviewRow(
                            label=f"{emp.first_name} {emp.last_name} ({emp.emp_code})",
                            detail=f"{att.work_date.isoformat()} • Status: {att.status} • Late: {att.late_mins}m",
                            badge=att.status,
                            href="/attendance",
                        )
                    )
                    if len(data_rows) >= 15:
                        break
            answer_md = (
                f"Found **{len(data_rows)}** attendance irregularity record(s) (missing punches, "
                f"absences, or late arrivals) since {window_start.isoformat()} in your scope."
            )

        elif intent == "pending_leaves":
            lv_rows = (
                await session.execute(
                    select(LeaveRequest, Employee, LeaveType.code)
                    .join(
                        Employee,
                        (Employee.id == LeaveRequest.employee_id)
                        & (Employee.tenant_id == LeaveRequest.tenant_id),
                    )
                    .join(
                        LeaveType,
                        (LeaveType.id == LeaveRequest.leave_type_id)
                        & (LeaveType.tenant_id == LeaveRequest.tenant_id),
                    )
                    .where(
                        LeaveRequest.tenant_id == ctx.tenant_id,
                        LeaveRequest.status == "pending",
                        LeaveRequest.deleted_at.is_(None),
                    )
                    .order_by(LeaveRequest.start_date.asc())
                )
            ).all()
            for req, emp, lcode in lv_rows:
                target = build_employee_target_context(
                    target_membership_id=emp.membership_id,
                    target_entity_id=emp.legal_entity_id,
                    target_branch_id=emp.branch_id,
                    target_dept_id=emp.dept_id,
                    target_emp_id=emp.id,
                    direct_report_ids=direct_ids,
                    subtree_ids=subtree_ids,
                )
                if evaluate_tuple_permission(
                    grants,
                    actor_membership_id=ctx.membership_id,
                    required_permission="leave.view",
                    target=target,
                ):
                    data_rows.append(
                        AiDataPreviewRow(
                            label=f"{emp.first_name} {emp.last_name} ({emp.emp_code})",
                            detail=(
                                f"{lcode} • {req.start_date.isoformat()} → {req.end_date.isoformat()} "
                                f"({req.chargeable_days}d)"
                            ),
                            badge="pending",
                            href="/inbox",
                        )
                    )
                    if len(data_rows) >= 15:
                        break
            answer_md = (
                f"There are **{len(data_rows)}** pending leave request(s) visible within your "
                "approval/view scope."
            )

        elif intent == "payroll_exceptions":
            if not has_capability_grant(
                grants,
                required_permission="payroll.run.view",
                required_sensitive_flag="payroll.run.view",
            ):
                final_guardrail = "blocked_rbac"
                answer_md = (
                    "Access Restricted: Payroll exceptions and run financials require both "
                    "`payroll.run.view` permission and sensitive payroll visibility."
                )
            else:
                latest_run = (
                    await session.execute(
                        select(PayrollRun)
                        .where(
                            PayrollRun.tenant_id == ctx.tenant_id,
                            PayrollRun.deleted_at.is_(None),
                        )
                        .order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if latest_run is None:
                    answer_md = "No payroll runs have been computed for this workspace yet."
                else:
                    items = (
                        await session.execute(
                            select(PayrollItem, Employee)
                            .join(
                                Employee,
                                (Employee.id == PayrollItem.employee_id)
                                & (Employee.tenant_id == PayrollItem.tenant_id),
                            )
                            .where(
                                PayrollItem.tenant_id == ctx.tenant_id,
                                PayrollItem.payroll_run_id == latest_run.id,
                                PayrollItem.deleted_at.is_(None),
                            )
                        )
                    ).all()
                    for item, emp in items:
                        if item.payout_status == "on_hold" or item.net_pay <= Decimal("0.00"):
                            reason = item.hold_reason or (
                                "Zero / Negative Net Pay" if item.net_pay <= Decimal("0.00") else "On Hold"
                            )
                            data_rows.append(
                                AiDataPreviewRow(
                                    label=f"{emp.first_name} {emp.last_name} ({emp.emp_code})",
                                    detail=f"Net ₹{item.net_pay:.2f} • {reason}",
                                    badge=item.payout_status,
                                    href="/payroll",
                                )
                            )
                    period_lbl = f"{latest_run.pay_year}-{latest_run.pay_month:02d}"
                    answer_md = (
                        f"Payroll Run **{period_lbl}** (`{latest_run.status}`): "
                        f"**{len(data_rows)}** exception/held item(s) across "
                        f"**{latest_run.total_employees}** processed employees."
                    )

        elif intent == "draft_communication":
            if "ai.draft.confirm" not in perms:
                final_guardrail = "blocked_rbac"
                answer_md = (
                    "Access Restricted: Generating company-wide communication drafts requires "
                    "HR Head, Company Admin, or Company Owner authorization."
                )
            else:
                company_name = await _resolve_company_name(session, ctx.tenant_id)
                draft_title, draft_body = build_communication_draft(redacted_prompt, company_name)
                proposal = AiDraftProposal(
                    tenant_id=ctx.tenant_id,
                    conversation_id=conv.id,
                    created_by_membership_id=ctx.membership_id,
                    draft_type="announcement",
                    title=draft_title,
                    body=draft_body,
                    target_scope_jsonb={"scope": "all"},
                    status="pending_confirmation",
                    created_by=ctx.identity_id,
                    updated_by=ctx.identity_id,
                )
                session.add(proposal)
                await session.flush()
                draft_summary = AiDraftSummary(
                    draft_id=proposal.id,
                    draft_type=proposal.draft_type,
                    title=proposal.title,
                    body=proposal.body,
                    status=proposal.status,
                    requires_human_confirmation=True,
                )
                answer_md = (
                    "Prepared an **AI Draft Announcement** below. Nothing has been sent or "
                    "published—review, edit if needed, and click **Confirm & Publish** to post."
                )

        else:
            # Default RBAC-scoped workforce summary
            emps = (
                await session.execute(
                    select(Employee).where(
                        Employee.tenant_id == ctx.tenant_id,
                        Employee.status.in_(("active", "probation", "notice")),
                        Employee.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            scoped_count = 0
            prob_count = 0
            for emp in emps:
                target = build_employee_target_context(
                    target_membership_id=emp.membership_id,
                    target_entity_id=emp.legal_entity_id,
                    target_branch_id=emp.branch_id,
                    target_dept_id=emp.dept_id,
                    target_emp_id=emp.id,
                    direct_report_ids=direct_ids,
                    subtree_ids=subtree_ids,
                )
                if evaluate_tuple_permission(
                    grants,
                    actor_membership_id=ctx.membership_id,
                    required_permission="emp.view",
                    target=target,
                ):
                    scoped_count += 1
                    if emp.status == "probation":
                        prob_count += 1
            answer_md = (
                f"Workspace Snapshot (scoped to your role): **{scoped_count}** active/probation/notice "
                f"employee record(s) visible (**{prob_count}** currently on probation). "
                "Try one of the suggested prompts below for policies, leaves, attendance, or analytics."
            )

    answer_md = redact_pii_for_llm(answer_md)
    assistant_msg = AiMessage(
        tenant_id=ctx.tenant_id,
        conversation_id=conv.id,
        membership_id=ctx.membership_id,
        role="assistant",
        intent_code=intent,
        redacted_content=answer_md,
        structured_payload_jsonb={
            "citations": [c.model_dump(mode="json") for c in citations],
            "data_rows": [r.model_dump(mode="json") for r in data_rows],
            "draft_proposal": draft_summary.model_dump(mode="json") if draft_summary else None,
        },
        guardrail_status=final_guardrail,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(assistant_msg)
    conv.updated_at = datetime.now(UTC)
    await session.flush()

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="ai.copilot.query",
        entity_type="ai_conversation",
        entity_id=conv.id,
        after_jsonb={
            "ai_assisted": True,
            "intent_code": intent,
            "guardrail_status": final_guardrail,
        },
        support_grant_id=ctx.support_grant_id,
    )

    return AiAskResponse(
        conversation_id=conv.id,
        message_id=assistant_msg.id,
        intent_code=intent,
        guardrail_status=final_guardrail,  # type: ignore[arg-type]
        redacted_prompt=redacted_prompt,
        answer_markdown=answer_md,
        citations=citations,
        data_rows=data_rows,
        draft_proposal=draft_summary,
        suggested_followups=followups,
        created_at=assistant_msg.created_at,
    )


async def decide_draft_proposal(
    session: AsyncSession,
    ctx: TenantContext,
    draft_id: uuid.UUID,
    payload: AiDraftDecisionRequest,
) -> AiDraftResponse:
    """Human-in-the-Loop confirmation or discard of an AI-generated communication draft."""
    draft = (
        await session.execute(
            select(AiDraftProposal).where(
                AiDraftProposal.tenant_id == ctx.tenant_id,
                AiDraftProposal.id == draft_id,
                AiDraftProposal.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if draft is None:
        raise NotFoundError("AI draft proposal not found.")
    if draft.status != "pending_confirmation":
        raise ConflictError(
            f"AI draft proposal is already '{draft.status}'.",
            code="AI_DRAFT_ALREADY_DECIDED",
        )

    now = datetime.now(UTC)
    if payload.edited_title:
        draft.title = redact_pii_for_llm(payload.edited_title.strip())
    if payload.edited_body:
        draft.body = redact_pii_for_llm(payload.edited_body.strip())

    if payload.action == "discard":
        draft.status = "discarded"
        draft.confirmed_by_membership_id = ctx.membership_id
        draft.confirmed_at = now
        draft.updated_by = ctx.identity_id
        await session.flush()
    else:
        ann = Announcement(
            tenant_id=ctx.tenant_id,
            title=draft.title,
            content=draft.body,
            target_scope_jsonb=dict(draft.target_scope_jsonb or {"scope": "all"}),
            is_pinned=payload.is_pinned,
            published_at=now,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(ann)
        await session.flush()

        draft.status = "confirmed_published"
        draft.published_entity_id = ann.id
        draft.confirmed_by_membership_id = ctx.membership_id
        draft.confirmed_at = now
        draft.updated_by = ctx.identity_id

        await write_audit_log(
            session=session,
            tenant_id=ctx.tenant_id,
            actor_identity_id=ctx.identity_id,
            action="ai.draft.confirmed_published",
            entity_type="announcement",
            entity_id=ann.id,
            after_jsonb={"ai_assisted": True, "draft_id": str(draft.id)},
            support_grant_id=ctx.support_grant_id,
        )
        await session.flush()

    return AiDraftResponse(
        id=draft.id,
        draft_type=draft.draft_type,
        title=draft.title,
        body=draft.body,
        status=draft.status,
        published_entity_id=draft.published_entity_id,
        confirmed_at=draft.confirmed_at,
        created_at=draft.created_at,
    )


async def run_conversational_analytics(
    session: AsyncSession,
    ctx: TenantContext,
    payload: ConversationalAnalyticsRequest,
) -> ConversationalAnalyticsResponse:
    """Execute NL -> ValidatedAnalyticsSpec -> RBAC Report Engine (zero raw SQL, zero hallucination)."""
    redacted_q = redact_pii_for_llm(payload.query.strip())
    guardrail_state, block_reason = evaluate_ai_guardrails(payload.query)
    if guardrail_state != "allowed":
        raise ForbiddenError(
            block_reason or "Analytics query blocked by AI Security Guardrail.",
            code="AI_GUARDRAIL_BLOCKED",
        )

    today = datetime.now(UTC).date()
    spec = translate_nl_to_analytics_spec(redacted_q, reference_today=today)
    eff_from = payload.date_from or spec.date_from
    eff_to = payload.date_to or spec.date_to

    # Delegates to RBAC-enforced standard report engine (enforces payroll.run.view sensitive flag!)
    report = await run_standard_report(
        session,
        ctx,
        spec.report_code,
        branch_id=payload.branch_id,
        dept_id=payload.dept_id,
        date_from=eff_from,
        date_to=eff_to,
    )

    series = aggregate_report_rows_decimal(
        report.rows,
        group_by=spec.group_by,
        metric=spec.metric,
        unit=spec.unit,
    )

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="ai.analytics.queried",
        entity_type="report",
        entity_id=None,
        after_jsonb={
            "ai_assisted": True,
            "report_code": spec.report_code,
            "group_by": spec.group_by,
            "metric": spec.metric,
            "total_source_rows": report.total_rows,
        },
        support_grant_id=ctx.support_grant_id,
    )

    return ConversationalAnalyticsResponse(
        redacted_query=redacted_q,
        report_code=report.code,
        report_name=report.name,
        metric_definition=spec.metric_definition,
        resolved_filters={
            "report_code": spec.report_code,
            "group_by": spec.group_by,
            "metric": spec.metric,
            "date_from": eff_from.isoformat() if eff_from else None,
            "date_to": eff_to.isoformat() if eff_to else None,
            "branch_id": str(payload.branch_id) if payload.branch_id else None,
            "dept_id": str(payload.dept_id) if payload.dept_id else None,
        },
        chart_series=series,
        table_columns=report.columns,
        table_rows=report.rows[:50],
        total_source_rows=report.total_rows,
        export_csv_path=f"/api/v1/reports/{report.code}/export",
        generated_at=report.generated_at,
    )
