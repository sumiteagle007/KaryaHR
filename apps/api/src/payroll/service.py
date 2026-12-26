"""Transactional Payroll Service: Statutory packs, YTD, Pay Runs, 2-Stage Lock, Holds & ESS Tax."""

from __future__ import annotations

import calendar
import logging
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.models import AttendanceDaily, AttendancePolicy, HolidayCalendar
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from src.core.security import decrypt_secret, verify_totp
from src.employees.models import (
    Employee,
    EmployeeCompHistory,
    EmployeeJobHistory,
    EmployeeSensitiveData,
)
from src.identity.dependencies import actor_can_access_employee, load_actor_grants
from src.identity.models import Identity
from src.identity.service import write_audit_log
from src.leave.models import LeaveRequest, LeaveType
from src.org.models import Branch, LegalEntity, PayGroup
from src.payroll.engine import (
    AdhocLineInput,
    SegmentPayrollInput,
    compute_backdated_arrears,
    compute_denominator_days,
    compute_mom_reconciliation,
    compute_payable_and_lop_days,
    compute_segmented_employee_payroll,
    deduplicate_employee_ids_preserving_order,
    indian_financial_year_info,
    validate_payroll_transition,
    validate_ytd_import,
)
from src.payroll.exports import (
    BankPayoutRow,
    EcrMemberRow,
    EsiMemberRow,
    build_payslip_pdf_bytes,
    decrypt_payslip_pdf,
    derive_payslip_password,
    encrypt_payslip_pdf,
    generate_bank_neft_csv,
    generate_epf_ecr_txt,
    generate_esi_return_csv,
    generate_pt_lwf_summary_csv,
)
from src.payroll.formula import (
    DEFAULT_INDIA_SALARY_COMPONENTS,
    parse_component_specs,
)
from src.payroll.models import (
    DisbursementBatch,
    EmployeeLoan,
    PayrollAdhocInput,
    PayrollHold,
    PayrollItem,
    PayrollItemLine,
    PayrollReconciliationSnapshot,
    PayrollRun,
    PayrollYtdImport,
    SalaryStructure,
    StatutoryRulePack,
    StatutoryRuleVersion,
    TaxDeclaration,
)
from src.payroll.schemas import (
    AdhocInputCreateRequest,
    AdhocInputResponse,
    FinalizeStage2Request,
    HoldReleaseBatchRequest,
    HoldReleaseBatchResponse,
    LoanCreateRequest,
    LoanResponse,
    PayrollHoldToggleRequest,
    PayrollItemLineResponse,
    PayrollItemResponse,
    PayrollRunCreateRequest,
    PayrollRunResponse,
    ReconciliationResponse,
    SalaryStructureCreateRequest,
    SalaryStructureResponse,
    Stage1UnlockRequest,
    StatutoryRuleOut,
    TaxDeclarationResponse,
    TaxDeclarationUpsertRequest,
    TaxDeclarationVerifyRequest,
    YtdImportResponse,
    YtdImportUpsertRequest,
)
from src.payroll.statutory import (
    RuleRecord,
    build_seed_india_rule_packs,
    calculate_monthly_tds,
    resolve_effective_rule,
)
from src.payroll.tasks import (
    PAYSLIP_CHUNK_SIZE,
    chunk_items,
    generate_payslip_chunk_task,
)
from src.platform.models import Tenant

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")


# ---------------------------------------------------------------------------
# 1. Statutory Rule Packs
# ---------------------------------------------------------------------------
async def _load_published_rule_records(
    session: AsyncSession, country_code: str = "IN"
) -> list[RuleRecord]:
    stmt = (
        select(StatutoryRulePack, StatutoryRuleVersion)
        .join(StatutoryRuleVersion, StatutoryRuleVersion.rule_pack_id == StatutoryRulePack.id)
        .where(
            StatutoryRulePack.country_code == country_code.upper(),
            StatutoryRuleVersion.status == "published",
        )
    )
    rows = (await session.execute(stmt)).all()
    if not rows:
        return build_seed_india_rule_packs()
    return [
        RuleRecord(
            country_code=pack.country_code,
            state_code=pack.state_code,
            rule_type=pack.rule_type,
            version_no=ver.version_no,
            effective_from=ver.effective_from,
            effective_to=ver.effective_to,
            status=ver.status,
            rules_jsonb=dict(ver.rules_jsonb or {}),
        )
        for pack, ver in rows
    ]


async def list_statutory_rules(session: AsyncSession) -> list[StatutoryRuleOut]:
    stmt = (
        select(StatutoryRulePack, StatutoryRuleVersion)
        .join(StatutoryRuleVersion, StatutoryRuleVersion.rule_pack_id == StatutoryRulePack.id)
        .order_by(StatutoryRulePack.rule_type, StatutoryRulePack.state_code)
    )
    rows = (await session.execute(stmt)).all()
    return [
        StatutoryRuleOut(
            pack_id=p.id,
            version_id=v.id,
            country_code=p.country_code,
            state_code=p.state_code,
            rule_type=p.rule_type,
            name=p.name,
            version_no=v.version_no,
            effective_from=v.effective_from,
            effective_to=v.effective_to,
            status=v.status,
            validated_by_ca=v.validated_by_ca,
            rules_jsonb=dict(v.rules_jsonb or {}),
        )
        for p, v in rows
    ]


async def seed_default_india_statutory_rules(
    session: AsyncSession, ctx: TenantContext
) -> list[StatutoryRuleOut]:
    existing = await list_statutory_rules(session)
    existing_keys = {(r.country_code, r.state_code, r.rule_type) for r in existing}
    for rec in build_seed_india_rule_packs():
        key = (rec.country_code, rec.state_code, rec.rule_type)
        if key in existing_keys:
            continue
        loc = f" ({rec.state_code})" if rec.state_code else ""
        pack = StatutoryRulePack(
            country_code=rec.country_code,
            state_code=rec.state_code,
            rule_type=rec.rule_type,
            name=f"India {rec.rule_type}{loc} Baseline Pack",
        )
        session.add(pack)
        await session.flush()
        ver = StatutoryRuleVersion(
            rule_pack_id=pack.id,
            version_no=rec.version_no,
            effective_from=rec.effective_from,
            effective_to=rec.effective_to,
            rules_jsonb=rec.rules_jsonb,
            status="published",
            validated_by_ca="CA Seed Template (UAT Baseline)",
        )
        session.add(ver)
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="statutory.seed_defaults",
        entity_type="statutory_rule_packs",
    )
    await session.flush()
    return await list_statutory_rules(session)


