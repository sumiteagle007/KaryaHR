"""Employee Management & Bulk Excel Import HTTP router (/api/v1/employees/*)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.database import TenantContext
from src.core.exceptions import ValidationError
from src.core.redis import AuthVersionStore, get_auth_store
from src.employees.bulk_import import generate_employee_import_template
from src.employees.hierarchy import build_org_chart, list_employee_picker
from src.employees.schemas import (
    BulkImportCommitRequest,
    BulkImportCommitResponse,
    BulkImportPreviewResponse,
    CompensationRevisionRequest,
    EmployeeAccessProvisionRequest,
    EmployeeAccessProvisionResponse,
    EmployeeCreateRequest,
    EmployeeDetailResponse,
    EmployeeListResponse,
    EmployeePickerItem,
    EmployeeUpdateRequest,
    JobChangeRequest,
    OrgChartNode,
    ProbationActionRequest,
)
from src.employees.service import (
    apply_compensation_revision,
    apply_job_change,
    commit_bulk_import,
    create_employee,
    get_employee_detail,
    list_employees,
    preview_bulk_import,
    process_probation_action,
    provision_employee_access,
    update_employee,
)
from src.identity.dependencies import get_tenant_db, require_any_permission, require_permission

router = APIRouter(prefix="/employees", tags=["Employee Management"])


@router.get("", response_model=EmployeeListResponse)
async def get_employees(
    search: str | None = None,
    branch_id: uuid.UUID | None = None,
    dept_id: uuid.UUID | None = None,
    status: str | None = None,
    employment_type: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeListResponse:
    return await list_employees(
        session=session,
        ctx=ctx,
        search=search,
        branch_id=branch_id,
        dept_id=dept_id,
        emp_status=status,
        employment_type=employment_type,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=EmployeeDetailResponse, status_code=201)
async def post_employee(
    payload: EmployeeCreateRequest,
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> EmployeeDetailResponse:
    return await create_employee(session=session, ctx=ctx, payload=payload, auth_store=auth_store)


@router.get("/import/template")
async def download_import_template(
    ctx: TenantContext = Depends(require_permission("emp.create")),
) -> Response:
    _ = ctx
    content = generate_employee_import_template()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="karyahr_employee_import_template.xlsx"'},
    )


@router.post("/import/preview", response_model=BulkImportPreviewResponse)
async def post_import_preview(
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BulkImportPreviewResponse:
    file_bytes = await file.read()
    if len(file_bytes) > 2_000_000:
        raise ValidationError("Employee import files must be 2 MB or smaller.", code="IMPORT_TOO_LARGE")
    return await preview_bulk_import(session=session, ctx=ctx, file_bytes=file_bytes)


@router.post("/import/commit", response_model=BulkImportCommitResponse, status_code=201)
async def post_import_commit(
    payload: BulkImportCommitRequest,
    ctx: TenantContext = Depends(require_permission("emp.create")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> BulkImportCommitResponse:
    return await commit_bulk_import(session=session, ctx=ctx, payload=payload)


@router.get("/picker", response_model=list[EmployeePickerItem])
async def get_employee_picker(
    active_only: bool = True,
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[EmployeePickerItem]:
    return await list_employee_picker(session, ctx, active_only=active_only)


@router.get("/org-chart", response_model=list[OrgChartNode])
async def get_org_chart(
    ctx: TenantContext = Depends(require_permission("org.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> list[OrgChartNode]:
    return await build_org_chart(session, ctx)


@router.get("/{employee_id}", response_model=EmployeeDetailResponse)
async def get_employee(
    employee_id: uuid.UUID,
    ctx: TenantContext = Depends(require_permission("emp.view")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeDetailResponse:
    return await get_employee_detail(session=session, ctx=ctx, employee_id=employee_id)


@router.patch("/{employee_id}", response_model=EmployeeDetailResponse)
async def patch_employee(
    employee_id: uuid.UUID,
    payload: EmployeeUpdateRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeDetailResponse:
    return await update_employee(session=session, ctx=ctx, employee_id=employee_id, payload=payload)


@router.post("/{employee_id}/job-changes", response_model=EmployeeDetailResponse, status_code=201)
async def post_job_change(
    employee_id: uuid.UUID,
    payload: JobChangeRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeDetailResponse:
    return await apply_job_change(session=session, ctx=ctx, employee_id=employee_id, payload=payload)


@router.post("/{employee_id}/compensation-revisions", response_model=EmployeeDetailResponse, status_code=201)
async def post_compensation_revision(
    employee_id: uuid.UUID,
    payload: CompensationRevisionRequest,
    ctx: TenantContext = Depends(
        require_permission("emp.compensation.create", sensitive_flag="emp.compensation.view")
    ),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeDetailResponse:
    return await apply_compensation_revision(
        session=session, ctx=ctx, employee_id=employee_id, payload=payload
    )


@router.post("/{employee_id}/probation", response_model=EmployeeDetailResponse)
async def post_probation_action(
    employee_id: uuid.UUID,
    payload: ProbationActionRequest,
    ctx: TenantContext = Depends(require_permission("emp.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
) -> EmployeeDetailResponse:
    return await process_probation_action(
        session=session, ctx=ctx, employee_id=employee_id, payload=payload
    )


@router.post("/{employee_id}/provision-access", response_model=EmployeeAccessProvisionResponse)
async def post_provision_employee_access(
    employee_id: uuid.UUID,
    payload: EmployeeAccessProvisionRequest,
    ctx: TenantContext = Depends(require_any_permission("emp.create", "roles.edit")),
    session: AsyncSession = Depends(get_tenant_db, scope="function"),
    auth_store: AuthVersionStore = Depends(get_auth_store),
) -> EmployeeAccessProvisionResponse:
    return await provision_employee_access(
        session=session,
        ctx=ctx,
        employee_id=employee_id,
        payload=payload,
        auth_store=auth_store,
    )
