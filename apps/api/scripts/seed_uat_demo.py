"""Idempotent UAT Demo Workspace Seeder for KaryaHR.

Provisions workspace `acme-india` (Acme Technologies India Pvt Ltd) on the Scale plan
with 6 role accounts, org masters, shifts, leave types/balances, salary structure,
employee job/compensation history, and company policies for immediate UAT testing.

Usage:
    uv run python scripts/seed_uat_demo.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.models import AttendancePolicy, Shift
from src.core.database import activate_auth_bootstrap, activate_tenant_rls, get_engine, get_session_factory
from src.core.security import encrypt_secret, hash_password
from src.employees.models import (
    DpdpConsent,
    Employee,
    EmployeeCompHistory,
    EmployeeJobHistory,
    EmployeeSensitiveData,
)
from src.ess.models import Announcement, PolicyDocument
from src.identity.models import Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.rbac import DEFAULT_ROLE_TEMPLATES, DataScope
from src.leave.models import LeaveBalance, LeaveLedger, LeaveType
from src.org.models import Branch, Department, Designation, EmployeeIdSeries, LegalEntity, PayGroup
from src.payroll.formula import DEFAULT_INDIA_SALARY_COMPONENTS
from src.payroll.models import SalaryStructure
from src.platform.models import Subscription, SubscriptionPlan, Tenant


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} must be set in the environment.")
    return value


def _demo_credential() -> str:
    return _require_env("UAT_DEMO_CREDENTIAL")


def _demo_mfa_secret() -> str:
    return _require_env("UAT_DEMO_MFA_SECRET")


async def _ensure_demo_consents(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    await activate_tenant_rls(session, tenant_id=tenant_id)
    employees = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    existing = {
        (row.employee_id, row.consent_scope, row.notice_version)
        for row in (
            await session.execute(
                select(DpdpConsent).where(DpdpConsent.tenant_id == tenant_id)
            )
        ).scalars().all()
    }
    notice_version = "2026-12-01"
    for emp in employees:
        for scope in ("selfie", "kyc"):
            key = (emp.id, scope, notice_version)
            if key in existing:
                continue
            session.add(
                DpdpConsent(
                    tenant_id=tenant_id,
                    employee_id=emp.id,
                    notice_version=notice_version,
                    consent_scope=scope,
                    accepted_at=datetime.now(UTC),
                )
            )


NAMED_SHIFTS: tuple[tuple[str, time, time, bool], ...] = (
    ("Morning", time(8, 0), time(17, 0), False),
    ("Overlap", time(12, 0), time(21, 0), False),
    ("Evening", time(15, 0), time(0, 0), False),
    ("Night", time(17, 0), time(2, 0), True),
)


async def _ensure_named_shifts(session: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Shift]:
    await activate_tenant_rls(session, tenant_id=tenant_id)
    existing = {
        row.name: row
        for row in (
            await session.execute(
                select(Shift).where(Shift.tenant_id == tenant_id, Shift.deleted_at.is_(None))
            )
        ).scalars().all()
    }
    created: dict[str, Shift] = {}
    for name, start, end, night in NAMED_SHIFTS:
        row = existing.get(name)
        if row is None:
            row = Shift(
                tenant_id=tenant_id,
                name=name,
                start_time=start,
                end_time=end,
                is_night_shift=night,
                grace_mins=15,
                min_full_day_mins=480,
                min_half_day_mins=240,
                ot_eligible=True,
            )
            session.add(row)
            await session.flush()
        created[name] = row
    return created


async def _ensure_demo_mfa(session: AsyncSession) -> None:
    secret = _demo_mfa_secret()
    privileged = {
        "owner@acmeindia.in",
        "admin@acmeindia.in",
        "hr@acmeindia.in",
        "payroll@acmeindia.in",
    }
    identities = (
        await session.execute(select(Identity).where(Identity.email.in_(privileged)))
    ).scalars().all()
    for identity in identities:
        identity.mfa_enabled = True
        identity.mfa_secret_enc = encrypt_secret(secret)


async def seed_uat_workspace() -> None:
    factory = get_session_factory()
    async with factory() as session:
        await activate_auth_bootstrap(session)
        existing = (
            await session.execute(select(Tenant).where(Tenant.slug == "acme-india"))
        ).scalar_one_or_none()
        if existing is not None:
            await _ensure_demo_consents(session, existing.id)
            await _ensure_named_shifts(session, existing.id)
            await _ensure_demo_mfa(session)
            await session.commit()
            print("UAT workspace 'acme-india' already exists — consents, shifts, and MFA ensured.")
            return

        plan = (
            await session.execute(
                select(SubscriptionPlan).where(SubscriptionPlan.code == "scale")
            )
        ).scalar_one_or_none()
        if plan is None:
            raise RuntimeError(
                "SubscriptionPlan 'scale' not found. Run `alembic upgrade head` first."
            )

        pw_hash = hash_password(_demo_credential())

        tenant = Tenant(
            slug="acme-india",
            name="Acme Technologies India Pvt Ltd",
            status="active",
            country_code="IN",
            multi_entity_enabled=False,
        )
        session.add(tenant)
        await session.flush()

        session.add(
            Subscription(
                tenant_id=tenant.id,
                plan_id=plan.id,
                billing_cycle="monthly",
                billed_seats=25,
                status="active",
                gstin="29AABCA1234K1Z5",
                current_period_end=datetime.now(UTC) + timedelta(days=365),
            )
        )

        # Activate PostgreSQL FORCE RLS context for all tenant-scoped tables
        await activate_tenant_rls(session, tenant_id=tenant.id)

        entity = LegalEntity(
            tenant_id=tenant.id,
            name="Acme Technologies India Pvt Ltd",
            is_default=True,
            pan="AABCA1234K",
            tan="BLRA12345E",
            pf_est_code="PYBOM0012345000",
            esi_code="31000123450001001",
            pt_reg_no="KA-PT-2026-9981",
        )
        session.add(entity)
        await session.flush()

        roles_by_code: dict[str, Role] = {}
        for tpl in DEFAULT_ROLE_TEMPLATES:
            role = Role(
                tenant_id=tenant.id,
                code=tpl.code,
                name=tpl.name,
                is_system_template=True,
                requires_mfa=tpl.requires_mfa,
                permissions_jsonb=list(tpl.permissions),
                sensitive_flags_jsonb=list(tpl.sensitive_flags),
            )
            session.add(role)
            roles_by_code[tpl.code] = role
        await session.flush()

        # Org Structure: 2 Branches, 3 Departments, 4 Designations, 1 PayGroup, 1 ID Series
        blr_branch = Branch(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Bengaluru HQ (Indiranagar)",
            state_code="KA",
            country_code="IN",
            timezone="Asia/Kolkata",
        )
        mum_branch = Branch(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Mumbai Regional Office (BKC)",
            state_code="MH",
            country_code="IN",
            timezone="Asia/Kolkata",
        )
        session.add_all([blr_branch, mum_branch])

        dept_eng = Department(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Engineering & Product",
            code="ENG",
        )
        dept_hr = Department(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="People & HR",
            code="HR",
        )
        dept_fin = Department(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Finance & Operations",
            code="FIN",
        )
        session.add_all([dept_eng, dept_hr, dept_fin])

        desig_ceo = Designation(tenant_id=tenant.id, name="Founder & CEO", code="CEO")
        desig_hr = Designation(tenant_id=tenant.id, name="Head of People", code="VP-HR")
        desig_fin = Designation(tenant_id=tenant.id, name="Payroll & Finance Lead", code="FIN-LD")
        desig_mgr = Designation(tenant_id=tenant.id, name="Engineering Manager", code="ENG-MGR")
        desig_swe = Designation(tenant_id=tenant.id, name="Senior Software Engineer", code="SR-SWE")
        session.add_all([desig_ceo, desig_hr, desig_fin, desig_mgr, desig_swe])

        pay_group = PayGroup(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Monthly Salaried (Calendar Days)",
            pay_day_of_month=1,
            attendance_cutoff_start_day=1,
            attendance_cutoff_end_day=31,
            day_calc_basis="calendar_days",
        )
        id_series = EmployeeIdSeries(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            employment_type="full_time",
            prefix="EMP-",
            next_number=7,
            padding_width=4,
        )
        session.add_all([pay_group, id_series])

        # Shift, Attendance Policy & Leave Policies
        general_shift = Shift(
            tenant_id=tenant.id,
            name="General Shift (09:30 - 18:30 IST)",
            start_time=time(9, 30),
            end_time=time(18, 30),
            is_night_shift=False,
            grace_mins=15,
            min_full_day_mins=480,
            min_half_day_mins=240,
            ot_eligible=True,
        )
        session.add(general_shift)
        await session.flush()
        await _ensure_named_shifts(session, tenant.id)

        session.add(
            AttendancePolicy(
                tenant_id=tenant.id,
                scope_level="company",
                shift_id=general_shift.id,
                punch_pairing_mode="first_last",
                weekly_off_jsonb={"days": ["SAT", "SUN"]},
                max_monthly_regularizations=4,
            )
        )

        lt_cl = LeaveType(
            tenant_id=tenant.id,
            code="CL",
            name="Casual Leave",
            is_paid=True,
            annual_entitlement=Decimal("12.00"),
            accrual_mode="annual_upfront",
        )
        lt_sl = LeaveType(
            tenant_id=tenant.id,
            code="SL",
            name="Sick Leave",
            is_paid=True,
            annual_entitlement=Decimal("12.00"),
            accrual_mode="annual_upfront",
        )
        lt_el = LeaveType(
            tenant_id=tenant.id,
            code="EL",
            name="Earned / Privilege Leave",
            is_paid=True,
            annual_entitlement=Decimal("15.00"),
            accrual_mode="monthly_pro_rata",
            carry_forward_cap=Decimal("30.00"),
            encashable=True,
            sandwich_enabled=True,
        )
        session.add_all([lt_cl, lt_sl, lt_el])

        structure = SalaryStructure(
            tenant_id=tenant.id,
            legal_entity_id=entity.id,
            name="Standard India Salaried CTC",
            description="50% Basic, 20% HRA, 30% Special Allowance",
            components_formula_jsonb=list(DEFAULT_INDIA_SALARY_COMPONENTS),
            is_active=True,
        )
        session.add(structure)
        await session.flush()

        # 6 Demo Personas across the RBAC Matrix
        personas = [
            (
                "EMP-0001",
                "Vikram",
                "Mehta",
                "owner@acmeindia.in",
                "company_owner",
                DataScope.TENANT_ALL,
                dept_eng.id,
                desig_ceo.id,
                blr_branch.id,
                Decimal("3600000.00"),
                "ABCDE1111A",
            ),
            (
                "EMP-0002",
                "Neha",
                "Kapoor",
                "admin@acmeindia.in",
                "company_admin",
                DataScope.TENANT_ALL,
                dept_hr.id,
                desig_hr.id,
                blr_branch.id,
                Decimal("1800000.00"),
                "ABCDE2222B",
            ),
            (
                "EMP-0003",
                "Ananya",
                "Iyer",
                "hr@acmeindia.in",
                "hr_head",
                DataScope.TENANT_ALL,
                dept_hr.id,
                desig_hr.id,
                blr_branch.id,
                Decimal("2100000.00"),
                "ABCDE3333C",
            ),
            (
                "EMP-0004",
                "Rajesh",
                "Kulkarni",
                "payroll@acmeindia.in",
                "payroll_admin",
                DataScope.TENANT_ALL,
                dept_fin.id,
                desig_fin.id,
                mum_branch.id,
                Decimal("1650000.00"),
                "ABCDE4444D",
            ),
            (
                "EMP-0005",
                "Siddharth",
                "Rao",
                "manager@acmeindia.in",
                "reporting_manager",
                DataScope.SUB_TREE,
                dept_eng.id,
                desig_mgr.id,
                blr_branch.id,
                Decimal("2400000.00"),
                "ABCDE5555E",
            ),
            (
                "EMP-0006",
                "Priya",
                "Sharma",
                "employee@acmeindia.in",
                "employee",
                DataScope.SELF,
                dept_eng.id,
                desig_swe.id,
                blr_branch.id,
                Decimal("1500000.00"),
                "ABCDE6666F",
            ),
        ]

        created_emps: dict[str, Employee] = {}
        doj_default = date(2025, 4, 1)

        for idx, (
            emp_code,
            fname,
            lname,
            email,
            primary_role,
            scope,
            dept_id,
            desig_id,
            branch_id,
            annual_ctc,
            pan_val,
        ) in enumerate(personas, start=1):
            privileged = primary_role in {
                "company_owner",
                "company_admin",
                "hr_head",
                "payroll_admin",
            }
            ident = Identity(
                email=email,
                full_name=f"{fname} {lname}",
                password_hash=pw_hash,
                mfa_enabled=privileged,
                mfa_secret_enc=encrypt_secret(_demo_mfa_secret()) if privileged else None,
            )
            session.add(ident)
            await session.flush()

            member = TenantMembership(
                tenant_id=tenant.id,
                identity_id=ident.id,
                status="active",
                auth_version=1,
            )
            session.add(member)
            await session.flush()

            role_pairs = [(primary_role, scope)]
            if primary_role != "employee":
                role_pairs.append(("employee", DataScope.SELF))
            for rcode, rscope in role_pairs:
                session.add(
                    UserRoleAssignment(
                        tenant_id=tenant.id,
                        membership_id=member.id,
                        role_id=roles_by_code[rcode].id,
                        data_scope=rscope.value,
                    )
                )

            mgr_id: uuid.UUID | None = None
            if emp_code == "EMP-0005":
                mgr_id = created_emps["EMP-0001"].id
            elif emp_code == "EMP-0006":
                mgr_id = created_emps["EMP-0005"].id
            elif emp_code != "EMP-0001":
                mgr_id = created_emps["EMP-0001"].id

            emp = Employee(
                tenant_id=tenant.id,
                legal_entity_id=entity.id,
                membership_id=member.id,
                branch_id=branch_id,
                dept_id=dept_id,
                designation_id=desig_id,
                manager_id=mgr_id,
                pay_group_id=pay_group.id,
                emp_code=emp_code,
                first_name=fname,
                last_name=lname,
                work_email=email,
                phone=f"+91984500000{idx}",
                employment_type="full_time",
                status="active",
                doj=doj_default,
            )
            session.add(emp)
            await session.flush()
            created_emps[emp_code] = emp

            session.add(
                EmployeeSensitiveData(
                    tenant_id=tenant.id,
                    employee_id=emp.id,
                    pan_enc=encrypt_secret(pan_val),
                    aadhaar_last4=f"410{idx}",
                    uan=f"10090012340{idx}",
                    bank_account_enc=encrypt_secret(f"5010023498700{idx}"),
                    bank_ifsc="HDFC0001234",
                    bank_name="HDFC Bank",
                )
            )
            session.add(
                EmployeeJobHistory(
                    tenant_id=tenant.id,
                    employee_id=emp.id,
                    effective_from=doj_default,
                    effective_to=None,
                    branch_id=branch_id,
                    dept_id=dept_id,
                    designation_id=desig_id,
                    manager_id=mgr_id,
                    pay_group_id=pay_group.id,
                    change_reason="hiring",
                )
            )
            monthly_gross = (annual_ctc / Decimal("12")).quantize(Decimal("0.01"))
            basic = (monthly_gross * Decimal("0.50")).quantize(Decimal("0.01"))
            hra = (basic * Decimal("0.40")).quantize(Decimal("0.01"))
            spec = monthly_gross - basic - hra
            session.add(
                EmployeeCompHistory(
                    tenant_id=tenant.id,
                    employee_id=emp.id,
                    salary_structure_id=structure.id,
                    effective_from=doj_default,
                    effective_to=None,
                    annual_ctc=annual_ctc,
                    monthly_gross=monthly_gross,
                    components_jsonb={
                        "BASIC": str(basic),
                        "HRA": str(hra),
                        "SPECIAL_ALLOWANCE": str(spec),
                    },
                    revision_reason="initial_offer",
                    arrears_processed=True,
                )
            )

            for lt, days_ent in ((lt_cl, Decimal("12.00")), (lt_sl, Decimal("12.00")), (lt_el, Decimal("15.00"))):
                session.add(
                    LeaveBalance(
                        tenant_id=tenant.id,
                        employee_id=emp.id,
                        leave_type_id=lt.id,
                        leave_year=2026,
                        opening=days_ent,
                    )
                )
                session.add(
                    LeaveLedger(
                        tenant_id=tenant.id,
                        employee_id=emp.id,
                        leave_type_id=lt.id,
                        leave_year=2026,
                        idempotency_key=f"uat_seed:{emp.id}:{lt.code}:2026",
                        entry_type="accrual",
                        delta_days=days_ent,
                        reason="FY 2026 Opening UAT Entitlement",
                    )
                )

        # Company Policies & Welcome Announcement (powers ESS & AI HR Co-Pilot Q&A)
        session.add_all(
            [
                PolicyDocument(
                    tenant_id=tenant.id,
                    title="Annual, Casual & Sick Leave Policy",
                    category="leave",
                    version_label="v2.0",
                    content_or_s3_key=(
                        "Full-time employees receive 12 Casual Leaves (CL), 12 Sick Leaves (SL), "
                        "and 15 Earned Leaves (EL) per calendar year. Sick leave exceeding 2 "
                        "consecutive days requires a medical certificate. Earned Leave carries "
                        "forward up to 30 days and supports F&F encashment."
                    ),
                    requires_ack=True,
                    is_active=True,
                ),
                PolicyDocument(
                    tenant_id=tenant.id,
                    title="Hybrid Work & Expense Reimbursement SOP",
                    category="hr_policy",
                    version_label="v1.4",
                    content_or_s3_key=(
                        "Employees may work remotely up to 2 days per week with manager alignment. "
                        "Client travel, meals, and broadband claims must include valid GST/tax "
                        "receipts submitted within 15 days for Manager and Finance verification."
                    ),
                    requires_ack=True,
                    is_active=True,
                ),
                Announcement(
                    tenant_id=tenant.id,
                    title="Welcome to KaryaHR UAT Testing Environment!",
                    content=(
                        "Explore Attendance, Leave, India Payroll (Dry-Run & Live), Recruitment ATS, "
                        "Performance OKRs, AI HR Co-Pilot (Ctrl+J), and Tally/Zoho Finance Exports."
                    ),
                    is_pinned=True,
                ),
            ]
        )

        await _ensure_demo_consents(session, tenant.id)
        await session.commit()
        print("Successfully seeded KaryaHR UAT workspace 'acme-india' (6 demo accounts ready).")
    await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(seed_uat_workspace())