# ---------------------------------------------------------------------------
# 2. Salary Structures
# ---------------------------------------------------------------------------
async def list_salary_structures(
    session: AsyncSession, ctx: TenantContext
) -> list[SalaryStructureResponse]:
    rows = (
        await session.execute(
            select(SalaryStructure).where(
                SalaryStructure.tenant_id == ctx.tenant_id,
                SalaryStructure.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    return [
        SalaryStructureResponse(
            id=s.id,
            legal_entity_id=s.legal_entity_id,
            name=s.name,
            description=s.description,
            components=list(s.components_formula_jsonb or []),
            is_active=s.is_active,
        )
        for s in rows
    ]


async def create_salary_structure(
    session: AsyncSession, ctx: TenantContext, payload: SalaryStructureCreateRequest
) -> SalaryStructureResponse:
    raw_comps = [c.model_dump() for c in payload.components]
    parse_component_specs(raw_comps)  # Validates syntax, unknown vars & cycles

    struct = SalaryStructure(
        tenant_id=ctx.tenant_id,
        legal_entity_id=payload.legal_entity_id,
        name=payload.name.strip(),
        description=payload.description,
        components_formula_jsonb=raw_comps,
        is_active=True,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(struct)
    await session.flush()
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.structure.created",
        entity_type="salary_structure",
        entity_id=struct.id,
        after_jsonb={"name": struct.name},
    )
    return SalaryStructureResponse(
        id=struct.id,
        legal_entity_id=struct.legal_entity_id,
        name=struct.name,
        description=struct.description,
        components=list(struct.components_formula_jsonb),
        is_active=struct.is_active,
    )


# ---------------------------------------------------------------------------
# 3. Mid-Year YTD Imports, Ad-Hoc Inputs & Loans
# ---------------------------------------------------------------------------
async def upsert_ytd_import(
    session: AsyncSession, ctx: TenantContext, payload: YtdImportUpsertRequest
) -> YtdImportResponse:
    warnings = validate_ytd_import(
        financial_year=payload.financial_year,
        months_elapsed=payload.months_elapsed,
        ytd_gross=payload.ytd_gross,
        ytd_tds=payload.ytd_tds,
        ytd_epf=payload.ytd_epf,
        ytd_esi=payload.ytd_esi,
        ytd_pt=payload.ytd_pt,
        prev_emp_income=payload.prev_emp_income,
        prev_emp_tds=payload.prev_emp_tds,
    )

    existing = (
        await session.execute(
            select(PayrollYtdImport).where(
                PayrollYtdImport.tenant_id == ctx.tenant_id,
                PayrollYtdImport.employee_id == payload.employee_id,
                PayrollYtdImport.financial_year == payload.financial_year.strip(),
                PayrollYtdImport.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        rec = PayrollYtdImport(
            tenant_id=ctx.tenant_id,
            employee_id=payload.employee_id,
            financial_year=payload.financial_year.strip(),
            months_elapsed=payload.months_elapsed,
            ytd_gross=payload.ytd_gross,
            ytd_tds=payload.ytd_tds,
            ytd_epf=payload.ytd_epf,
            ytd_esi=payload.ytd_esi,
            ytd_pt=payload.ytd_pt,
            prev_emp_income=payload.prev_emp_income,
            prev_emp_tds=payload.prev_emp_tds,
            validation_status="pending_signoff",
            validation_warnings_jsonb=warnings,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(rec)
    else:
        rec = existing
        rec.months_elapsed = payload.months_elapsed
        rec.ytd_gross = payload.ytd_gross
        rec.ytd_tds = payload.ytd_tds
        rec.ytd_epf = payload.ytd_epf
        rec.ytd_esi = payload.ytd_esi
        rec.ytd_pt = payload.ytd_pt
        rec.prev_emp_income = payload.prev_emp_income
        rec.prev_emp_tds = payload.prev_emp_tds
        rec.validation_status = "pending_signoff"
        rec.validation_warnings_jsonb = warnings
        rec.signed_by_membership_id = None
        rec.signed_at = None
        rec.updated_by = ctx.identity_id

    await session.flush()
    return _to_ytd_response(rec)


async def list_ytd_imports(
    session: AsyncSession, ctx: TenantContext, financial_year: str | None = None
) -> list[YtdImportResponse]:
    stmt = select(PayrollYtdImport).where(
        PayrollYtdImport.tenant_id == ctx.tenant_id,
        PayrollYtdImport.deleted_at.is_(None),
    )
    if financial_year:
        stmt = stmt.where(PayrollYtdImport.financial_year == financial_year)
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_ytd_response(r) for r in rows]


async def sign_off_ytd_import(
    session: AsyncSession, ctx: TenantContext, ytd_id: uuid.UUID
) -> YtdImportResponse:
    rec = (
        await session.execute(
            select(PayrollYtdImport).where(
                PayrollYtdImport.tenant_id == ctx.tenant_id,
                PayrollYtdImport.id == ytd_id,
                PayrollYtdImport.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise NotFoundError("YTD import record not found.")

    rec.validation_status = "signed_off"
    rec.signed_by_membership_id = ctx.membership_id
    rec.signed_at = datetime.now(UTC)
    rec.updated_by = ctx.identity_id
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.ytd.signed_off",
        entity_type="payroll_ytd_import",
        entity_id=rec.id,
    )
    await session.flush()
    return _to_ytd_response(rec)


def _to_ytd_response(r: PayrollYtdImport) -> YtdImportResponse:
    return YtdImportResponse(
        id=r.id,
        employee_id=r.employee_id,
        financial_year=r.financial_year,
        months_elapsed=r.months_elapsed,
        ytd_gross=r.ytd_gross,
        ytd_tds=r.ytd_tds,
        ytd_epf=r.ytd_epf,
        ytd_esi=r.ytd_esi,
        ytd_pt=r.ytd_pt,
        prev_emp_income=r.prev_emp_income,
        prev_emp_tds=r.prev_emp_tds,
        validation_status=r.validation_status,
        validation_warnings=list(r.validation_warnings_jsonb or []),
        signed_by_membership_id=r.signed_by_membership_id,
        signed_at=r.signed_at,
    )


async def create_adhoc_input(
    session: AsyncSession, ctx: TenantContext, payload: AdhocInputCreateRequest
) -> AdhocInputResponse:
    rec = PayrollAdhocInput(
        tenant_id=ctx.tenant_id,
        employee_id=payload.employee_id,
        pay_year=payload.pay_year,
        pay_month=payload.pay_month,
        component_code=payload.component_code.strip().upper(),
        component_name=payload.component_name.strip(),
        category=payload.category,
        amount=payload.amount,
        is_taxable=payload.is_taxable,
        lop_reversal_days=payload.lop_reversal_days,
        remarks=payload.remarks,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(rec)
    await session.flush()
    return AdhocInputResponse(
        id=rec.id,
        employee_id=rec.employee_id,
        pay_year=rec.pay_year,
        pay_month=rec.pay_month,
        component_code=rec.component_code,
        component_name=rec.component_name,
        category=rec.category,
        amount=rec.amount,
        is_taxable=rec.is_taxable,
        lop_reversal_days=rec.lop_reversal_days,
        remarks=rec.remarks,
    )


async def list_adhoc_inputs(
    session: AsyncSession, ctx: TenantContext, pay_year: int, pay_month: int
) -> list[AdhocInputResponse]:
    rows = (
        await session.execute(
            select(PayrollAdhocInput).where(
                PayrollAdhocInput.tenant_id == ctx.tenant_id,
                PayrollAdhocInput.pay_year == pay_year,
                PayrollAdhocInput.pay_month == pay_month,
                PayrollAdhocInput.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    return [
        AdhocInputResponse(
            id=r.id,
            employee_id=r.employee_id,
            pay_year=r.pay_year,
            pay_month=r.pay_month,
            component_code=r.component_code,
            component_name=r.component_name,
            category=r.category,
            amount=r.amount,
            is_taxable=r.is_taxable,
            lop_reversal_days=r.lop_reversal_days,
            remarks=r.remarks,
        )
        for r in rows
    ]


async def create_employee_loan(
    session: AsyncSession, ctx: TenantContext, payload: LoanCreateRequest
) -> LoanResponse:
    loan = EmployeeLoan(
        tenant_id=ctx.tenant_id,
        employee_id=payload.employee_id,
        loan_type=payload.loan_type.strip(),
        principal_amt=payload.principal_amt,
        emi_amt=payload.emi_amt,
        balance_amt=payload.principal_amt,
        start_year=payload.start_year,
        start_month=payload.start_month,
        status="active",
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(loan)
    await session.flush()
    return LoanResponse(
        id=loan.id,
        employee_id=loan.employee_id,
        loan_type=loan.loan_type,
        principal_amt=loan.principal_amt,
        emi_amt=loan.emi_amt,
        balance_amt=loan.balance_amt,
        start_year=loan.start_year,
        start_month=loan.start_month,
        status=loan.status,
    )


async def list_employee_loans(session: AsyncSession, ctx: TenantContext) -> list[LoanResponse]:
    rows = (
        await session.execute(
            select(EmployeeLoan).where(
                EmployeeLoan.tenant_id == ctx.tenant_id,
                EmployeeLoan.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    return [
        LoanResponse(
            id=ln_row.id,
            employee_id=ln_row.employee_id,
            loan_type=ln_row.loan_type,
            principal_amt=ln_row.principal_amt,
            emi_amt=ln_row.emi_amt,
            balance_amt=ln_row.balance_amt,
            start_year=ln_row.start_year,
            start_month=ln_row.start_month,
            status=ln_row.status,
        )
        for ln_row in rows
    ]


# ---------------------------------------------------------------------------
# 4. Monthly Payroll Run Computation, Dry-Run, Holds & 2-Stage Lock
# ---------------------------------------------------------------------------
def _to_run_response(run: PayrollRun) -> PayrollRunResponse:
    return PayrollRunResponse(
        id=run.id,
        legal_entity_id=run.legal_entity_id,
        pay_group_id=run.pay_group_id,
        pay_year=run.pay_year,
        pay_month=run.pay_month,
        is_dry_run=run.is_dry_run,
        status=run.status,
        total_employees=run.total_employees,
        held_employees=run.held_employees,
        total_gross=run.total_gross,
        total_deductions=run.total_deductions,
        total_employer_statutory=run.total_employer_statutory,
        total_net=run.total_net,
        validation_summary=dict(run.validation_summary_jsonb or {}),
        computed_by_membership_id=run.computed_by_membership_id,
        approved_by_membership_id=run.approved_by_membership_id,
        approved_at=run.approved_at,
        unlock_reason=run.unlock_reason,
        finalized_at=run.finalized_at,
    )


async def _get_run_or_404(
    session: AsyncSession, tenant_id: uuid.UUID, run_id: uuid.UUID, *, for_update: bool = False
) -> PayrollRun:
    stmt = select(PayrollRun).where(
        PayrollRun.tenant_id == tenant_id,
        PayrollRun.id == run_id,
        PayrollRun.deleted_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Payroll run not found.")
    return run


async def list_payroll_runs(
    session: AsyncSession, ctx: TenantContext
) -> list[PayrollRunResponse]:
    rows = (
        await session.execute(
            select(PayrollRun)
            .where(PayrollRun.tenant_id == ctx.tenant_id, PayrollRun.deleted_at.is_(None))
            .order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc(), PayrollRun.created_at.desc())
        )
    ).scalars().all()
    return [_to_run_response(r) for r in rows]


async def create_or_recompute_payroll_run(
    session: AsyncSession, ctx: TenantContext, payload: PayrollRunCreateRequest
) -> PayrollRunResponse:
    pay_group = (
        await session.execute(
            select(PayGroup).where(
                PayGroup.tenant_id == ctx.tenant_id,
                PayGroup.id == payload.pay_group_id,
                PayGroup.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if pay_group is None:
        raise NotFoundError("Pay group not found.")

    existing = None
    if not payload.is_dry_run:
        existing = (
            await session.execute(
                select(PayrollRun).where(
                    PayrollRun.tenant_id == ctx.tenant_id,
                    PayrollRun.legal_entity_id == payload.legal_entity_id,
                    PayrollRun.pay_group_id == payload.pay_group_id,
                    PayrollRun.pay_year == payload.pay_year,
                    PayrollRun.pay_month == payload.pay_month,
                    PayrollRun.is_dry_run.is_(False),
                    PayrollRun.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()

    if existing is not None:
        validate_payroll_transition(
            current_status=existing.status,
            target_action="recompute",
            is_dry_run=existing.is_dry_run,
            blockers=[],
            maker_membership_id=existing.computed_by_membership_id,
            actor_membership_id=ctx.membership_id,
            is_company_owner=False,
        )
        run = existing
        old_item_ids = list(
            (
                await session.execute(
                    select(PayrollItem.id).where(
                        PayrollItem.tenant_id == ctx.tenant_id,
                        PayrollItem.payroll_run_id == run.id,
                    )
                )
            ).scalars().all()
        )
        if old_item_ids:
            await session.execute(
                delete(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id.in_(old_item_ids),
                )
            )
            await session.execute(
                delete(PayrollHold).where(
                    PayrollHold.tenant_id == ctx.tenant_id,
                    PayrollHold.payroll_item_id.in_(old_item_ids),
                )
            )
            await session.execute(
                delete(PayrollItem).where(
                    PayrollItem.tenant_id == ctx.tenant_id,
                    PayrollItem.payroll_run_id == run.id,
                )
            )
        await session.execute(
            delete(PayrollReconciliationSnapshot).where(
                PayrollReconciliationSnapshot.tenant_id == ctx.tenant_id,
                PayrollReconciliationSnapshot.payroll_run_id == run.id,
            )
        )
    else:
        run = PayrollRun(
            tenant_id=ctx.tenant_id,
            legal_entity_id=payload.legal_entity_id,
            pay_group_id=payload.pay_group_id,
            pay_year=payload.pay_year,
            pay_month=payload.pay_month,
            is_dry_run=payload.is_dry_run,
            status="draft",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(run)
        await session.flush()

    cal_days = calendar.monthrange(payload.pay_year, payload.pay_month)[1]
    period_start = date(payload.pay_year, payload.pay_month, 1)
    period_end = date(payload.pay_year, payload.pay_month, cal_days)
    fy_label, _ = indian_financial_year_info(payload.pay_year, payload.pay_month)

    rules = await _load_published_rule_records(session, "IN")
    branches = {
        b.id: b
        for b in (
            await session.execute(
                select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None))
            )
        ).scalars().all()
    }
    structures = {
        s.id: s
        for s in (
            await session.execute(
                select(SalaryStructure).where(
                    SalaryStructure.tenant_id == ctx.tenant_id,
                    SalaryStructure.deleted_at.is_(None),
                )
            )
        ).scalars().all()
    }
    default_specs = parse_component_specs(list(DEFAULT_INDIA_SALARY_COMPONENTS))

    company_pol = (
        await session.execute(
            select(AttendancePolicy).where(
                AttendancePolicy.tenant_id == ctx.tenant_id,
                AttendancePolicy.scope_level == "company",
                AttendancePolicy.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    wo_cfg = dict(company_pol.weekly_off_jsonb) if company_pol else {"days": ["SUN"]}

    employees = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.legal_entity_id == payload.legal_entity_id,
                (Employee.pay_group_id == payload.pay_group_id) | (Employee.pay_group_id.is_(None)),
                Employee.status.in_(["probation", "active", "notice"]),
                Employee.doj <= period_end,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()

    all_blockers: list[str] = []
    all_warnings: list[str] = []
    total_gross = ZERO
    total_ded = ZERO
    total_er_stat = ZERO
    total_net = ZERO
    curr_emp_map: dict[str, tuple[str, Decimal, Decimal, Decimal]] = {}

    for emp in employees:
        branch = branches.get(emp.branch_id)
        state_code = branch.state_code if branch else "MH"

        holidays = set(
            (
                await session.execute(
                    select(HolidayCalendar.holiday_date).where(
                        HolidayCalendar.tenant_id == ctx.tenant_id,
                        HolidayCalendar.branch_id == emp.branch_id,
                        HolidayCalendar.holiday_date >= period_start,
                        HolidayCalendar.holiday_date <= period_end,
                        HolidayCalendar.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
        )
        denom = compute_denominator_days(
            pay_year=payload.pay_year,
            pay_month=payload.pay_month,
            day_calc_basis=pay_group.day_calc_basis,
            holidays=holidays,
            weekly_off_config=wo_cfg,
        )

        comp_rows = list(
            (
                await session.execute(
                    select(EmployeeCompHistory)
                    .where(
                        EmployeeCompHistory.tenant_id == ctx.tenant_id,
                        EmployeeCompHistory.employee_id == emp.id,
                        EmployeeCompHistory.deleted_at.is_(None),
                    )
                    .order_by(EmployeeCompHistory.effective_from.asc())
                )
            ).scalars().all()
        )
        active_comp = next(
            (
                c
                for c in reversed(comp_rows)
                if c.effective_from <= period_end
                and (c.effective_to is None or c.effective_to >= period_start)
            ),
            None,
        )
        if active_comp is None:
            all_warnings.append(f"SKIPPED_NO_COMPENSATION:{emp.emp_code}")
            continue

        arrear_amt = ZERO
        if not active_comp.arrears_processed and active_comp.effective_from < period_start and len(comp_rows) >= 2:
            prev_comp = comp_rows[-2]
            arrear_amt = compute_backdated_arrears(
                old_monthly_gross=prev_comp.monthly_gross,
                new_monthly_gross=active_comp.monthly_gross,
                revision_effective_from=active_comp.effective_from,
                current_period_start=period_start,
            )

        specs = (
            parse_component_specs(list(structures[active_comp.salary_structure_id].components_formula_jsonb))
            if (active_comp.salary_structure_id and active_comp.salary_structure_id in structures)
            else default_specs
        )
        comp_overrides = {
            str(k).upper(): Decimal(str(v)) for k, v in (active_comp.components_jsonb or {}).items()
        }

        # Attendance LOP (absent + 0.5 half_day + unpaid approved leave)
        att_rows = (
            await session.execute(
                select(AttendanceDaily).where(
                    AttendanceDaily.tenant_id == ctx.tenant_id,
                    AttendanceDaily.employee_id == emp.id,
                    AttendanceDaily.work_date >= period_start,
                    AttendanceDaily.work_date <= period_end,
                )
            )
        ).scalars().all()
        att_lop = ZERO
        for ar in att_rows:
            if ar.status == "absent":
                att_lop += Decimal("1.00")
            elif ar.status == "half_day":
                att_lop += Decimal("0.50")

        lwp_rows = (
            await session.execute(
                select(LeaveRequest, LeaveType)
                .join(
                    LeaveType,
                    (LeaveType.id == LeaveRequest.leave_type_id)
                    & (LeaveType.tenant_id == LeaveRequest.tenant_id),
                )
                .where(
                    LeaveRequest.tenant_id == ctx.tenant_id,
                    LeaveRequest.employee_id == emp.id,
                    LeaveRequest.status == "approved",
                    LeaveType.is_paid.is_(False),
                    LeaveRequest.start_date <= period_end,
                    LeaveRequest.end_date >= period_start,
                )
            )
        ).all()
        from datetime import timedelta

        from src.leave.engine import leave_fraction_on_date

        for lr, _lt in lwp_rows:
            cursor = max(period_start, lr.start_date)
            ov_end = min(period_end, lr.end_date)
            while cursor <= ov_end:
                att_lop += leave_fraction_on_date(
                    work_date=cursor,
                    start_date=lr.start_date,
                    end_date=lr.end_date,
                    start_session=lr.start_session,
                    end_session=lr.end_session,
                    is_half_day=lr.is_half_day,
                )
                cursor += timedelta(days=1)

        adhoc_rows = (
            await session.execute(
                select(PayrollAdhocInput).where(
                    PayrollAdhocInput.tenant_id == ctx.tenant_id,
                    PayrollAdhocInput.employee_id == emp.id,
                    PayrollAdhocInput.pay_year == payload.pay_year,
                    PayrollAdhocInput.pay_month == payload.pay_month,
                    PayrollAdhocInput.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        lop_rev = sum((a.lop_reversal_days for a in adhoc_rows), ZERO)
        adhoc_inputs = [
            AdhocLineInput(
                component_code=a.component_code,
                component_name=a.component_name,
                category=a.category,
                amount=a.amount,
                is_taxable=a.is_taxable,
                lop_reversal_days=a.lop_reversal_days,
            )
            for a in adhoc_rows
        ]

        # Mid-month job history segmentation
        job_segs = list(
            (
                await session.execute(
                    select(EmployeeJobHistory)
                    .where(
                        EmployeeJobHistory.tenant_id == ctx.tenant_id,
                        EmployeeJobHistory.employee_id == emp.id,
                        EmployeeJobHistory.effective_from <= period_end,
                        (EmployeeJobHistory.effective_to.is_(None))
                        | (EmployeeJobHistory.effective_to >= period_start),
                        EmployeeJobHistory.deleted_at.is_(None),
                    )
                    .order_by(EmployeeJobHistory.effective_from.asc())
                )
            ).scalars().all()
        )

        seg_inputs: list[SegmentPayrollInput] = []
        if len(job_segs) <= 1:
            paid_d, lop_d = compute_payable_and_lop_days(
                period_start=period_start,
                period_end=period_end,
                segment_start=period_start,
                segment_end=period_end,
                doj=emp.doj,
                lwd=None,
                day_calc_basis=pay_group.day_calc_basis,
                denominator_days=denom,
                attendance_lop_days=att_lop,
                lop_reversal_days=lop_rev,
                holidays=holidays,
                weekly_off_config=wo_cfg,
            )
            seg_inputs.append(
                SegmentPayrollInput(
                    segment_start=period_start,
                    segment_end=period_end,
                    state_code=state_code,
                    specs=specs,
                    annual_ctc=active_comp.annual_ctc,
                    monthly_gross=active_comp.monthly_gross,
                    paid_days=paid_d,
                    lop_days=lop_d,
                    denominator_days=denom,
                    day_calc_basis=pay_group.day_calc_basis,
                    component_overrides=comp_overrides,
                )
            )
        else:
            rem_lop = max(ZERO, att_lop - lop_rev)
            for js in job_segs:
                s_start = max(period_start, js.effective_from)
                s_end = min(period_end, js.effective_to) if js.effective_to else period_end
                s_branch = branches.get(js.branch_id)
                s_state = s_branch.state_code if s_branch else state_code
                paid_d, lop_d = compute_payable_and_lop_days(
                    period_start=period_start,
                    period_end=period_end,
                    segment_start=s_start,
                    segment_end=s_end,
                    doj=emp.doj,
                    lwd=None,
                    day_calc_basis=pay_group.day_calc_basis,
                    denominator_days=denom,
                    attendance_lop_days=rem_lop,
                    lop_reversal_days=ZERO,
                    holidays=holidays,
                    weekly_off_config=wo_cfg,
                )
                rem_lop = max(ZERO, rem_lop - lop_d)
                seg_inputs.append(
                    SegmentPayrollInput(
                        segment_start=s_start,
                        segment_end=s_end,
                        state_code=s_state,
                        specs=specs,
                        annual_ctc=active_comp.annual_ctc,
                        monthly_gross=active_comp.monthly_gross,
                        paid_days=paid_d,
                        lop_days=lop_d,
                        denominator_days=denom,
                        day_calc_basis=pay_group.day_calc_basis,
                        component_overrides=comp_overrides,
                    )
                )

        sens = (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                    EmployeeSensitiveData.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()

        ytd_rec = (
            await session.execute(
                select(PayrollYtdImport).where(
                    PayrollYtdImport.tenant_id == ctx.tenant_id,
                    PayrollYtdImport.employee_id == emp.id,
                    PayrollYtdImport.financial_year == fy_label,
                    PayrollYtdImport.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()

        tax_decl = (
            await session.execute(
                select(TaxDeclaration).where(
                    TaxDeclaration.tenant_id == ctx.tenant_id,
                    TaxDeclaration.employee_id == emp.id,
                    TaxDeclaration.financial_year == fy_label,
                    TaxDeclaration.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()

        loans = (
            await session.execute(
                select(EmployeeLoan).where(
                    EmployeeLoan.tenant_id == ctx.tenant_id,
                    EmployeeLoan.employee_id == emp.id,
                    EmployeeLoan.status == "active",
                    EmployeeLoan.balance_amt > ZERO,
                    EmployeeLoan.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        loan_emi = sum(
            (
                min(ln.emi_amt, ln.balance_amt)
                for ln in loans
                if (ln.start_year, ln.start_month) <= (payload.pay_year, payload.pay_month)
            ),
            ZERO,
        )

        # Include prior finalized runs in same FY
        prior_fy_items = (
            await session.execute(
                select(PayrollItem, PayrollRun)
                .join(
                    PayrollRun,
                    (PayrollRun.id == PayrollItem.payroll_run_id)
                    & (PayrollRun.tenant_id == PayrollItem.tenant_id),
                )
                .where(
                    PayrollItem.tenant_id == ctx.tenant_id,
                    PayrollItem.employee_id == emp.id,
                    PayrollRun.status == "disbursed_finalized",
                    PayrollRun.is_dry_run.is_(False),
                )
            )
        ).all()
        in_app_ytd_gross = ZERO
        in_app_ytd_tds = ZERO
        for p_item, p_run in prior_fy_items:
            p_fy, _ = indian_financial_year_info(p_run.pay_year, p_run.pay_month)
            if p_fy == fy_label and (p_run.pay_year, p_run.pay_month) < (payload.pay_year, payload.pay_month):
                in_app_ytd_gross += p_item.gross_pay
                snap_lines = p_item.payslip_snapshot_jsonb.get("lines", [])
                for sl in snap_lines:
                    if sl.get("code") == "TDS":
                        in_app_ytd_tds += Decimal(str(sl.get("amount", "0")))

        deductions_for_tds = (
            dict(tax_decl.verified_jsonb)
            if (tax_decl and tax_decl.verification_status == "verified")
            else (dict(tax_decl.declared_jsonb) if tax_decl else {})
        )

        emp_full_name = f"{emp.first_name} {emp.last_name}".strip()
        seg_outputs = compute_segmented_employee_payroll(
            emp_code=emp.emp_code,
            emp_name=emp_full_name,
            gender=emp.gender,
            has_valid_pan=bool(sens and sens.pan_enc),
            has_uan=bool(sens and sens.uan),
            has_esic=bool(sens and sens.esic_no),
            has_bank_account=bool(sens and sens.bank_account_enc and sens.bank_ifsc),
            payout_status="ready",
            is_dry_run=payload.is_dry_run,
            country_code="IN",
            pay_year=payload.pay_year,
            pay_month=payload.pay_month,
            period_start=period_start,
            period_end=period_end,
            segments=seg_inputs,
            rules=rules,
            adhoc_inputs=adhoc_inputs,
            arrear_amount=arrear_amt,
            loan_emi_amount=loan_emi,
            tax_regime=tax_decl.regime if tax_decl else "new",
            tax_deductions_jsonb=deductions_for_tds,
            ytd_gross=(ytd_rec.ytd_gross if ytd_rec else ZERO) + in_app_ytd_gross,
            ytd_tds=(ytd_rec.ytd_tds if ytd_rec else ZERO) + in_app_ytd_tds,
            prev_emp_income=ytd_rec.prev_emp_income if ytd_rec else ZERO,
            prev_emp_tds=ytd_rec.prev_emp_tds if ytd_rec else ZERO,
            ytd_signed_off=(ytd_rec is None or ytd_rec.validation_status == "signed_off"),
        )

        emp_gross = ZERO
        emp_net = ZERO
        emp_stat = ZERO
        for out in seg_outputs:
            all_blockers.extend(out.blockers)
            all_warnings.extend(out.warnings)
            item = PayrollItem(
                tenant_id=ctx.tenant_id,
                payroll_run_id=run.id,
                employee_id=emp.id,
                segment_start_date=out.segment_start,
                segment_end_date=out.segment_end,
                day_calc_basis=out.day_calc_basis,
                denominator_days=out.denominator_days,
                paid_days=out.paid_days,
                lop_days=out.lop_days,
                gross_pay=out.gross_pay,
                total_deductions=out.total_deductions,
                employer_statutory=out.employer_statutory,
                net_pay=out.net_pay,
                payout_status="ready",
                is_fnf=False,
                payslip_snapshot_jsonb=out.snapshot,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
            session.add(item)
            await session.flush()

            for ln in out.lines:
                session.add(
                    PayrollItemLine(
                        tenant_id=ctx.tenant_id,
                        payroll_item_id=item.id,
                        pay_year=payload.pay_year,
                        pay_month=payload.pay_month,
                        component_code=ln.component_code,
                        component_name=ln.component_name,
                        category=ln.category,
                        amount=ln.amount,
                        taxable_amount=ln.taxable_amount,
                        is_arrear=ln.is_arrear,
                    )
                )

            total_gross += out.gross_pay
            total_ded += out.total_deductions
            total_er_stat += out.employer_statutory
            total_net += out.net_pay
            emp_gross += out.gross_pay
            emp_net += out.net_pay
            emp_stat += out.ee_pf + out.ee_esi + out.ee_pt + out.ee_lwf + out.monthly_tds + out.employer_statutory

        curr_emp_map[emp.emp_code] = (emp_full_name, emp_gross, emp_net, emp_stat)

    # Compute MoM Reconciliation against latest finalized run for same Pay Group
    prev_run = (
        await session.execute(
            select(PayrollRun)
            .where(
                PayrollRun.tenant_id == ctx.tenant_id,
                PayrollRun.pay_group_id == payload.pay_group_id,
                PayrollRun.status == "disbursed_finalized",
                PayrollRun.is_dry_run.is_(False),
                PayrollRun.id != run.id,
            )
            .order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    prev_emp_map: dict[str, tuple[str, Decimal, Decimal, Decimal]] = {}
    if prev_run is not None:
        prev_items = (
            await session.execute(
                select(PayrollItem, Employee)
                .join(
                    Employee,
                    (Employee.id == PayrollItem.employee_id)
                    & (Employee.tenant_id == PayrollItem.tenant_id),
                )
                .where(
                    PayrollItem.tenant_id == ctx.tenant_id,
                    PayrollItem.payroll_run_id == prev_run.id,
                )
            )
        ).all()
        for pi, pe in prev_items:
            p_name = f"{pe.first_name} {pe.last_name}".strip()
            old = prev_emp_map.get(pe.emp_code, (p_name, ZERO, ZERO, ZERO))
            prev_emp_map[pe.emp_code] = (
                p_name,
                old[1] + pi.gross_pay,
                old[2] + pi.net_pay,
                old[3] + pi.employer_statutory,
            )

    recon = compute_mom_reconciliation(
        current_by_emp=curr_emp_map,
        previous_by_emp=prev_emp_map,
    )
    for var in recon.employee_variances:
        if var.get("tag") == "HIGH_VARIANCE":
            all_warnings.append(f"HIGH_MOM_VARIANCE:{var['emp_code']}:{var['delta_pct']}%")

    session.add(
        PayrollReconciliationSnapshot(
            tenant_id=ctx.tenant_id,
            payroll_run_id=run.id,
            prev_run_id=prev_run.id if prev_run else None,
            headcount_delta=recon.headcount_delta,
            gross_delta=recon.gross_delta,
            net_delta=recon.net_delta,
            statutory_delta=recon.statutory_delta,
            employee_variances_jsonb=recon.employee_variances,
        )
    )

    run.total_employees = len(curr_emp_map)
    run.held_employees = 0
    run.total_gross = total_gross
    run.total_deductions = total_ded
    run.total_employer_statutory = total_er_stat
    run.total_net = total_net
    run.computed_by_membership_id = ctx.membership_id
    run.validation_summary_jsonb = {
        "blockers": sorted(set(all_blockers)),
        "warnings": sorted(set(all_warnings)),
        "blocker_count": len(set(all_blockers)),
        "warning_count": len(set(all_warnings)),
    }
    run.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.run.computed",
        entity_type="payroll_run",
        entity_id=run.id,
        after_jsonb={
            "pay_year": run.pay_year,
            "pay_month": run.pay_month,
            "is_dry_run": run.is_dry_run,
            "total_gross": str(run.total_gross),
            "total_net": str(run.total_net),
        },
    )
    await session.flush()
    return _to_run_response(run)


async def get_payroll_run(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID
) -> PayrollRunResponse:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    return _to_run_response(run)


async def list_payroll_run_items(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID
) -> list[PayrollItemResponse]:
    await _get_run_or_404(session, ctx.tenant_id, run_id)
    rows = (
        await session.execute(
            select(PayrollItem, Employee)
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.payroll_run_id == run_id,
                PayrollItem.deleted_at.is_(None),
            )
            .order_by(Employee.emp_code.asc(), PayrollItem.segment_start_date.asc())
        )
    ).all()

    item_ids = [item.id for item, _ in rows]
    lines_by_item: dict[uuid.UUID, list[PayrollItemLineResponse]] = {iid: [] for iid in item_ids}
    if item_ids:
        line_rows = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id.in_(item_ids),
                )
            )
        ).scalars().all()
        for lr in line_rows:
            lines_by_item[lr.payroll_item_id].append(
                PayrollItemLineResponse(
                    component_code=lr.component_code,
                    component_name=lr.component_name,
                    category=lr.category,
                    amount=lr.amount,
                    taxable_amount=lr.taxable_amount,
                    is_arrear=lr.is_arrear,
                )
            )

    return [
        PayrollItemResponse(
            id=item.id,
            payroll_run_id=item.payroll_run_id,
            employee_id=item.employee_id,
            emp_code=emp.emp_code,
            emp_name=f"{emp.first_name} {emp.last_name}".strip(),
            segment_start_date=item.segment_start_date,
            segment_end_date=item.segment_end_date,
            day_calc_basis=item.day_calc_basis,
            denominator_days=item.denominator_days,
            paid_days=item.paid_days,
            lop_days=item.lop_days,
            gross_pay=item.gross_pay,
            total_deductions=item.total_deductions,
            employer_statutory=item.employer_statutory,
            net_pay=item.net_pay,
            payout_status=item.payout_status,
            hold_reason=item.hold_reason,
            is_fnf=item.is_fnf,
            payslip_password_hint=item.payslip_password_hint,
            snapshot=dict(item.payslip_snapshot_jsonb or {}),
            lines=lines_by_item.get(item.id, []),
        )
        for item, emp in rows
    ]


async def get_payroll_reconciliation(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID
) -> ReconciliationResponse:
    await _get_run_or_404(session, ctx.tenant_id, run_id)
    snap = (
        await session.execute(
            select(PayrollReconciliationSnapshot).where(
                PayrollReconciliationSnapshot.tenant_id == ctx.tenant_id,
                PayrollReconciliationSnapshot.payroll_run_id == run_id,
            )
        )
    ).scalar_one_or_none()
    if snap is None:
        raise NotFoundError("Reconciliation snapshot not found.")
    return ReconciliationResponse(
        payroll_run_id=snap.payroll_run_id,
        prev_run_id=snap.prev_run_id,
        headcount_delta=snap.headcount_delta,
        gross_delta=snap.gross_delta,
        net_delta=snap.net_delta,
        statutory_delta=snap.statutory_delta,
        employee_variances=list(snap.employee_variances_jsonb or []),
    )


async def toggle_payroll_item_hold(
    session: AsyncSession,
    ctx: TenantContext,
    item_id: uuid.UUID,
    payload: PayrollHoldToggleRequest,
) -> PayrollItemResponse:
    row = (
        await session.execute(
            select(PayrollItem, PayrollRun, Employee)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(PayrollItem.tenant_id == ctx.tenant_id, PayrollItem.id == item_id)
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Payroll item not found.")
    item, run, _emp = row
    if run.status == "disbursed_finalized":
        raise ConflictError(
            "Cannot toggle salary hold on a finalized payroll run; use Hold Release Batch.",
            code="PAYROLL_FINALIZED_IMMUTABLE",
        )

    existing_hold = (
        await session.execute(
            select(PayrollHold).where(
                PayrollHold.tenant_id == ctx.tenant_id,
                PayrollHold.payroll_item_id == item.id,
            )
        )
    ).scalar_one_or_none()

    if payload.on_hold:
        reason = (payload.reason or "Salary held pending HR/Finance clearance").strip()
        item.payout_status = "on_hold"
        item.hold_reason = reason
        if existing_hold is None:
            session.add(
                PayrollHold(
                    tenant_id=ctx.tenant_id,
                    payroll_item_id=item.id,
                    held_amount=max(ZERO, item.net_pay),
                    reason=reason,
                    status="held",
                    created_by=ctx.identity_id,
                    updated_by=ctx.identity_id,
                )
            )
        else:
            existing_hold.held_amount = max(ZERO, item.net_pay)
            existing_hold.reason = reason
            existing_hold.status = "held"
    else:
        item.payout_status = "ready"
        item.hold_reason = None
        if existing_hold is not None:
            await session.delete(existing_hold)

    await session.flush()
    held_cnt = len(
        (
            await session.execute(
                select(PayrollItem.id).where(
                    PayrollItem.tenant_id == ctx.tenant_id,
                    PayrollItem.payroll_run_id == run.id,
                    PayrollItem.payout_status == "on_hold",
                )
            )
        ).scalars().all()
    )
    run.held_employees = held_cnt
    await session.flush()

    items = await list_payroll_run_items(session, ctx, run.id)
    return next(i for i in items if i.id == item.id)


async def submit_payroll_run_for_approval(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID
) -> PayrollRunResponse:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    blockers = list(run.validation_summary_jsonb.get("blockers", []))
    run.status = validate_payroll_transition(
        current_status=run.status,
        target_action="submit_for_approval",
        is_dry_run=run.is_dry_run,
        blockers=blockers,
        maker_membership_id=run.computed_by_membership_id,
        actor_membership_id=ctx.membership_id,
        is_company_owner=False,
    )
    run.updated_by = ctx.identity_id
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.run.submitted",
        entity_type="payroll_run",
        entity_id=run.id,
    )
    await session.flush()
    return _to_run_response(run)


async def approve_payroll_stage1(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID
) -> PayrollRunResponse:
    if ctx.support_grant_id is not None:
        raise ForbiddenError("Support sessions cannot approve payroll.", code="SUPPORT_PAYROLL_DENIED")
    run = await _get_run_or_404(session, ctx.tenant_id, run_id, for_update=True)
    grants = await load_actor_grants(session, ctx)
    is_owner = any(g.role_code == "company_owner" for g in grants)
    blockers = list(run.validation_summary_jsonb.get("blockers", []))

    run.status = validate_payroll_transition(
        current_status=run.status,
        target_action="approve_stage1",
        is_dry_run=run.is_dry_run,
        blockers=blockers,
        maker_membership_id=run.computed_by_membership_id,
        actor_membership_id=ctx.membership_id,
        is_company_owner=is_owner,
    )
    run.approved_by_membership_id = ctx.membership_id
    run.approved_at = datetime.now(UTC)
    run.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.run.approved_stage1",
        entity_type="payroll_run",
        entity_id=run.id,
    )
    await session.flush()
    return _to_run_response(run)


async def unlock_payroll_stage1(
    session: AsyncSession,
    ctx: TenantContext,
    run_id: uuid.UUID,
    payload: Stage1UnlockRequest,
) -> PayrollRunResponse:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    grants = await load_actor_grants(session, ctx)
    is_owner = any(g.role_code == "company_owner" for g in grants)

    identity = (
        await session.execute(select(Identity).where(Identity.id == ctx.identity_id))
    ).scalar_one_or_none()
    mfa_ok = False
    if identity is not None and identity.mfa_enabled and identity.mfa_secret_enc:
        secret = decrypt_secret(identity.mfa_secret_enc)
        mfa_ok = verify_totp(secret, payload.mfa_code)

    run.status = validate_payroll_transition(
        current_status=run.status,
        target_action="unlock_stage1",
        is_dry_run=run.is_dry_run,
        blockers=[],
        maker_membership_id=run.computed_by_membership_id,
        actor_membership_id=ctx.membership_id,
        is_company_owner=is_owner,
        mfa_verified=mfa_ok,
        unlock_reason=payload.unlock_reason,
    )
    run.unlock_reason = payload.unlock_reason.strip()
    run.approved_by_membership_id = None
    run.approved_at = None
    run.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.run.unlocked_stage1",
        entity_type="payroll_run",
        entity_id=run.id,
        after_jsonb={"unlock_reason": run.unlock_reason},
    )
    await session.flush()
    return _to_run_response(run)


async def finalize_payroll_stage2(
    session: AsyncSession,
    ctx: TenantContext,
    run_id: uuid.UUID,
    payload: FinalizeStage2Request,
) -> PayrollRunResponse:
    if ctx.support_grant_id is not None:
        raise ForbiddenError("Support sessions cannot finalize payroll.", code="SUPPORT_PAYROLL_DENIED")
    run = await _get_run_or_404(session, ctx.tenant_id, run_id, for_update=True)
    grants = await load_actor_grants(session, ctx)
    is_owner = any(g.role_code == "company_owner" for g in grants)

    run.status = validate_payroll_transition(
        current_status=run.status,
        target_action="finalize_stage2",
        is_dry_run=run.is_dry_run,
        blockers=[],
        maker_membership_id=run.computed_by_membership_id,
        actor_membership_id=ctx.membership_id,
        is_company_owner=is_owner,
    )
    now = datetime.now(UTC)
    run.finalized_by_membership_id = ctx.membership_id
    run.finalized_at = now
    run.updated_by = ctx.identity_id

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == run.legal_entity_id,
            )
        )
    ).scalar_one_or_none()
    company_name = entity.name if entity else "Organization"

    item_rows = list(
        (
            await session.execute(
                select(PayrollItem, Employee)
                .join(
                    Employee,
                    (Employee.id == PayrollItem.employee_id)
                    & (Employee.tenant_id == PayrollItem.tenant_id),
                )
                .where(
                    PayrollItem.tenant_id == ctx.tenant_id,
                    PayrollItem.payroll_run_id == run.id,
                )
            )
        ).all()
    )

    # BUG-105: Batch preload sensitive data, loans, and comp history (0 N+1 queries)
    period_start = date(run.pay_year, run.pay_month, 1)
    unique_emp_ids = deduplicate_employee_ids_preserving_order([emp.id for _it, emp in item_rows])

    sens_by_emp: dict[uuid.UUID, EmployeeSensitiveData] = {}
    loans_by_emp: dict[uuid.UUID, list[EmployeeLoan]] = {}
    backdated_comps: list[EmployeeCompHistory] = []
    if unique_emp_ids:
        sens_by_emp = {
            s.employee_id: s
            for s in (
                await session.execute(
                    select(EmployeeSensitiveData).where(
                        EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                        EmployeeSensitiveData.employee_id.in_(unique_emp_ids),
                    )
                )
            ).scalars().all()
        }
        for ln in (
            await session.execute(
                select(EmployeeLoan).where(
                    EmployeeLoan.tenant_id == ctx.tenant_id,
                    EmployeeLoan.employee_id.in_(unique_emp_ids),
                    EmployeeLoan.status == "active",
                    EmployeeLoan.balance_amt > ZERO,
                )
            )
        ).scalars().all():
            loans_by_emp.setdefault(ln.employee_id, []).append(ln)

        backdated_comps = list(
            (
                await session.execute(
                    select(EmployeeCompHistory).where(
                        EmployeeCompHistory.tenant_id == ctx.tenant_id,
                        EmployeeCompHistory.employee_id.in_(unique_emp_ids),
                        EmployeeCompHistory.effective_from < period_start,
                        EmployeeCompHistory.arrears_processed.is_(False),
                    )
                )
            ).scalars().all()
        )

    # Settle loan EMI & arrears strictly ONCE per unique employee across all mid-month segments
    for emp_id in unique_emp_ids:
        for ln in loans_by_emp.get(emp_id, []):
            if (ln.start_year, ln.start_month) <= (run.pay_year, run.pay_month):
                ded = min(ln.emi_amt, ln.balance_amt)
                ln.balance_amt = max(ZERO, ln.balance_amt - ded)
                if ln.balance_amt == ZERO:
                    ln.status = "closed"
    for ch in backdated_comps:
        ch.arrears_processed = True

    # Dispatch 25-employee chunks to isolated pdf_exports Celery queue (inline cache only for <=25 items)
    render_inline = len(item_rows) <= PAYSLIP_CHUNK_SIZE
    for chunk in chunk_items(item_rows, chunk_size=PAYSLIP_CHUNK_SIZE):
        chunk_item_ids = [str(item.id) for item, _emp in chunk]
        if not render_inline:
            try:
                generate_payslip_chunk_task.apply_async(
                    args=[str(ctx.tenant_id), str(run.id), chunk_item_ids],
                    queue="pdf_exports",
                )
            except Exception:
                logger.warning(
                    "Celery pdf_exports broker unavailable; rendering this payslip chunk inline."
                )
                render_inline = True

        for item, emp in chunk:
            sens = sens_by_emp.get(emp.id)
            pan_plain = decrypt_secret(sens.pan_enc) if (sens and sens.pan_enc) else None
            pw, hint = derive_payslip_password(
                pan_plain=pan_plain,
                first_name=emp.first_name,
                dob=emp.dob,
            )
            item.payslip_password_hint = hint if payload.password_protect_pdfs else None
            item.payslip_s3_key = (
                f"tenants/{ctx.tenant_id}/payslips/{run.pay_year}-{run.pay_month:02d}/{item.id}.pdf"
            )
            if render_inline:
                pdf_bytes = build_payslip_pdf_bytes(
                    dict(item.payslip_snapshot_jsonb or {}),
                    company_name=company_name,
                )
                item.payslip_pdf_enc = encrypt_payslip_pdf(
                    pdf_bytes,
                    user_password=pw if payload.password_protect_pdfs else None,
                )

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.run.finalized_stage2",
        entity_type="payroll_run",
        entity_id=run.id,
    )
    await session.flush()
    return _to_run_response(run)


async def purge_dry_run(session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID) -> None:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    if not run.is_dry_run:
        raise ConflictError(
            "Only Sandbox Dry-Run payroll records may be purged.",
            code="CANNOT_PURGE_LIVE_PAYROLL",
        )
    run.deleted_at = datetime.now(UTC)
    await session.flush()


# ---------------------------------------------------------------------------
# 5. Off-Cycle Salary Hold Release & Upload-Ready Statutory / Bank Exports
# ---------------------------------------------------------------------------
async def release_holds_batch(
    session: AsyncSession, ctx: TenantContext, payload: HoldReleaseBatchRequest
) -> HoldReleaseBatchResponse:
    rows = (
        await session.execute(
            select(PayrollHold, PayrollItem, PayrollRun, Employee)
            .join(
                PayrollItem,
                (PayrollItem.id == PayrollHold.payroll_item_id)
                & (PayrollItem.tenant_id == PayrollHold.tenant_id),
            )
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollHold.tenant_id == ctx.tenant_id,
                PayrollHold.payroll_item_id.in_(payload.payroll_item_ids),
                PayrollHold.status == "held",
            )
        )
    ).all()
    if not rows:
        raise NotFoundError("No active held payroll items found for release.")

    payout_rows: list[BankPayoutRow] = []
    for hold, _item, run, emp in rows:
        if run.is_dry_run:
            raise ConflictError("Cannot release holds from a Dry-Run.", code="DRY_RUN_SIDE_EFFECT_BLOCKED")
        sens = (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                    EmployeeSensitiveData.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()
        acc = decrypt_secret(sens.bank_account_enc) if (sens and sens.bank_account_enc) else ""
        ifsc = sens.bank_ifsc if (sens and sens.bank_ifsc) else ""
        bname = sens.bank_name if (sens and sens.bank_name) else "BANK"
        payout_rows.append(
            BankPayoutRow(
                emp_code=emp.emp_code,
                beneficiary_name=f"{emp.first_name} {emp.last_name}".strip(),
                bank_account_no=acc,
                bank_ifsc=ifsc,
                bank_name=bname,
                amount=hold.held_amount,
                payout_status="on_hold",
                narration=f"HOLD RELEASE {run.pay_year}-{run.pay_month:02d}",
            )
        )

    csv_text, cnt, total_amt = generate_bank_neft_csv(
        payout_rows,
        bank_format=payload.bank_format,
        include_released_holds=True,
    )
    batch = DisbursementBatch(
        tenant_id=ctx.tenant_id,
        legal_entity_id=payload.legal_entity_id,
        payroll_run_id=None,
        batch_type="hold_release",
        bank_format=payload.bank_format,
        total_items=cnt,
        total_amount=total_amt,
        utr_reference=payload.utr_reference,
        status="disbursed" if payload.utr_reference else "generated",
        disbursed_at=datetime.now(UTC) if payload.utr_reference else None,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(batch)
    await session.flush()

    now = datetime.now(UTC)
    for hold, item, _run, _emp in rows:
        hold.status = "released"
        hold.release_batch_id = batch.id
        hold.released_by_membership_id = ctx.membership_id
        hold.released_at = now
        item.payout_status = "disbursed"

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.holds.released_batch",
        entity_type="disbursement_batch",
        entity_id=batch.id,
        after_jsonb={"count": cnt, "total_amount": str(total_amt)},
    )
    await session.flush()
    return HoldReleaseBatchResponse(
        batch_id=batch.id,
        bank_format=batch.bank_format,
        total_items=cnt,
        total_amount=total_amt,
        neft_csv=csv_text,
    )


async def export_run_bank_neft(
    session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID, bank_format: str
) -> str:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    if run.is_dry_run:
        raise ConflictError(
            "Sandbox Dry-Run payroll runs cannot export bank NEFT files.",
            code="DRY_RUN_SIDE_EFFECT_BLOCKED",
        )
    if run.status != "disbursed_finalized":
        raise ConflictError(
            "Payroll run must be finalized before exporting the bank NEFT file.",
            code="INVALID_PAYROLL_STATE",
        )

    rows = (
        await session.execute(
            select(PayrollItem, Employee)
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(PayrollItem.tenant_id == ctx.tenant_id, PayrollItem.payroll_run_id == run.id)
        )
    ).all()

    emp_ids = [emp.id for _it, emp in rows]
    sens_map = (
        {
            s.employee_id: s
            for s in (
                await session.execute(
                    select(EmployeeSensitiveData).where(
                        EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                        EmployeeSensitiveData.employee_id.in_(emp_ids),
                    )
                )
            ).scalars().all()
        }
        if emp_ids
        else {}
    )
    payouts: list[BankPayoutRow] = []
    for item, emp in rows:
        sens = sens_map.get(emp.id)
        acc = decrypt_secret(sens.bank_account_enc) if (sens and sens.bank_account_enc) else ""
        ifsc = sens.bank_ifsc if (sens and sens.bank_ifsc) else ""
        bname = sens.bank_name if (sens and sens.bank_name) else "BANK"
        payouts.append(
            BankPayoutRow(
                emp_code=emp.emp_code,
                beneficiary_name=f"{emp.first_name} {emp.last_name}".strip(),
                bank_account_no=acc,
                bank_ifsc=ifsc,
                bank_name=bname,
                amount=item.net_pay,
                payout_status=item.payout_status,
                narration=f"SALARY {run.pay_year}-{run.pay_month:02d}",
            )
        )

    csv_text, cnt, total_amt = generate_bank_neft_csv(payouts, bank_format=bank_format)
    session.add(
        DisbursementBatch(
            tenant_id=ctx.tenant_id,
            legal_entity_id=run.legal_entity_id,
            payroll_run_id=run.id,
            batch_type="regular_salary",
            bank_format=bank_format.upper(),
            total_items=cnt,
            total_amount=total_amt,
            status="generated",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )
    for item, _emp in rows:
        if item.payout_status == "ready":
            item.payout_status = "disbursed"
    await session.flush()
    return csv_text


async def export_run_epf_ecr(session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID) -> str:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    rows = (
        await session.execute(
            select(PayrollItem, Employee)
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(PayrollItem.tenant_id == ctx.tenant_id, PayrollItem.payroll_run_id == run.id)
        )
    ).all()

    ecr_rows: list[EcrMemberRow] = []
    for item, emp in rows:
        sens = (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                    EmployeeSensitiveData.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()
        lines = {
            ln.component_code: ln.amount
            for ln in (
                await session.execute(
                    select(PayrollItemLine).where(
                        PayrollItemLine.tenant_id == ctx.tenant_id,
                        PayrollItemLine.payroll_item_id == item.id,
                    )
                )
            ).scalars().all()
        }
        ee_pf = lines.get("EPF_EE", ZERO)
        er_eps = lines.get("EPS_ER", ZERO)
        er_diff = lines.get("EPF_ER", ZERO)
        if ee_pf <= ZERO and er_eps <= ZERO:
            continue
        basic_amt = lines.get("BASIC", item.gross_pay)
        epf_w = min(basic_amt, Decimal("15000.00"))
        ecr_rows.append(
            EcrMemberRow(
                uan=(sens.uan if sens and sens.uan else ""),
                member_name=f"{emp.first_name} {emp.last_name}".strip(),
                gross_wages=item.gross_pay,
                epf_wages=epf_w,
                eps_wages=epf_w,
                edli_wages=epf_w,
                ee_pf=ee_pf,
                er_eps=er_eps,
                er_epf_diff=er_diff,
                ncp_days=item.lop_days,
            )
        )
    return generate_epf_ecr_txt(ecr_rows)


async def export_run_esi_csv(session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID) -> str:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    rows = (
        await session.execute(
            select(PayrollItem, Employee)
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(PayrollItem.tenant_id == ctx.tenant_id, PayrollItem.payroll_run_id == run.id)
        )
    ).all()

    esi_rows: list[EsiMemberRow] = []
    for item, emp in rows:
        sens = (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                    EmployeeSensitiveData.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()
        esi_ee = (
            await session.execute(
                select(PayrollItemLine.amount).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id == item.id,
                    PayrollItemLine.component_code == "ESI_EE",
                )
            )
        ).scalar_one_or_none()
        if esi_ee is None or esi_ee <= ZERO:
            continue
        esi_rows.append(
            EsiMemberRow(
                esic_no=(sens.esic_no if sens and sens.esic_no else ""),
                member_name=f"{emp.first_name} {emp.last_name}".strip(),
                paid_days=item.paid_days,
                esi_wages=item.gross_pay,
            )
        )
    return generate_esi_return_csv(esi_rows)


async def export_run_pt_lwf_csv(session: AsyncSession, ctx: TenantContext, run_id: uuid.UUID) -> str:
    run = await _get_run_or_404(session, ctx.tenant_id, run_id)
    items = (
        await session.execute(
            select(PayrollItem).where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.payroll_run_id == run.id,
            )
        )
    ).scalars().all()

    records: list[tuple[str, str, Decimal]] = []
    for item in items:
        state_code = str(item.payslip_snapshot_jsonb.get("state_code", "IN"))
        lines = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id == item.id,
                    PayrollItemLine.component_code.in_(["PT", "LWF_EE", "LWF_ER"]),
                )
            )
        ).scalars().all()
        for ln in lines:
            records.append((state_code, ln.component_code, ln.amount))
    return generate_pt_lwf_summary_csv(records)


# ---------------------------------------------------------------------------
# 6. Employee Self-Service (ESS) Payslips & Tax Portal
# ---------------------------------------------------------------------------
async def _get_actor_employee(session: AsyncSession, ctx: TenantContext) -> Employee:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.membership_id == ctx.membership_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("No employee profile linked to your workspace membership.")
    return emp


async def list_my_payslips(
    session: AsyncSession, ctx: TenantContext
) -> list[PayrollItemResponse]:
    emp = await _get_actor_employee(session, ctx)
    rows = (
        await session.execute(
            select(PayrollItem, PayrollRun)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.employee_id == emp.id,
                PayrollRun.status == "disbursed_finalized",
                PayrollRun.is_dry_run.is_(False),
                PayrollItem.deleted_at.is_(None),
            )
            .order_by(PayrollRun.pay_year.desc(), PayrollRun.pay_month.desc())
        )
    ).all()

    results: list[PayrollItemResponse] = []
    for item, _run in rows:
        lns = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id == item.id,
                )
            )
        ).scalars().all()
        results.append(
            PayrollItemResponse(
                id=item.id,
                payroll_run_id=item.payroll_run_id,
                employee_id=emp.id,
                emp_code=emp.emp_code,
                emp_name=f"{emp.first_name} {emp.last_name}".strip(),
                segment_start_date=item.segment_start_date,
                segment_end_date=item.segment_end_date,
                day_calc_basis=item.day_calc_basis,
                denominator_days=item.denominator_days,
                paid_days=item.paid_days,
                lop_days=item.lop_days,
                gross_pay=item.gross_pay,
                total_deductions=item.total_deductions,
                employer_statutory=item.employer_statutory,
                net_pay=item.net_pay,
                payout_status=item.payout_status,
                hold_reason=item.hold_reason,
                is_fnf=item.is_fnf,
                payslip_password_hint=item.payslip_password_hint,
                snapshot=dict(item.payslip_snapshot_jsonb or {}),
                lines=[
                    PayrollItemLineResponse(
                        component_code=ln_row.component_code,
                        component_name=ln_row.component_name,
                        category=ln_row.category,
                        amount=ln_row.amount,
                        taxable_amount=ln_row.taxable_amount,
                        is_arrear=ln_row.is_arrear,
                    )
                    for ln_row in lns
                ],
            )
        )
    return results


async def download_my_payslip_pdf(
    session: AsyncSession,
    ctx: TenantContext,
    item_id: uuid.UUID,
    supplied_password: str | None,
) -> bytes:
    emp = await _get_actor_employee(session, ctx)
    item = (
        await session.execute(
            select(PayrollItem)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.id == item_id,
                PayrollItem.employee_id == emp.id,
                PayrollRun.status == "disbursed_finalized",
                PayrollRun.is_dry_run.is_(False),
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise NotFoundError("Payslip not found.")

    if item.payslip_pdf_enc:
        return decrypt_payslip_pdf(item.payslip_pdf_enc, supplied_password=supplied_password)

    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == ctx.tenant_id))
    ).scalar_one_or_none()
    return build_payslip_pdf_bytes(
        dict(item.payslip_snapshot_jsonb or {}),
        company_name=tenant.name if tenant else "Organization",
    )


async def _project_employee_tds(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    emp: Employee,
    regime: str,
    deductions_map: dict[str, Any],
) -> tuple[Decimal, Decimal]:
    comp = (
        await session.execute(
            select(EmployeeCompHistory)
            .where(
                EmployeeCompHistory.tenant_id == tenant_id,
                EmployeeCompHistory.employee_id == emp.id,
                EmployeeCompHistory.deleted_at.is_(None),
            )
            .order_by(EmployeeCompHistory.effective_from.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    monthly_gross = comp.monthly_gross if comp else ZERO
    today = datetime.now(UTC).date()
    _, rem_future = indian_financial_year_info(today.year, today.month)
    rules = await _load_published_rule_records(session, "IN")
    tds_rule = resolve_effective_rule(
        rules,
        country_code="IN",
        rule_type="TDS",
        pay_period_start=today,
        pay_period_end=today,
    )
    assert tds_rule is not None
    res = calculate_monthly_tds(
        regime=regime,
        ytd_taxable_gross=monthly_gross * Decimal(str(11 - rem_future)),
        prev_employer_income=ZERO,
        current_month_taxable_gross=monthly_gross,
        projected_monthly_taxable_gross=monthly_gross,
        remaining_future_months=rem_future,
        ytd_tds_deducted=ZERO,
        prev_employer_tds=ZERO,
        annual_pt_deduction=Decimal("2400.00"),
        deductions_jsonb=deductions_map,
        has_valid_pan=True,
        rules_jsonb=tds_rule.rules_jsonb,
    )
    return res.total_annual_tax, res.monthly_tds


async def get_my_tax_declaration(
    session: AsyncSession, ctx: TenantContext, financial_year: str
) -> TaxDeclarationResponse:
    emp = await _get_actor_employee(session, ctx)
    decl = (
        await session.execute(
            select(TaxDeclaration).where(
                TaxDeclaration.tenant_id == ctx.tenant_id,
                TaxDeclaration.employee_id == emp.id,
                TaxDeclaration.financial_year == financial_year,
                TaxDeclaration.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    if decl is None:
        decl = TaxDeclaration(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            financial_year=financial_year,
            regime="new",
            declared_jsonb={},
            verified_jsonb={},
            proofs_s3_keys=[],
            verification_status="draft",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(decl)
        await session.flush()

    eff_map = (
        dict(decl.verified_jsonb)
        if decl.verification_status == "verified"
        else dict(decl.declared_jsonb)
    )
    ann_tax, mon_tds = await _project_employee_tds(
        session, ctx.tenant_id, emp, decl.regime, eff_map
    )
    return TaxDeclarationResponse(
        id=decl.id,
        employee_id=decl.employee_id,
        financial_year=decl.financial_year,
        regime=decl.regime,
        declared_jsonb=dict(decl.declared_jsonb or {}),
        verified_jsonb=dict(decl.verified_jsonb or {}),
        proofs_s3_keys=list(decl.proofs_s3_keys or []),
        verification_status=decl.verification_status,
        projected_annual_tax=ann_tax,
        projected_monthly_tds=mon_tds,
    )


async def upsert_my_tax_declaration(
    session: AsyncSession, ctx: TenantContext, payload: TaxDeclarationUpsertRequest
) -> TaxDeclarationResponse:
    emp = await _get_actor_employee(session, ctx)
    decl = (
        await session.execute(
            select(TaxDeclaration).where(
                TaxDeclaration.tenant_id == ctx.tenant_id,
                TaxDeclaration.employee_id == emp.id,
                TaxDeclaration.financial_year == payload.financial_year.strip(),
                TaxDeclaration.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    clean_declared = {str(k).upper(): str(v) for k, v in payload.declared_jsonb.items()}
    next_status = "submitted" if payload.submit_for_verification else "draft"

    if decl is None:
        decl = TaxDeclaration(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            financial_year=payload.financial_year.strip(),
            regime=payload.regime,
            declared_jsonb=clean_declared,
            verified_jsonb={},
            proofs_s3_keys=payload.proofs_s3_keys,
            verification_status=next_status,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(decl)
    else:
        decl.regime = payload.regime
        decl.declared_jsonb = clean_declared
        decl.proofs_s3_keys = payload.proofs_s3_keys
        decl.verification_status = next_status
        decl.updated_by = ctx.identity_id

    await session.flush()
    ann_tax, mon_tds = await _project_employee_tds(
        session, ctx.tenant_id, emp, decl.regime, clean_declared
    )
    return TaxDeclarationResponse(
        id=decl.id,
        employee_id=decl.employee_id,
        financial_year=decl.financial_year,
        regime=decl.regime,
        declared_jsonb=dict(decl.declared_jsonb or {}),
        verified_jsonb=dict(decl.verified_jsonb or {}),
        proofs_s3_keys=list(decl.proofs_s3_keys or []),
        verification_status=decl.verification_status,
        projected_annual_tax=ann_tax,
        projected_monthly_tds=mon_tds,
    )


async def verify_employee_tax_declaration(
    session: AsyncSession,
    ctx: TenantContext,
    declaration_id: uuid.UUID,
    payload: TaxDeclarationVerifyRequest,
) -> TaxDeclarationResponse:
    grants = await load_actor_grants(session, ctx)
    has_tax_proof_flag = any("emp.documents.tax_proofs" in g.sensitive_flags for g in grants)
    if not has_tax_proof_flag:
        raise ForbiddenError(
            "Missing sensitive permission 'emp.documents.tax_proofs' required to verify tax POI proofs.",
            code="TAX_PROOF_ACCESS_DENIED",
        )

    decl = (
        await session.execute(
            select(TaxDeclaration).where(
                TaxDeclaration.tenant_id == ctx.tenant_id,
                TaxDeclaration.id == declaration_id,
                TaxDeclaration.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if decl is None:
        raise NotFoundError("Tax declaration not found.")

    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id == decl.employee_id,
            )
        )
    ).scalar_one()

    clean_verified = {str(k).upper(): str(v) for k, v in payload.verified_jsonb.items()}
    decl.verified_jsonb = clean_verified
    decl.verification_status = payload.status
    decl.verified_by_membership_id = ctx.membership_id
    decl.verified_at = datetime.now(UTC)
    decl.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="payroll.tax_declaration.verified",
        entity_type="tax_declaration",
        entity_id=decl.id,
        after_jsonb={"status": payload.status},
    )
    await session.flush()

    eff_map = clean_verified if payload.status == "verified" else dict(decl.declared_jsonb)
    ann_tax, mon_tds = await _project_employee_tds(
        session, ctx.tenant_id, emp, decl.regime, eff_map
    )
    return TaxDeclarationResponse(
        id=decl.id,
        employee_id=decl.employee_id,
        financial_year=decl.financial_year,
        regime=decl.regime,
        declared_jsonb=dict(decl.declared_jsonb or {}),
        verified_jsonb=dict(decl.verified_jsonb or {}),
        proofs_s3_keys=list(decl.proofs_s3_keys or []),
        verification_status=decl.verification_status,
        projected_annual_tax=ann_tax,
        projected_monthly_tds=mon_tds,
    )


# ---------------------------------------------------------------------------
# 7. Quarterly Form 24Q & Annual Form 16 Part B (MVP 1B — ST-606)
# ---------------------------------------------------------------------------
async def export_form_24q(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    legal_entity_id: uuid.UUID,
    financial_year: str,
    quarter: str,
) -> Any:
    from src.payroll.schemas import Form24QExportResponse
    from src.payroll.tax_filings import (
        Form24QDeducteeRow,
        generate_form_24q_bundle,
        resolve_indian_fy_quarter_months,
    )

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == legal_entity_id,
                LegalEntity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if entity is None:
        raise NotFoundError("Legal entity not found.")

    q_months = set(resolve_indian_fy_quarter_months(financial_year, quarter))
    item_rows = (
        await session.execute(
            select(PayrollItem, PayrollRun, Employee)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .join(
                Employee,
                (Employee.id == PayrollItem.employee_id)
                & (Employee.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollRun.legal_entity_id == legal_entity_id,
                PayrollRun.status == "disbursed_finalized",
                PayrollRun.is_dry_run.is_(False),
            )
        )
    ).all()

    deductee_rows: list[Form24QDeducteeRow] = []
    for item, run, emp in item_rows:
        if (run.pay_year, run.pay_month) not in q_months:
            continue
        lines = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id == item.id,
                )
            )
        ).scalars().all()
        taxable_paid = sum(
            (ln.taxable_amount for ln in lines if ln.category in {"earning", "arrear", "reimbursement"}),
            ZERO,
        )
        tds_amt = sum((ln.amount for ln in lines if ln.component_code == "TDS"), ZERO)
        sens = (
            await session.execute(
                select(EmployeeSensitiveData).where(
                    EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                    EmployeeSensitiveData.employee_id == emp.id,
                )
            )
        ).scalar_one_or_none()
        pan_plain = decrypt_secret(sens.pan_enc) if (sens and sens.pan_enc) else None
        cal_last = calendar.monthrange(run.pay_year, run.pay_month)[1]
        pay_dt = run.finalized_at.date() if run.finalized_at else date(run.pay_year, run.pay_month, cal_last)
        deductee_rows.append(
            Form24QDeducteeRow(
                pay_year=run.pay_year,
                pay_month=run.pay_month,
                payment_date=pay_dt,
                emp_code=emp.emp_code,
                emp_name=f"{emp.first_name} {emp.last_name}".strip(),
                pan_plain=pan_plain,
                taxable_amount_paid=taxable_paid,
                tds_deducted=tds_amt,
            )
        )

    bundle = generate_form_24q_bundle(
        financial_year=financial_year,
        quarter=quarter,
        employer_name=entity.name,
        employer_tan=entity.tan,
        employer_pan=entity.pan,
        rows=deductee_rows,
    )
    return Form24QExportResponse(
        financial_year=bundle.financial_year,
        quarter=bundle.quarter,
        employer_tan=bundle.employer_tan,
        challan_count=bundle.challan_count,
        deductee_row_count=bundle.deductee_row_count,
        total_taxable_paid=bundle.total_taxable_paid,
        total_tds_deposited=bundle.total_tds_deposited,
        annexure_csv=bundle.annexure_csv,
        fvu_batch_txt=bundle.fvu_batch_txt,
    )


async def compute_employee_form16_summary(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    employee_id: uuid.UUID,
    financial_year: str,
) -> Any:
    from src.payroll.tax_filings import compute_form16_part_b, resolve_full_fy_months

    emp = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.id == employee_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")
    is_self = emp.membership_id is not None and emp.membership_id == ctx.membership_id
    if not is_self and not await actor_can_access_employee(session, ctx, emp, "emp.view"):
        raise ForbiddenError(
            "You do not have permission to view Form 16 for this employee.",
            code="FORM16_SCOPE_FORBIDDEN",
        )

    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == ctx.tenant_id,
                LegalEntity.id == emp.legal_entity_id,
            )
        )
    ).scalar_one()

    fy_months = set(resolve_full_fy_months(financial_year))
    item_rows = (
        await session.execute(
            select(PayrollItem, PayrollRun)
            .join(
                PayrollRun,
                (PayrollRun.id == PayrollItem.payroll_run_id)
                & (PayrollRun.tenant_id == PayrollItem.tenant_id),
            )
            .where(
                PayrollItem.tenant_id == ctx.tenant_id,
                PayrollItem.employee_id == emp.id,
                PayrollRun.status == "disbursed_finalized",
                PayrollRun.is_dry_run.is_(False),
            )
        )
    ).all()

    in_app_gross = ZERO
    in_app_exempt_reimb = ZERO
    in_app_pt = ZERO
    in_app_tds = ZERO
    for item, run in item_rows:
        if (run.pay_year, run.pay_month) not in fy_months:
            continue
        lines = (
            await session.execute(
                select(PayrollItemLine).where(
                    PayrollItemLine.tenant_id == ctx.tenant_id,
                    PayrollItemLine.payroll_item_id == item.id,
                )
            )
        ).scalars().all()
        for ln in lines:
            if ln.category in {"earning", "arrear", "reimbursement"}:
                in_app_gross += ln.amount
                if ln.category == "reimbursement" and ln.taxable_amount == ZERO:
                    in_app_exempt_reimb += ln.amount
            elif ln.component_code == "PT":
                in_app_pt += ln.amount
            elif ln.component_code == "TDS":
                in_app_tds += ln.amount

    ytd = (
        await session.execute(
            select(PayrollYtdImport).where(
                PayrollYtdImport.tenant_id == ctx.tenant_id,
                PayrollYtdImport.employee_id == emp.id,
                PayrollYtdImport.financial_year == financial_year,
                PayrollYtdImport.validation_status == "signed_off",
                PayrollYtdImport.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    decl = (
        await session.execute(
            select(TaxDeclaration).where(
                TaxDeclaration.tenant_id == ctx.tenant_id,
                TaxDeclaration.employee_id == emp.id,
                TaxDeclaration.financial_year == financial_year,
                TaxDeclaration.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    sens = (
        await session.execute(
            select(EmployeeSensitiveData).where(
                EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                EmployeeSensitiveData.employee_id == emp.id,
            )
        )
    ).scalar_one_or_none()
    pan_plain = decrypt_secret(sens.pan_enc) if (sens and sens.pan_enc) else None
    rules = await _load_published_rule_records(session, "IN")

    return compute_form16_part_b(
        financial_year=financial_year,
        employer_name=entity.name,
        employer_tan=entity.tan,
        employer_pan=entity.pan,
        emp_code=emp.emp_code,
        emp_name=f"{emp.first_name} {emp.last_name}".strip(),
        employee_pan=pan_plain,
        regime=decl.regime if decl else "new",
        in_app_gross_earnings=in_app_gross,
        in_app_exempt_reimbursements=in_app_exempt_reimb,
        in_app_pt_deducted=in_app_pt,
        in_app_tds_deducted=in_app_tds,
        ytd_opening_gross=ytd.ytd_gross if ytd else ZERO,
        ytd_opening_pt=ytd.ytd_pt if ytd else ZERO,
        ytd_opening_tds=ytd.ytd_tds if ytd else ZERO,
        prev_employer_income=ytd.prev_emp_income if ytd else ZERO,
        prev_employer_tds=ytd.prev_emp_tds if ytd else ZERO,
        verified_deductions_jsonb=(
            dict(decl.verified_jsonb)
            if (decl and decl.verification_status == "verified")
            else {}
        ),
        rules=rules,
    )


async def get_employee_form16_response(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    employee_id: uuid.UUID,
    financial_year: str,
) -> Any:
    from dataclasses import asdict

    from src.payroll.schemas import Form16PartBResponse

    summary = await compute_employee_form16_summary(
        session, ctx, employee_id=employee_id, financial_year=financial_year
    )
    return Form16PartBResponse(**asdict(summary))


async def download_my_form16_pdf(
    session: AsyncSession, ctx: TenantContext, financial_year: str
) -> bytes:
    from src.payroll.tax_filings import build_form16_part_b_pdf_bytes

    emp = await _get_actor_employee(session, ctx)
    summary = await compute_employee_form16_summary(
        session, ctx, employee_id=emp.id, financial_year=financial_year
    )
    return build_form16_part_b_pdf_bytes(summary)
