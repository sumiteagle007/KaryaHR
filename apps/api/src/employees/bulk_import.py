"""Excel (.xlsx) template generator and row-level validator for Bulk Employee Import."""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from src.core.exceptions import ValidationError
from src.employees.schemas import (
    BulkImportPreviewResponse,
    BulkImportRowError,
    BulkImportValidRow,
)

TEMPLATE_HEADERS: tuple[str, ...] = (
    "emp_code",
    "first_name",
    "last_name",
    "work_email",
    "doj",
    "employment_type",
    "branch_name",
    "department_name",
    "designation_name",
    "annual_ctc",
    "pan",
    "bank_account",
    "bank_ifsc",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_VALID_EMP_TYPES = {"full_time", "part_time", "contract", "intern", "consultant"}


def generate_employee_import_template() -> bytes:
    """Build a styled Excel workbook template for SME bulk employee onboarding."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Employees"

    header_fill = PatternFill(start_color="EEF2FF", end_color="EEF2FF", fill_type="solid")
    header_font = Font(bold=True, color="3730A3")

    ws.append(list(TEMPLATE_HEADERS))
    for col_idx in range(1, len(TEMPLATE_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        ws.column_dimensions[cell.column_letter].width = 20

    # Sample guide row (users replace/delete before import)
    ws.append(
        [
            "EMP-0001",
            "Priya",
            "Sharma",
            "priya.sharma@example.in",
            "2026-12-01",
            "full_time",
            "Mumbai HQ",
            "Engineering",
            "Software Engineer",
            "1200000",
            "ABCDE1234F",
            "123456789012",
            "HDFC0001234",
        ]
    )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_date(val: object) -> date | None:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str) and val.strip():
        try:
            return date.fromisoformat(val.strip()[:10])
        except ValueError:
            return None
    return None


def parse_and_validate_employee_excel(
    file_bytes: bytes,
    *,
    existing_emp_codes: set[str],
    existing_emails: set[str],
    valid_branches: set[str],
    valid_departments: set[str],
    valid_designations: set[str],
) -> BulkImportPreviewResponse:
    """Parse uploaded .xlsx and produce row-level errors + validated rows."""
    if len(file_bytes) > 2_000_000:
        raise ValidationError("Employee import files must be 2 MB or smaller.", code="IMPORT_TOO_LARGE")
    wb = load_workbook(filename=io.BytesIO(file_bytes), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        return BulkImportPreviewResponse(
            total_rows=0,
            valid_count=0,
            error_count=1,
            errors=[BulkImportRowError(row_number=1, field="file", message="Workbook has no active sheet.")],
            valid_rows=[],
        )

    rows_iter = ws.iter_rows(values_only=True)
    try:
        raw_headers = next(rows_iter)
    except StopIteration:
        return BulkImportPreviewResponse(
            total_rows=0,
            valid_count=0,
            error_count=1,
            errors=[BulkImportRowError(row_number=1, field="file", message="Workbook is empty.")],
            valid_rows=[],
        )

    headers = [str(h).strip() if h is not None else "" for h in raw_headers]
    header_index = {h: idx for idx, h in enumerate(headers) if h}
    required_cols = (
        "first_name",
        "last_name",
        "work_email",
        "doj",
        "branch_name",
        "department_name",
        "designation_name",
    )
    missing_cols = [col for col in required_cols if col not in header_index]
    if missing_cols:
        return BulkImportPreviewResponse(
            total_rows=0,
            valid_count=0,
            error_count=1,
            errors=[
                BulkImportRowError(
                    row_number=1,
                    field="headers",
                    message=f"Missing required column(s): {', '.join(missing_cols)}",
                )
            ],
            valid_rows=[],
        )

    errors: list[BulkImportRowError] = []
    valid_rows: list[BulkImportValidRow] = []
    seen_emails: set[str] = set()
    seen_codes: set[str] = set()
    total_rows = 0

    def _cell(row: tuple[object, ...], col: str) -> object | None:
        idx = header_index.get(col)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    def _str(row: tuple[object, ...], col: str) -> str:
        val = _cell(row, col)
        return str(val).strip() if val is not None else ""

    def _add_err(
        target_list: list[BulkImportRowError], rnum: int, field: str, message: str
    ) -> None:
        target_list.append(BulkImportRowError(row_number=rnum, field=field, message=message))

    for row_num, raw_row in enumerate(rows_iter, start=2):
        if all(cell is None or str(cell).strip() == "" for cell in raw_row):
            continue
        total_rows += 1
        row_errors: list[BulkImportRowError] = []

        emp_code = _str(raw_row, "emp_code") or None
        first_name = _str(raw_row, "first_name")
        last_name = _str(raw_row, "last_name")
        work_email = _str(raw_row, "work_email").lower()
        doj_parsed = _parse_date(_cell(raw_row, "doj"))
        employment_type = (_str(raw_row, "employment_type") or "full_time").lower()
        branch_name = _str(raw_row, "branch_name")
        department_name = _str(raw_row, "department_name")
        designation_name = _str(raw_row, "designation_name")
        ctc_raw = _str(raw_row, "annual_ctc") or "0"
        pan = (_str(raw_row, "pan") or "").upper() or None
        bank_account = _str(raw_row, "bank_account") or None
        bank_ifsc = (_str(raw_row, "bank_ifsc") or "").upper() or None

        if not first_name:
            _add_err(row_errors, row_num, "first_name", "First name is required.")
        if not last_name:
            _add_err(row_errors, row_num, "last_name", "Last name is required.")
        if not work_email or not _EMAIL_RE.match(work_email):
            _add_err(row_errors, row_num, "work_email", "Valid work email is required.")
        elif work_email in existing_emails or work_email in seen_emails:
            _add_err(row_errors, row_num, "work_email", f"Duplicate work email '{work_email}'.")
        else:
            seen_emails.add(work_email)

        if emp_code is not None:
            if emp_code in existing_emp_codes or emp_code in seen_codes:
                _add_err(row_errors, row_num, "emp_code", f"Duplicate emp_code '{emp_code}'.")
            else:
                seen_codes.add(emp_code)

        if doj_parsed is None:
            _add_err(row_errors, row_num, "doj", "DOJ must be a valid YYYY-MM-DD date.")

        if employment_type not in _VALID_EMP_TYPES:
            _add_err(
                row_errors,
                row_num,
                "employment_type",
                f"Must be one of: {', '.join(sorted(_VALID_EMP_TYPES))}.",
            )

        if branch_name not in valid_branches:
            _add_err(row_errors, row_num, "branch_name", f"Unknown branch '{branch_name}'.")
        if department_name not in valid_departments:
            _add_err(row_errors, row_num, "department_name", f"Unknown department '{department_name}'.")
        if designation_name not in valid_designations:
            _add_err(row_errors, row_num, "designation_name", f"Unknown designation '{designation_name}'.")

        ctc_dec = Decimal("0.00")
        try:
            ctc_dec = Decimal(ctc_raw)
            if ctc_dec < 0:
                _add_err(row_errors, row_num, "annual_ctc", "Annual CTC cannot be negative.")
        except InvalidOperation:
            _add_err(row_errors, row_num, "annual_ctc", "Annual CTC must be a valid number.")

        if pan is not None and not _PAN_RE.match(pan):
            _add_err(row_errors, row_num, "pan", "Invalid PAN format (expected e.g. ABCDE1234F).")
        if bank_ifsc is not None and not _IFSC_RE.match(bank_ifsc):
            _add_err(
                row_errors,
                row_num,
                "bank_ifsc",
                "Invalid IFSC code (expected 11 chars e.g. HDFC0001234).",
            )

        if row_errors:
            errors.extend(row_errors)
        elif doj_parsed is not None:
            valid_rows.append(
                BulkImportValidRow(
                    row_number=row_num,
                    emp_code=emp_code,
                    first_name=first_name,
                    last_name=last_name,
                    work_email=work_email,
                    doj=doj_parsed,
                    employment_type=employment_type,
                    branch_name=branch_name,
                    department_name=department_name,
                    designation_name=designation_name,
                    annual_ctc=ctc_dec,
                    pan=pan,
                    bank_account=bank_account,
                    bank_ifsc=bank_ifsc,
                )
            )

    return BulkImportPreviewResponse(
        total_rows=total_rows,
        valid_count=len(valid_rows),
        error_count=len(errors),
        errors=errors,
        valid_rows=valid_rows,
    )
