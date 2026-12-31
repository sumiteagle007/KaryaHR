"""Employee Master, History, Sensitive Vault, Probation, and Bulk Import service layer."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.attendance.service import current_employee_shift, upsert_employee_shift_assignment
from src.core.database import TenantContext
from src.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from src.core.passwords import assert_new_password_policy
from src.core.redis import AuthVersionStore
from src.core.security import decrypt_secret, encrypt_secret, hash_password
from src.employees.bulk_import import parse_and_validate_employee_excel
from src.employees.hierarchy import (
    assert_reporting_manager,
    employee_role_codes,
    require_manager_edit_permission,
)
from src.employees.models import (
    Employee,
    EmployeeCompHistory,
    EmployeeContactNominee,
    EmployeeDocument,
    EmployeeJobHistory,
    EmployeeSensitiveData,
)
from src.employees.schemas import (
    BulkImportCommitRequest,
    BulkImportCommitResponse,
    BulkImportPreviewResponse,
    CompensationRevisionRequest,
    CompHistoryItem,
    ContactNomineeItem,
    DocumentItem,
    EmployeeAccessProvisionRequest,
    EmployeeAccessProvisionResponse,
    EmployeeCreateRequest,
    EmployeeDetailResponse,
    EmployeeListItem,
    EmployeeListResponse,
    EmployeeUpdateRequest,
    JobChangeRequest,
    JobHistoryItem,
    ProbationActionRequest,
    SensitiveInput,
)
from src.employees.validation import (
    FULL_EMPLOYEE_EDIT_FIELDS,
    FULL_EMPLOYEE_EDIT_ROLES,
    extract_aadhaar_last4,
    filter_employee_fields_by_permissions,
    normalize_emp_code,
    validate_non_overlapping_effective_date,
)
from src.identity.dependencies import (
    build_employee_target_context,
    load_actor_grants,
    load_actor_reporting_sets,
)
from src.identity.models import Identity, Role, TenantMembership, UserRoleAssignment
from src.identity.rbac import (
    DEFAULT_ROLE_TEMPLATES,
    DataScope,
    RoleGrantTuple,
    TargetResourceContext,
    assert_can_assign_workspace_roles,
    evaluate_tuple_permission,
)
from src.identity.service import write_audit_log
from src.org.models import (
    Branch,
    CostCenter,
    Department,
    Designation,
    EmployeeIdSeries,
    Grade,
    LegalEntity,
    PayGroup,
)


async def _resolve_default_entity_id(session: AsyncSession, tenant_id: uuid.UUID) -> uuid.UUID:
    entity = (
        await session.execute(
            select(LegalEntity).where(
                LegalEntity.tenant_id == tenant_id,
                LegalEntity.is_default.is_(True),
                LegalEntity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if entity is None:
        raise NotFoundError("Default legal entity not found.")
    return entity.id


async def _next_emp_code(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    legal_entity_id: uuid.UUID,
    employment_type: str,
) -> str:
    """Atomically increment employee_id_series using SELECT ... FOR UPDATE."""
    series = (
        await session.execute(
            select(EmployeeIdSeries)
            .where(
                EmployeeIdSeries.tenant_id == tenant_id,
                EmployeeIdSeries.legal_entity_id == legal_entity_id,
                EmployeeIdSeries.employment_type == employment_type,
                EmployeeIdSeries.deleted_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if series is None:
        prefix = "EMP-" if employment_type == "full_time" else f"{employment_type[:3].upper()}-"
        series = EmployeeIdSeries(
            tenant_id=tenant_id,
            legal_entity_id=legal_entity_id,
            employment_type=employment_type,
            prefix=prefix,
            next_number=1,
            padding_width=4,
        )
        session.add(series)
        await session.flush()

    seq = series.next_number
    series.next_number = seq + 1
    return f"{series.prefix}{str(seq).zfill(series.padding_width)}"


def _actor_sensitive_flags(grants: list) -> set[str]:
    flags: set[str] = set()
    for g in grants:
        flags.update(g.sensitive_flags)
    return flags


async def list_employees(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    search: str | None = None,
    branch_id: uuid.UUID | None = None,
    dept_id: uuid.UUID | None = None,
    emp_status: str | None = None,
    employment_type: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> EmployeeListResponse:
    grants = await load_actor_grants(session, ctx)

    stmt = select(Employee).where(
        Employee.tenant_id == ctx.tenant_id,
        Employee.deleted_at.is_(None),
    )
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Employee.first_name.ilike(term),
                Employee.last_name.ilike(term),
                Employee.emp_code.ilike(term),
                Employee.work_email.ilike(term),
            )
        )
    if branch_id is not None:
        stmt = stmt.where(Employee.branch_id == branch_id)
    if dept_id is not None:
        stmt = stmt.where(Employee.dept_id == dept_id)
    if emp_status:
        stmt = stmt.where(Employee.status == emp_status)
    if employment_type:
        stmt = stmt.where(Employee.employment_type == employment_type)

    tenant_wide = any(
        "emp.view" in g.permissions and g.data_scope == DataScope.TENANT_ALL for g in grants
    )
    dept_ids = {
        dept_id
        for g in grants
        if "emp.view" in g.permissions and g.data_scope == DataScope.DEPT
        for dept_id in g.scope_dept_ids
    }
    self_only = not tenant_wide and not dept_ids and all(
        g.data_scope == DataScope.SELF for g in grants if "emp.view" in g.permissions
    )
    if dept_ids and not tenant_wide:
        stmt = stmt.where(Employee.dept_id.in_(dept_ids))
    elif self_only:
        stmt = stmt.where(Employee.membership_id == ctx.membership_id)

    rows = (await session.execute(stmt.order_by(Employee.emp_code))).scalars().all()

    # Enforce RBAC tuple data scope across list results (including recursive reporting subtrees)
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)

    visible: list[Employee] = []
    for emp in rows:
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
            visible.append(emp)

    total = len(visible)
    start = (page - 1) * page_size
    paged = visible[start : start + page_size]

    return EmployeeListResponse(
        items=[
            EmployeeListItem(
                id=e.id,
                emp_code=e.emp_code,
                first_name=e.first_name,
                last_name=e.last_name,
                work_email=e.work_email,
                branch_id=e.branch_id,
                dept_id=e.dept_id,
                designation_id=e.designation_id,
                manager_id=e.manager_id,
                employment_type=e.employment_type,
                status=e.status,
                doj=e.doj,
            )
            for e in paged
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


async def create_employee(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: EmployeeCreateRequest,
    auth_store: AuthVersionStore | None = None,
    require_manager: bool = False,
) -> EmployeeDetailResponse:
    entity_id = payload.legal_entity_id or await _resolve_default_entity_id(session, ctx.tenant_id)
    grants = await load_actor_grants(session, ctx)
    create_target = TargetResourceContext(
        target_entity_id=entity_id,
        target_branch_id=payload.branch_id,
        target_dept_id=payload.dept_id,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.create",
        target=create_target,
    ):
        raise ForbiddenError("You do not have permission to create employees in this branch/department.")
    email_norm = payload.work_email.strip().lower()

    dup_email = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.work_email == email_norm,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if dup_email is not None:
        raise ConflictError(f"Employee with email '{email_norm}' already exists.", code="DUPLICATE_EMAIL")

    emp_code = (
        normalize_emp_code(payload.emp_code)
        if payload.emp_code and payload.emp_code.strip()
        else await _next_emp_code(
            session,
            tenant_id=ctx.tenant_id,
            legal_entity_id=entity_id,
            employment_type=payload.employment_type,
        )
    )

    dup_code = (
        await session.execute(
            select(Employee).where(
                Employee.tenant_id == ctx.tenant_id,
                Employee.emp_code == emp_code,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if dup_code is not None:
        raise ConflictError(f"Employee ID '{emp_code}' is already in use.", code="DUPLICATE_EMP_CODE")

    await assert_reporting_manager(
        session,
        tenant_id=ctx.tenant_id,
        employee_id=None,
        manager_id=payload.manager_id,
        role_codes=list(payload.role_codes),
        required=require_manager,
    )

    probation_end = payload.probation_end_date
    if payload.status == "probation" and probation_end is None:
        probation_end = payload.doj + timedelta(days=180)

    existing_membership_id = (
        await session.execute(
            select(TenantMembership.id)
            .join(Identity, Identity.id == TenantMembership.identity_id)
            .where(
                TenantMembership.tenant_id == ctx.tenant_id,
                func.lower(Identity.email) == email_norm,
                TenantMembership.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing_membership_id is not None:
        already_linked = (
            await session.execute(
                select(Employee.id)
                .where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.membership_id == existing_membership_id,
                    Employee.deleted_at.is_(None),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if already_linked is not None:
            existing_membership_id = None

    emp = Employee(
        tenant_id=ctx.tenant_id,
        legal_entity_id=entity_id,
        membership_id=existing_membership_id,
        branch_id=payload.branch_id,
        dept_id=payload.dept_id,
        designation_id=payload.designation_id,
        grade_id=payload.grade_id,
        manager_id=payload.manager_id,
        dotted_manager_id=payload.dotted_manager_id,
        cost_center_id=payload.cost_center_id,
        pay_group_id=payload.pay_group_id,
        emp_code=emp_code,
        first_name=payload.first_name.strip(),
        last_name=payload.last_name.strip(),
        work_email=email_norm,
        phone=payload.phone,
        dob=payload.dob,
        gender=payload.gender,
        employment_type=payload.employment_type,
        employee_category=payload.employee_category,
        status=payload.status,
        doj=payload.doj,
        probation_end_date=probation_end,
        contract_end_date=payload.contract_end_date,
        custom_fields_jsonb=payload.custom_fields,
        created_by=ctx.identity_id,
        updated_by=ctx.identity_id,
    )
    session.add(emp)
    await session.flush()

    if payload.shift_id is not None:
        await upsert_employee_shift_assignment(
            session,
            ctx,
            employee_id=emp.id,
            shift_id=payload.shift_id,
            effective_from=emp.doj,
        )

    if payload.sensitive is not None:
        s = payload.sensitive
        aadhaar_last4 = extract_aadhaar_last4(s.aadhaar)
        session.add(
            EmployeeSensitiveData(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                pan_enc=encrypt_secret(s.pan.strip().upper()) if s.pan else None,
                aadhaar_last4=aadhaar_last4,
                uan=s.uan,
                esic_no=s.esic_no,
                bank_account_enc=encrypt_secret(s.bank_account.strip()) if s.bank_account else None,
                bank_ifsc=s.bank_ifsc.strip().upper() if s.bank_ifsc else None,
                bank_name=s.bank_name,
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )

    session.add(
        EmployeeJobHistory(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            effective_from=emp.doj,
            effective_to=None,
            branch_id=emp.branch_id,
            dept_id=emp.dept_id,
            designation_id=emp.designation_id,
            grade_id=emp.grade_id,
            manager_id=emp.manager_id,
            pay_group_id=emp.pay_group_id,
            change_reason="hire",
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )

    monthly_gross = (payload.annual_ctc / Decimal("12")).quantize(Decimal("0.01"))
    session.add(
        EmployeeCompHistory(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            effective_from=emp.doj,
            effective_to=None,
            annual_ctc=payload.annual_ctc,
            monthly_gross=monthly_gross,
            components_jsonb={},
            revision_reason="initial_hire",
            arrears_processed=True,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="employee.created",
        entity_type="employee",
        entity_id=emp.id,
        after_jsonb={"emp_code": emp.emp_code, "doj": emp.doj.isoformat()},
        support_grant_id=ctx.support_grant_id,
    )

    if payload.provision_login:
        await provision_employee_access(
            session=session,
            ctx=ctx,
            employee_id=emp.id,
            payload=EmployeeAccessProvisionRequest(
                password=payload.initial_password,
                role_codes=payload.role_codes or ["employee"],
            ),
            auth_store=auth_store,
        )

    return await get_employee_detail(session=session, ctx=ctx, employee_id=emp.id)


async def provision_employee_access(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
    payload: EmployeeAccessProvisionRequest,
    auth_store: AuthVersionStore | None = None,
) -> EmployeeAccessProvisionResponse:
    """Provision or update workspace Identity, TenantMembership, and RBAC roles for an Employee (QA-BUG-001)."""
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = await load_actor_grants(session, ctx)
    non_self = [g for g in grants if g.data_scope != DataScope.SELF]
    if not any(("emp.create" in g.permissions or "roles.edit" in g.permissions) for g in non_self):
        raise ForbiddenError("You do not have permission to provision workspace login or roles.")

    actor_role_codes = {g.role_code for g in grants}
    actor_permissions = {p for g in grants for p in g.permissions}

    requested_codes = sorted({c.strip().lower() for c in payload.role_codes if c.strip()} | {"employee"})
    if "company_owner" in requested_codes:
        raise ForbiddenError(
            "Company Owner cannot be assigned as an additional workspace role.",
            code="OWNER_ROLE_ASSIGNMENT_BLOCKED",
        )
    roles = (
        await session.execute(
            select(Role).where(
                Role.tenant_id == ctx.tenant_id,
                Role.code.in_(requested_codes),
                Role.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    found_codes = {r.code for r in roles}
    if len(found_codes) != len(requested_codes):
        missing = sorted(set(requested_codes) - found_codes)
        raise ValidationError(f"Unknown role code(s): {', '.join(missing)}.")

    for role in roles:
        assert_can_assign_workspace_roles(
            actor_role_codes=actor_role_codes,
            actor_permissions=actor_permissions,
            target_role_code=role.code,
            target_permissions=set(role.permissions_jsonb or []),
            target_is_system_template=bool(role.is_system_template),
        )

    if emp.membership_id is not None:
        existing_roles = (
            await session.execute(
                select(Role)
                .join(
                    UserRoleAssignment,
                    (UserRoleAssignment.role_id == Role.id)
                    & (UserRoleAssignment.tenant_id == Role.tenant_id),
                )
                .where(
                    UserRoleAssignment.tenant_id == ctx.tenant_id,
                    UserRoleAssignment.membership_id == emp.membership_id,
                    UserRoleAssignment.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for role in existing_roles:
            if role.code in {"employee", "company_owner"}:
                continue
            if role.code not in requested_codes:
                assert_can_assign_workspace_roles(
                    actor_role_codes=actor_role_codes,
                    actor_permissions=actor_permissions,
                    target_role_code=role.code,
                    target_permissions=set(role.permissions_jsonb or []),
                    target_is_system_template=bool(role.is_system_template),
                )

    email_norm = emp.work_email.strip().lower()
    identity = (
        await session.execute(
            select(Identity).where(
                func.lower(Identity.email) == email_norm,
                Identity.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()

    if identity is None:
        if not payload.password:
            raise ValidationError(
                "An initial password (minimum 12 characters) is required when creating a new login account."
            )
        assert_new_password_policy(payload.password)
        identity = Identity(
            email=email_norm,
            full_name=f"{emp.first_name} {emp.last_name}".strip(),
            password_hash=hash_password(payload.password),
            status="active",
        )
        session.add(identity)
        await session.flush()
    else:
        if identity.is_platform_admin:
            raise ForbiddenError("Cannot modify platform administrator credentials.")
        if payload.password:
            assert_new_password_policy(payload.password)
            identity.password_hash = hash_password(payload.password)
            identity.status = "active"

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
    else:
        membership.status = "active"
        membership.deleted_at = None
        membership.auth_version += 1
        membership.updated_by = ctx.identity_id

    emp.membership_id = membership.id
    emp.updated_by = ctx.identity_id

    tpl_scope_map = {t.code: t.default_scope.value for t in DEFAULT_ROLE_TEMPLATES}
    existing_uras = {
        u.role_id: u
        for u in (
            await session.execute(
                select(UserRoleAssignment).where(
                    UserRoleAssignment.tenant_id == ctx.tenant_id,
                    UserRoleAssignment.membership_id == membership.id,
                )
            )
        ).scalars().all()
    }
    owner_role = (
        await session.execute(
            select(Role).where(
                Role.tenant_id == ctx.tenant_id,
                Role.code == "company_owner",
                Role.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    owner_assignment = existing_uras.get(owner_role.id) if owner_role is not None else None
    if (
        owner_role is not None
        and owner_assignment is not None
        and owner_assignment.deleted_at is None
        and owner_role.id not in {role.id for role in roles}
    ):
        # Linking an employee record must not strip the Company Owner account.
        roles = [*roles, owner_role]
        requested_codes = sorted({*requested_codes, "company_owner"})

    target_role_ids = {r.id for r in roles}
    now = datetime.now(UTC)

    for r_id, ura in existing_uras.items():
        if r_id not in target_role_ids and ura.deleted_at is None:
            ura.deleted_at = now
            ura.updated_by = ctx.identity_id

    for role in roles:
        if role.code == "employee":
            scope_val = DataScope.SELF.value
        elif payload.data_scope is not None:
            scope_val = payload.data_scope
        else:
            scope_val = tpl_scope_map.get(role.code, DataScope.SELF.value)

        scope_branches = [str(emp.branch_id)] if scope_val == DataScope.SCOPED.value else []
        scope_depts = (
            [str(emp.dept_id)]
            if scope_val in {DataScope.DEPT.value, DataScope.SCOPED.value}
            else []
        )

        existing_ura = existing_uras.get(role.id)
        if existing_ura is not None:
            existing_ura.deleted_at = None
            existing_ura.data_scope = scope_val
            existing_ura.scope_branch_ids = scope_branches
            existing_ura.scope_dept_ids = scope_depts
            existing_ura.updated_by = ctx.identity_id
        else:
            session.add(
                UserRoleAssignment(
                    tenant_id=ctx.tenant_id,
                    membership_id=membership.id,
                    role_id=role.id,
                    data_scope=scope_val,
                    scope_entity_ids=[str(emp.legal_entity_id)]
                    if scope_val == DataScope.SCOPED.value
                    else [],
                    scope_branch_ids=scope_branches,
                    scope_dept_ids=scope_depts,
                    created_by=ctx.identity_id,
                    updated_by=ctx.identity_id,
                )
            )

    await session.flush()
    if auth_store is not None:
        await auth_store.set_auth_version(ctx.tenant_id, identity.id, membership.auth_version)

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="employee.access_provisioned",
        entity_type="employee",
        entity_id=emp.id,
        after_jsonb={
            "membership_id": str(membership.id),
            "role_codes": requested_codes,
            "password_set": bool(payload.password),
        },
        support_grant_id=ctx.support_grant_id,
    )

    return EmployeeAccessProvisionResponse(
        employee_id=emp.id,
        membership_id=membership.id,
        email=email_norm,
        role_codes=requested_codes,
        login_provisioned=True,
    )


async def get_employee_detail(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
) -> EmployeeDetailResponse:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = await load_actor_grants(session, ctx)
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    is_self = emp.membership_id is not None and emp.membership_id == ctx.membership_id
    target = build_employee_target_context(
        target_membership_id=emp.membership_id,
        target_entity_id=emp.legal_entity_id,
        target_branch_id=emp.branch_id,
        target_dept_id=emp.dept_id,
        target_emp_id=emp.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.view",
        target=target,
    ):
        raise ForbiddenError("You do not have permission to view this employee.")

    sensitive = (
        await session.execute(
            select(EmployeeSensitiveData).where(
                EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                EmployeeSensitiveData.employee_id == emp.id,
            )
        )
    ).scalar_one_or_none()

    jobs = (
        await session.execute(
            select(EmployeeJobHistory)
            .where(
                EmployeeJobHistory.tenant_id == ctx.tenant_id,
                EmployeeJobHistory.employee_id == emp.id,
            )
            .order_by(EmployeeJobHistory.effective_from.desc())
        )
    ).scalars().all()

    comps = (
        await session.execute(
            select(EmployeeCompHistory)
            .where(
                EmployeeCompHistory.tenant_id == ctx.tenant_id,
                EmployeeCompHistory.employee_id == emp.id,
            )
            .order_by(EmployeeCompHistory.effective_from.desc())
        )
    ).scalars().all()

    docs = (
        await session.execute(
            select(EmployeeDocument)
            .where(
                EmployeeDocument.tenant_id == ctx.tenant_id,
                EmployeeDocument.employee_id == emp.id,
                EmployeeDocument.deleted_at.is_(None),
            )
            .order_by(EmployeeDocument.created_at.desc())
        )
    ).scalars().all()

    contacts = (
        await session.execute(
            select(EmployeeContactNominee)
            .where(
                EmployeeContactNominee.tenant_id == ctx.tenant_id,
                EmployeeContactNominee.employee_id == emp.id,
                EmployeeContactNominee.deleted_at.is_(None),
            )
            .order_by(EmployeeContactNominee.record_type, EmployeeContactNominee.name)
        )
    ).scalars().all()

    # Check sensitive flags ONLY from roles whose data_scope matches this target employee
    matching_flags: set[str] = set()
    for g in grants:
        if g.data_scope == DataScope.TENANT_ALL or (is_self and g.data_scope == DataScope.SELF):
            matching_flags.update(g.sensitive_flags)
        elif evaluate_tuple_permission(
            [g],
            actor_membership_id=ctx.membership_id,
            required_permission="emp.view",
            target=target,
        ):
            matching_flags.update(g.sensitive_flags)

    comp_items = [
        CompHistoryItem(
            id=c.id,
            effective_from=c.effective_from,
            effective_to=c.effective_to,
            annual_ctc=c.annual_ctc,
            monthly_gross=c.monthly_gross,
            components=dict(c.components_jsonb or {}),
            revision_reason=c.revision_reason,
            arrears_processed=c.arrears_processed,
        )
        for c in comps
    ]
    doc_items = [
        DocumentItem(
            id=d.id,
            doc_type=d.doc_type,
            sensitivity_class=d.sensitivity_class,
            file_name=d.file_name,
            scan_status=d.scan_status,
            verification_status=d.verification_status,
            expiry_date=d.expiry_date,
        )
        for d in docs
    ]

    raw_pan = decrypt_secret(sensitive.pan_enc) if sensitive and sensitive.pan_enc else None
    raw_bank = (
        decrypt_secret(sensitive.bank_account_enc) if sensitive and sensitive.bank_account_enc else None
    )

    sens_out, filtered_comp, filtered_docs = filter_employee_fields_by_permissions(
        actor_sensitive_flags=matching_flags,
        is_self=is_self,
        raw_pan=raw_pan,
        aadhaar_last4=sensitive.aadhaar_last4 if sensitive else None,
        uan=sensitive.uan if sensitive else None,
        esic_no=sensitive.esic_no if sensitive else None,
        raw_bank_account=raw_bank,
        bank_ifsc=sensitive.bank_ifsc if sensitive else None,
        bank_name=sensitive.bank_name if sensitive else None,
        comp_history=comp_items,
        documents=doc_items,
    )

    assigned_roles = await employee_role_codes(
        session, tenant_id=ctx.tenant_id, membership_id=emp.membership_id
    )
    assigned_roles.sort()
    manager_name: str | None = None
    manager_status: str | None = None
    manager_needs_reassignment = False
    if emp.manager_id is not None:
        manager = (
            await session.execute(
                select(Employee).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.id == emp.manager_id,
                    Employee.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if manager is None or manager.status == "exited":
            manager_needs_reassignment = True
            manager_status = manager.status if manager is not None else "missing"
            if manager is not None:
                manager_name = f"{manager.first_name} {manager.last_name}".strip()
        else:
            manager_name = f"{manager.first_name} {manager.last_name}".strip()
            manager_status = manager.status

    shift_id, shift_name = await current_employee_shift(
        session, tenant_id=ctx.tenant_id, employee=emp, on_date=date.today()
    )

    return EmployeeDetailResponse(
        id=emp.id,
        legal_entity_id=emp.legal_entity_id,
        emp_code=emp.emp_code,
        first_name=emp.first_name,
        last_name=emp.last_name,
        work_email=emp.work_email,
        phone=emp.phone,
        dob=emp.dob,
        gender=emp.gender,
        branch_id=emp.branch_id,
        dept_id=emp.dept_id,
        designation_id=emp.designation_id,
        grade_id=emp.grade_id,
        manager_id=emp.manager_id,
        manager_name=manager_name,
        manager_status=manager_status,
        manager_needs_reassignment=manager_needs_reassignment,
        shift_id=shift_id,
        shift_name=shift_name,
        dotted_manager_id=emp.dotted_manager_id,
        cost_center_id=emp.cost_center_id,
        pay_group_id=emp.pay_group_id,
        employment_type=emp.employment_type,
        employee_category=emp.employee_category,
        status=emp.status,
        doj=emp.doj,
        probation_end_date=emp.probation_end_date,
        contract_end_date=emp.contract_end_date,
        custom_fields=dict(emp.custom_fields_jsonb or {}),
        sensitive_data=sens_out,
        contacts=[
            ContactNomineeItem(
                id=row.id,
                record_type=row.record_type,
                name=row.name,
                relation=row.relation,
                phone=row.phone,
                nomination_pct=row.nomination_pct,
            )
            for row in contacts
        ],
        membership_id=emp.membership_id,
        assigned_roles=assigned_roles,
        job_history=[
            JobHistoryItem(
                id=j.id,
                effective_from=j.effective_from,
                effective_to=j.effective_to,
                branch_id=j.branch_id,
                dept_id=j.dept_id,
                designation_id=j.designation_id,
                grade_id=j.grade_id,
                manager_id=j.manager_id,
                pay_group_id=j.pay_group_id,
                change_reason=j.change_reason,
            )
            for j in jobs
        ],
        compensation_history=filtered_comp,
        documents=filtered_docs,
    )


async def update_employee(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
    payload: EmployeeUpdateRequest,
) -> EmployeeDetailResponse:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = await load_actor_grants(session, ctx)
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    edit_target = build_employee_target_context(
        target_membership_id=emp.membership_id,
        target_entity_id=emp.legal_entity_id,
        target_branch_id=emp.branch_id,
        target_dept_id=emp.dept_id,
        target_emp_id=emp.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.edit",
        target=edit_target,
    ):
        raise ForbiddenError("You do not have permission to edit this employee.")
    has_non_self_edit = any(
        "emp.edit" in g.permissions and g.data_scope != DataScope.SELF for g in grants
    )
    if not has_non_self_edit and (
        "manager_id" in payload.model_fields_set or payload.dotted_manager_id is not None
    ):
        raise ForbiddenError("Self-service profile updates cannot change reporting hierarchy.")

    full_edit_fields = payload.model_fields_set & FULL_EMPLOYEE_EDIT_FIELDS
    can_full_edit = any(grant.role_code in FULL_EMPLOYEE_EDIT_ROLES for grant in grants)
    if full_edit_fields and not can_full_edit:
        raise ForbiddenError(
            "Only HR Executive, HR Head, or Company Owner can edit all employee details.",
            code="FULL_EMPLOYEE_EDIT_FORBIDDEN",
        )

    original_placement = (
        emp.branch_id,
        emp.dept_id,
        emp.designation_id,
        emp.grade_id,
        emp.manager_id,
        emp.pay_group_id,
    )

    if "manager_id" in payload.model_fields_set:
        await require_manager_edit_permission(session, ctx)
        role_codes = await employee_role_codes(
            session, tenant_id=ctx.tenant_id, membership_id=emp.membership_id
        )
        await assert_reporting_manager(
            session,
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            manager_id=payload.manager_id,
            role_codes=role_codes or ["employee"],
            required=False,
        )
        emp.manager_id = payload.manager_id

    if payload.emp_code is not None:
        if not has_non_self_edit:
            raise ForbiddenError("Only HR, Admin, or Owner can change an employee code.")
        next_code = normalize_emp_code(payload.emp_code)
        if next_code != emp.emp_code:
            dup_code = (
                await session.execute(
                    select(Employee).where(
                        Employee.tenant_id == ctx.tenant_id,
                        Employee.emp_code == next_code,
                        Employee.id != emp.id,
                        Employee.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if dup_code is not None:
                raise ConflictError(
                    f"Employee ID '{next_code}' is already in use.",
                    code="DUPLICATE_EMP_CODE",
                )
            emp.emp_code = next_code

    editable_fields = (
        "first_name",
        "last_name",
        "phone",
        "dotted_manager_id",
        "employee_category",
        "contract_end_date",
    )
    for field in editable_fields:
        if can_full_edit and field in payload.model_fields_set:
            setattr(emp, field, getattr(payload, field))
            continue
        val = getattr(payload, field)
        if val is not None:
            setattr(emp, field, val)
    if payload.custom_fields is not None:
        emp.custom_fields_jsonb = payload.custom_fields

    if can_full_edit and full_edit_fields:
        await _apply_full_employee_details(
            session=session,
            ctx=ctx,
            emp=emp,
            payload=payload,
            grants=grants,
            original_placement=original_placement,
        )

    if "shift_id" in payload.model_fields_set and payload.shift_id is not None:
        if not has_non_self_edit:
            raise ForbiddenError("Only HR, Admin, or Owner can change an employee shift.")
        await upsert_employee_shift_assignment(
            session,
            ctx,
            employee_id=emp.id,
            shift_id=payload.shift_id,
            effective_from=payload.shift_effective_from or date.today(),
        )

    emp.updated_by = ctx.identity_id
    return await get_employee_detail(session=session, ctx=ctx, employee_id=emp.id)


async def _require_tenant_row(
    session: AsyncSession,
    model: type[LegalEntity]
    | type[Branch]
    | type[Department]
    | type[Designation]
    | type[Grade]
    | type[CostCenter]
    | type[PayGroup],
    *,
    tenant_id: uuid.UUID,
    row_id: uuid.UUID,
    label: str,
) -> LegalEntity | Branch | Department | Designation | Grade | CostCenter | PayGroup:
    row = (
        await session.execute(
            select(model).where(
                model.id == row_id,
                model.tenant_id == tenant_id,
                model.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"{label} was not found.")
    return cast(
        LegalEntity | Branch | Department | Designation | Grade | CostCenter | PayGroup,
        row,
    )


async def _apply_full_employee_details(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    emp: Employee,
    payload: EmployeeUpdateRequest,
    grants: list[RoleGrantTuple],
    original_placement: tuple[
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
        uuid.UUID | None,
        uuid.UUID | None,
        uuid.UUID | None,
    ],
) -> None:
    fields = payload.model_fields_set

    if "work_email" in fields and payload.work_email is not None:
        email_norm = str(payload.work_email).strip().lower()
        dup_email = (
            await session.execute(
                select(Employee).where(
                    Employee.tenant_id == ctx.tenant_id,
                    Employee.work_email == email_norm,
                    Employee.id != emp.id,
                    Employee.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if dup_email is not None:
            raise ConflictError(
                f"Employee with email '{email_norm}' already exists.",
                code="DUPLICATE_EMAIL",
            )
        emp.work_email = email_norm
        if emp.membership_id is not None:
            membership = (
                await session.execute(
                    select(TenantMembership).where(
                        TenantMembership.tenant_id == ctx.tenant_id,
                        TenantMembership.id == emp.membership_id,
                        TenantMembership.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if membership is not None:
                identity = (
                    await session.execute(select(Identity).where(Identity.id == membership.identity_id))
                ).scalar_one_or_none()
                if identity is not None and identity.email.lower() != email_norm:
                    clash = (
                        await session.execute(
                            select(Identity).where(
                                func.lower(Identity.email) == email_norm,
                                Identity.id != identity.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if clash is not None:
                        raise ConflictError(
                            f"Login email '{email_norm}' is already in use.",
                            code="DUPLICATE_EMAIL",
                        )
                    identity.email = email_norm

    for field in ("dob", "gender", "employment_type", "status", "doj", "probation_end_date"):
        if field in fields:
            setattr(emp, field, getattr(payload, field))

    if "legal_entity_id" in fields and payload.legal_entity_id is not None:
        await _require_tenant_row(
            session,
            LegalEntity,
            tenant_id=ctx.tenant_id,
            row_id=payload.legal_entity_id,
            label="Legal entity",
        )
        emp.legal_entity_id = payload.legal_entity_id
    if "branch_id" in fields and payload.branch_id is not None:
        branch = await _require_tenant_row(
            session, Branch, tenant_id=ctx.tenant_id, row_id=payload.branch_id, label="Branch"
        )
        if not isinstance(branch, Branch) or branch.legal_entity_id != emp.legal_entity_id:
            raise ValidationError("Branch must belong to the employee's legal entity.")
        emp.branch_id = payload.branch_id
    if "dept_id" in fields and payload.dept_id is not None:
        dept = await _require_tenant_row(
            session, Department, tenant_id=ctx.tenant_id, row_id=payload.dept_id, label="Department"
        )
        if not isinstance(dept, Department) or dept.legal_entity_id != emp.legal_entity_id:
            raise ValidationError("Department must belong to the employee's legal entity.")
        emp.dept_id = payload.dept_id
    if "designation_id" in fields and payload.designation_id is not None:
        await _require_tenant_row(
            session,
            Designation,
            tenant_id=ctx.tenant_id,
            row_id=payload.designation_id,
            label="Designation",
        )
        emp.designation_id = payload.designation_id
    if "grade_id" in fields:
        if payload.grade_id is not None:
            grade = await _require_tenant_row(
                session, Grade, tenant_id=ctx.tenant_id, row_id=payload.grade_id, label="Grade"
            )
            if not isinstance(grade, Grade) or grade.legal_entity_id != emp.legal_entity_id:
                raise ValidationError("Grade must belong to the employee's legal entity.")
        emp.grade_id = payload.grade_id
    if "cost_center_id" in fields:
        if payload.cost_center_id is not None:
            cost_center = await _require_tenant_row(
                session,
                CostCenter,
                tenant_id=ctx.tenant_id,
                row_id=payload.cost_center_id,
                label="Cost center",
            )
            if not isinstance(cost_center, CostCenter) or cost_center.legal_entity_id != emp.legal_entity_id:
                raise ValidationError("Cost center must belong to the employee's legal entity.")
        emp.cost_center_id = payload.cost_center_id
    if "pay_group_id" in fields:
        if payload.pay_group_id is not None:
            pay_group = await _require_tenant_row(
                session,
                PayGroup,
                tenant_id=ctx.tenant_id,
                row_id=payload.pay_group_id,
                label="Pay group",
            )
            if not isinstance(pay_group, PayGroup) or pay_group.legal_entity_id != emp.legal_entity_id:
                raise ValidationError("Pay group must belong to the employee's legal entity.")
        emp.pay_group_id = payload.pay_group_id

    next_placement = (
        emp.branch_id,
        emp.dept_id,
        emp.designation_id,
        emp.grade_id,
        emp.manager_id,
        emp.pay_group_id,
    )
    if next_placement != original_placement:
        effective_from = payload.job_effective_from or date.today()
        existing = (
            await session.execute(
                select(EmployeeJobHistory).where(
                    EmployeeJobHistory.tenant_id == ctx.tenant_id,
                    EmployeeJobHistory.employee_id == emp.id,
                )
            )
        ).scalars().all()
        prior_close_date = validate_non_overlapping_effective_date(
            [(j.effective_from, j.effective_to) for j in existing],
            effective_from,
        )
        for job in existing:
            if job.effective_to is None:
                job.effective_to = prior_close_date
                job.updated_by = ctx.identity_id
        session.add(
            EmployeeJobHistory(
                tenant_id=ctx.tenant_id,
                employee_id=emp.id,
                effective_from=effective_from,
                effective_to=None,
                branch_id=emp.branch_id,
                dept_id=emp.dept_id,
                designation_id=emp.designation_id,
                grade_id=emp.grade_id,
                manager_id=emp.manager_id,
                pay_group_id=emp.pay_group_id,
                change_reason=payload.job_change_reason or "transfer",
                created_by=ctx.identity_id,
                updated_by=ctx.identity_id,
            )
        )

    if "sensitive" in fields and payload.sensitive is not None:
        await _apply_sensitive_update(
            session=session,
            ctx=ctx,
            emp=emp,
            payload=payload.sensitive,
            grants=grants,
        )

    if "contacts" in fields and payload.contacts is not None:
        await _replace_employee_contacts(
            session=session,
            ctx=ctx,
            emp=emp,
            contacts=payload.contacts,
        )


async def _apply_sensitive_update(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    emp: Employee,
    payload: SensitiveInput,
    grants: list[RoleGrantTuple],
) -> None:
    flags: set[str] = set()
    for grant in grants:
        if grant.role_code in FULL_EMPLOYEE_EDIT_ROLES:
            flags.update(grant.sensitive_flags)
    can_edit_stat = "emp.statutory_ids.view" in flags
    can_edit_bank = "emp.bank.view" in flags
    sent = payload.model_fields_set
    statutory_fields = {"pan", "aadhaar", "uan", "esic_no"}
    bank_fields = {"bank_account", "bank_ifsc", "bank_name"}
    if sent & statutory_fields and not can_edit_stat:
        raise ForbiddenError("You do not have permission to edit statutory IDs.")
    if sent & bank_fields and not can_edit_bank:
        raise ForbiddenError("You do not have permission to edit bank details.")

    row = (
        await session.execute(
            select(EmployeeSensitiveData).where(
                EmployeeSensitiveData.tenant_id == ctx.tenant_id,
                EmployeeSensitiveData.employee_id == emp.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = EmployeeSensitiveData(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(row)

    if "pan" in sent:
        row.pan_enc = encrypt_secret(payload.pan.strip().upper()) if payload.pan else None
    if "aadhaar" in sent:
        row.aadhaar_last4 = extract_aadhaar_last4(payload.aadhaar)
    if "uan" in sent:
        row.uan = payload.uan.strip() if payload.uan else None
    if "esic_no" in sent:
        row.esic_no = payload.esic_no.strip() if payload.esic_no else None
    if "bank_account" in sent:
        row.bank_account_enc = encrypt_secret(payload.bank_account.strip()) if payload.bank_account else None
    if "bank_ifsc" in sent:
        row.bank_ifsc = payload.bank_ifsc.strip().upper() if payload.bank_ifsc else None
    if "bank_name" in sent:
        row.bank_name = payload.bank_name.strip() if payload.bank_name else None
    row.updated_by = ctx.identity_id


async def _replace_employee_contacts(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    emp: Employee,
    contacts: list,
) -> None:
    existing = (
        await session.execute(
            select(EmployeeContactNominee).where(
                EmployeeContactNominee.tenant_id == ctx.tenant_id,
                EmployeeContactNominee.employee_id == emp.id,
                EmployeeContactNominee.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    existing_by_id = {row.id: row for row in existing}
    keep_ids: set[uuid.UUID] = set()
    for item in contacts:
        if item.id is not None and item.id in existing_by_id:
            row = existing_by_id[item.id]
            row.record_type = item.record_type
            row.name = item.name.strip()
            row.relation = item.relation.strip()
            row.phone = item.phone.strip() if item.phone else None
            row.nomination_pct = item.nomination_pct
            row.updated_by = ctx.identity_id
            keep_ids.add(row.id)
            continue
        created = EmployeeContactNominee(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            record_type=item.record_type,
            name=item.name.strip(),
            relation=item.relation.strip(),
            phone=item.phone.strip() if item.phone else None,
            nomination_pct=item.nomination_pct,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
        session.add(created)
        await session.flush()
        keep_ids.add(created.id)
    now = datetime.now(UTC)
    for row in existing:
        if row.id not in keep_ids:
            row.deleted_at = now
            row.updated_by = ctx.identity_id


async def apply_job_change(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
    payload: JobChangeRequest,
) -> EmployeeDetailResponse:
    """Close open job history record, insert new effective-dated record, and atomically sync Employee."""
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = [g for g in await load_actor_grants(session, ctx) if g.data_scope != DataScope.SELF]
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    edit_target = build_employee_target_context(
        target_membership_id=emp.membership_id,
        target_entity_id=emp.legal_entity_id,
        target_branch_id=emp.branch_id,
        target_dept_id=emp.dept_id,
        target_emp_id=emp.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.edit",
        target=edit_target,
    ):
        raise ForbiddenError("You do not have HR permission to apply job transfers for this employee.")

    if payload.manager_id is not None:
        await require_manager_edit_permission(session, ctx)
        role_codes = await employee_role_codes(
            session, tenant_id=ctx.tenant_id, membership_id=emp.membership_id
        )
        await assert_reporting_manager(
            session,
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            manager_id=payload.manager_id,
            role_codes=role_codes or ["employee"],
            required=False,
        )

    existing = (
        await session.execute(
            select(EmployeeJobHistory).where(
                EmployeeJobHistory.tenant_id == ctx.tenant_id,
                EmployeeJobHistory.employee_id == emp.id,
            )
        )
    ).scalars().all()
    prior_close_date = validate_non_overlapping_effective_date(
        [(j.effective_from, j.effective_to) for j in existing],
        payload.effective_from,
    )
    for j in existing:
        if j.effective_to is None:
            j.effective_to = prior_close_date
            j.updated_by = ctx.identity_id

    session.add(
        EmployeeJobHistory(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            effective_from=payload.effective_from,
            effective_to=None,
            branch_id=payload.branch_id,
            dept_id=payload.dept_id,
            designation_id=payload.designation_id,
            grade_id=payload.grade_id,
            manager_id=payload.manager_id,
            pay_group_id=payload.pay_group_id,
            change_reason=payload.change_reason,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )

    # Atomic sync with Employee current snapshot (BUG-005)
    emp.branch_id = payload.branch_id
    emp.dept_id = payload.dept_id
    emp.designation_id = payload.designation_id
    emp.grade_id = payload.grade_id
    emp.manager_id = payload.manager_id
    emp.pay_group_id = payload.pay_group_id
    emp.updated_by = ctx.identity_id

    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="employee.job_changed",
        entity_type="employee",
        entity_id=emp.id,
        after_jsonb={"change_reason": payload.change_reason, "effective_from": payload.effective_from.isoformat()},
        support_grant_id=ctx.support_grant_id,
    )
    return await get_employee_detail(session=session, ctx=ctx, employee_id=emp.id)


async def apply_compensation_revision(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
    payload: CompensationRevisionRequest,
) -> EmployeeDetailResponse:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = [g for g in await load_actor_grants(session, ctx) if g.data_scope != DataScope.SELF]
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    edit_target = build_employee_target_context(
        target_membership_id=emp.membership_id,
        target_entity_id=emp.legal_entity_id,
        target_branch_id=emp.branch_id,
        target_dept_id=emp.dept_id,
        target_emp_id=emp.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.compensation.create",
        target=edit_target,
        required_sensitive_flag="emp.compensation.view",
    ):
        raise ForbiddenError("You do not have permission to revise compensation for this employee.")

    existing = (
        await session.execute(
            select(EmployeeCompHistory).where(
                EmployeeCompHistory.tenant_id == ctx.tenant_id,
                EmployeeCompHistory.employee_id == emp.id,
            )
        )
    ).scalars().all()
    prior_close_date = validate_non_overlapping_effective_date(
        [(c.effective_from, c.effective_to) for c in existing],
        payload.effective_from,
    )
    for c in existing:
        if c.effective_to is None:
            c.effective_to = prior_close_date
            c.updated_by = ctx.identity_id

    monthly_gross = (
        payload.monthly_gross
        if payload.monthly_gross is not None
        else (payload.annual_ctc / Decimal("12")).quantize(Decimal("0.01"))
    )
    is_backdated = payload.effective_from < date.today().replace(day=1)

    session.add(
        EmployeeCompHistory(
            tenant_id=ctx.tenant_id,
            employee_id=emp.id,
            effective_from=payload.effective_from,
            effective_to=None,
            annual_ctc=payload.annual_ctc,
            monthly_gross=monthly_gross,
            components_jsonb={k: str(v) for k, v in payload.components.items()},
            revision_reason=payload.revision_reason,
            arrears_processed=not is_backdated,
            created_by=ctx.identity_id,
            updated_by=ctx.identity_id,
        )
    )
    await write_audit_log(
        session=session,
        tenant_id=ctx.tenant_id,
        actor_identity_id=ctx.identity_id,
        action="employee.compensation_revised",
        entity_type="employee",
        entity_id=emp.id,
        after_jsonb={"effective_from": payload.effective_from.isoformat(), "is_backdated": is_backdated},
        support_grant_id=ctx.support_grant_id,
    )
    return await get_employee_detail(session=session, ctx=ctx, employee_id=emp.id)


async def process_probation_action(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    employee_id: uuid.UUID,
    payload: ProbationActionRequest,
) -> EmployeeDetailResponse:
    emp = (
        await session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.tenant_id == ctx.tenant_id,
                Employee.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if emp is None:
        raise NotFoundError("Employee not found.")

    grants = [g for g in await load_actor_grants(session, ctx) if g.data_scope != DataScope.SELF]
    _actor_emp_id, direct_ids, subtree_ids = await load_actor_reporting_sets(session, ctx)
    edit_target = build_employee_target_context(
        target_membership_id=emp.membership_id,
        target_entity_id=emp.legal_entity_id,
        target_branch_id=emp.branch_id,
        target_dept_id=emp.dept_id,
        target_emp_id=emp.id,
        direct_report_ids=direct_ids,
        subtree_ids=subtree_ids,
    )
    if not evaluate_tuple_permission(
        grants,
        actor_membership_id=ctx.membership_id,
        required_permission="emp.edit",
        target=edit_target,
    ):
        raise ForbiddenError("You do not have HR permission to confirm or extend probation.")

    if payload.action == "confirm":
        emp.status = "active"
    else:
        if payload.new_probation_end_date is None:
            raise ConflictError("Provide new_probation_end_date when extending probation.")
        emp.probation_end_date = payload.new_probation_end_date
    emp.updated_by = ctx.identity_id
    return await get_employee_detail(session=session, ctx=ctx, employee_id=emp.id)


async def preview_bulk_import(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    file_bytes: bytes,
) -> BulkImportPreviewResponse:
    emp_codes = set(
        (
            await session.execute(
                select(Employee.emp_code).where(
                    Employee.tenant_id == ctx.tenant_id, Employee.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    )
    emails = set(
        (
            await session.execute(
                select(func.lower(Employee.work_email)).where(
                    Employee.tenant_id == ctx.tenant_id, Employee.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    )
    branches = set(
        (
            await session.execute(
                select(Branch.name).where(Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None))
            )
        ).scalars().all()
    )
    depts = set(
        (
            await session.execute(
                select(Department.name).where(
                    Department.tenant_id == ctx.tenant_id, Department.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    )
    desigs = set(
        (
            await session.execute(
                select(Designation.name).where(
                    Designation.tenant_id == ctx.tenant_id, Designation.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    )

    return parse_and_validate_employee_excel(
        file_bytes,
        existing_emp_codes=emp_codes,
        existing_emails=emails,
        valid_branches=branches,
        valid_departments=depts,
        valid_designations=desigs,
    )


async def commit_bulk_import(
    *,
    session: AsyncSession,
    ctx: TenantContext,
    payload: BulkImportCommitRequest,
) -> BulkImportCommitResponse:
    branch_map = {
        b.name: b.id
        for b in (
            await session.execute(
                select(Branch).where(Branch.tenant_id == ctx.tenant_id, Branch.deleted_at.is_(None))
            )
        ).scalars().all()
    }
    dept_map = {
        d.name: d.id
        for d in (
            await session.execute(
                select(Department).where(
                    Department.tenant_id == ctx.tenant_id, Department.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    }
    desig_map = {
        ds.name: ds.id
        for ds in (
            await session.execute(
                select(Designation).where(
                    Designation.tenant_id == ctx.tenant_id, Designation.deleted_at.is_(None)
                )
            )
        ).scalars().all()
    }

    imported_codes: list[str] = []
    for row in payload.rows:
        from src.employees.schemas import SensitiveInput

        detail = await create_employee(
            session=session,
            ctx=ctx,
            require_manager=False,
            payload=EmployeeCreateRequest(
                branch_id=branch_map[row.branch_name],
                dept_id=dept_map[row.department_name],
                designation_id=desig_map[row.designation_name],
                emp_code=row.emp_code,
                first_name=row.first_name,
                last_name=row.last_name,
                work_email=row.work_email,
                doj=row.doj,
                employment_type=row.employment_type,  # type: ignore[arg-type]
                annual_ctc=row.annual_ctc,
                sensitive=SensitiveInput(
                    pan=row.pan,
                    bank_account=row.bank_account,
                    bank_ifsc=row.bank_ifsc,
                )
                if (row.pan or row.bank_account or row.bank_ifsc)
                else None,
            ),
        )
        imported_codes.append(detail.emp_code)

    return BulkImportCommitResponse(imported_count=len(imported_codes), emp_codes=imported_codes)
