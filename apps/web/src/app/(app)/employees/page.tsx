"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileSpreadsheet, Plus, Search } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";
import {
  assignableWorkspaceRoles,
  WorkspaceRoleChecklist,
  type AssignableRole,
} from "@/components/employees/workspace-role-checklist";

interface EmployeeItem {
  id: string;
  emp_code: string;
  first_name: string;
  last_name: string;
  work_email: string;
  branch_id: string;
  dept_id: string;
  designation_id: string;
  employment_type: string;
  status: string;
  doj: string;
}

interface EmployeeListResponse {
  items: EmployeeItem[];
  total: number;
  page: number;
  page_size: number;
}

interface OrgRef {
  id: string;
  name: string;
}

interface BulkPreview {
  total_rows: number;
  valid_count: number;
  error_count: number;
  errors: { row_number: number; field: string; message: string }[];
  valid_rows: unknown[];
}

const statusTone: Record<string, BadgeTone> = {
  active: "success",
  probation: "warning",
  notice: "info",
  exited: "danger",
};

export default function EmployeesPage() {
  const router = useRouter();
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [search, setSearch] = React.useState("");
  const [statusFilter, setStatusFilter] = React.useState("");
  const [page, setPage] = React.useState(1);

  const [addOpen, setAddOpen] = React.useState(false);
  const [importOpen, setImportOpen] = React.useState(false);
  const [preview, setPreview] = React.useState<BulkPreview | null>(null);
  const [templateDownloading, setTemplateDownloading] = React.useState(false);

  const downloadImportTemplate = async () => {
    if (!token) return;
    setTemplateDownloading(true);
    try {
      const base =
        process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
      const res = await fetch(`${base}/employees/import/template`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Template download failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "employee-import-template.xlsx";
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      pushToast({
        tone: "error",
        title: "Could not download the import template",
      });
    } finally {
      setTemplateDownloading(false);
    }
  };

  const [empCode, setEmpCode] = React.useState("");
  const [managerId, setManagerId] = React.useState("");
  const [firstName, setFirstName] = React.useState("");
  const [lastName, setLastName] = React.useState("");
  const [workEmail, setWorkEmail] = React.useState("");
  const [doj, setDoj] = React.useState("");
  const [branchId, setBranchId] = React.useState("");
  const [deptId, setDeptId] = React.useState("");
  const [desigId, setDesigId] = React.useState("");
  const [annualCtc, setAnnualCtc] = React.useState("0");
  const [provisionLogin, setProvisionLogin] = React.useState(false);
  const [initialPassword, setInitialPassword] = React.useState("");
  const [selectedRoles, setSelectedRoles] = React.useState<string[]>([
    "employee",
  ]);
  const [shiftId, setShiftId] = React.useState("");

  const listQ = useQuery({
    queryKey: ["employees", me?.tenant_id, search, statusFilter, page],
    enabled: Boolean(token),
    queryFn: () => {
      const params = new URLSearchParams({
        page: String(page),
        page_size: "25",
      });
      if (search.trim()) params.set("search", search.trim());
      if (statusFilter) params.set("status", statusFilter);
      return apiFetch<EmployeeListResponse>(`/employees?${params.toString()}`, {
        token,
      });
    },
  });

  const branchesQ = useQuery({
    queryKey: ["org", "branches", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OrgRef[]>("/org/branches", { token }),
  });
  const deptsQ = useQuery({
    queryKey: ["org", "departments", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OrgRef[]>("/org/departments", { token }),
  });
  const desigsQ = useQuery({
    queryKey: ["org", "designations", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OrgRef[]>("/org/designations", { token }),
  });
  const shiftsQ = useQuery({
    queryKey: ["attendance", "shifts", me?.tenant_id],
    enabled: Boolean(token && addOpen),
    queryFn: () =>
      apiFetch<{ id: string; name: string }[]>("/attendance/shifts", { token }),
  });
  const rolesQ = useQuery({
    queryKey: ["builders", "roles", me?.tenant_id],
    enabled: Boolean(
      token && addOpen && me?.permissions.includes("roles.view"),
    ),
    queryFn: () => apiFetch<AssignableRole[]>("/builders/roles", { token }),
  });
  const assignableRoles = assignableWorkspaceRoles(rolesQ.data, me?.role_codes);
  const managersQ = useQuery({
    queryKey: ["employees", "picker", me?.tenant_id],
    enabled: Boolean(token && addOpen),
    queryFn: () =>
      apiFetch<
        {
          id: string;
          emp_code: string;
          first_name: string;
          last_name: string;
        }[]
      >("/employees/picker?active_only=true", { token }),
  });

  const createEmp = useMutation({
    mutationFn: () =>
      apiFetch("/employees", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          emp_code: empCode.trim() || null,
          manager_id: managerId || null,
          first_name: firstName,
          last_name: lastName,
          work_email: workEmail,
          doj,
          branch_id: branchId,
          dept_id: deptId,
          designation_id: desigId,
          annual_ctc: annualCtc,
          provision_login: provisionLogin,
          initial_password: provisionLogin ? initialPassword : null,
          role_codes: provisionLogin
            ? Array.from(new Set(["employee", ...selectedRoles]))
            : ["employee"],
          shift_id: shiftId || null,
        }),
      }),
    onSuccess: () => {
      setAddOpen(false);
      setEmpCode("");
      setManagerId("");
      setFirstName("");
      setLastName("");
      setWorkEmail("");
      setInitialPassword("");
      setProvisionLogin(false);
      setSelectedRoles(["employee"]);
      setShiftId("");
      void queryClient.invalidateQueries({ queryKey: ["employees"] });
      pushToast({
        tone: "success",
        title: provisionLogin
          ? "Employee & workspace login provisioned"
          : "Employee created",
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not create employee",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const commitImport = useMutation({
    mutationFn: () =>
      apiFetch<{ imported_count: number }>("/employees/import/commit", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({ rows: preview?.valid_rows ?? [] }),
      }),
    onSuccess: (res) => {
      setImportOpen(false);
      setPreview(null);
      void queryClient.invalidateQueries({ queryKey: ["employees"] });
      pushToast({
        tone: "success",
        title: `Imported ${res.imported_count} employees`,
      });
    },
  });

  const handleFileUpload = async (file: File) => {
    if (!token) return;
    const form = new FormData();
    form.append("file", file);
    const apiBase =
      process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
    try {
      const resp = await fetch(`${apiBase}/employees/import/preview`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      if (!resp.ok) {
        let errMsg = `Workbook preview failed (${resp.status})`;
        try {
          const parsed = (await resp.json()) as { message?: string };
          if (parsed.message) errMsg = parsed.message;
        } catch {
          // ignore non-JSON
        }
        pushToast({ tone: "error", title: errMsg });
        return;
      }
      const data = (await resp.json()) as BulkPreview;
      setPreview(data);
    } catch {
      pushToast({ tone: "error", title: "Could not upload Excel workbook." });
    }
  };

  const columns: DataColumn<EmployeeItem>[] = [
    {
      key: "emp_code",
      header: "EMP ID",
      sortable: true,
      sortValue: (r) => r.emp_code,
      render: (r) => (
        <span className="font-mono karya-caption font-medium">
          {r.emp_code}
        </span>
      ),
    },
    {
      key: "name",
      header: "Employee",
      sortable: true,
      sortValue: (r) => `${r.first_name} ${r.last_name}`,
      render: (r) => (
        <div>
          <p className="font-medium">
            {r.first_name} {r.last_name}
          </p>
          <p className="karya-caption text-[var(--karya-text-muted)]">
            {r.work_email}
          </p>
        </div>
      ),
    },
    {
      key: "type",
      header: "Type",
      render: (r) => (
        <span className="capitalize">
          {r.employment_type.replace("_", " ")}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => (
        <StatusBadge tone={statusTone[r.status] ?? "neutral"}>
          {formatLabel(r.status)}
        </StatusBadge>
      ),
    },
    {
      key: "doj",
      header: "Date of Joining",
      align: "right",
      sortable: true,
      sortValue: (r) => r.doj,
      render: (r) => r.doj,
    },
  ];

  const canCreate = Boolean(me?.permissions.includes("emp.create"));

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PageHeader
            title="Employees"
            description="Directory, reporting lines, and employment status for this workspace."
          />
          {canCreate && (
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => setImportOpen(true)}>
                <FileSpreadsheet className="h-4 w-4" aria-hidden="true" />
                Bulk Import Excel
              </Button>
              <Button onClick={() => setAddOpen(true)}>
                <Plus className="h-4 w-4" aria-hidden="true" />
                Add Employee
              </Button>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[220px] max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-[var(--karya-text-muted)]" />
            <input
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search name, EMP ID, or email..."
              className="h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] pl-9 pr-3 text-[16px] leading-6"
            />
          </div>
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
          >
            <option value="">All Statuses</option>
            <option value="probation">Probation</option>
            <option value="active">Active</option>
            <option value="notice">Notice Period</option>
            <option value="exited">Exited</option>
          </select>
        </div>

        <DataTable
          columns={columns}
          rows={listQ.data?.items ?? []}
          rowKey={(r) => r.id}
          isLoading={listQ.isLoading}
          total={listQ.data?.total ?? 0}
          page={page}
          onPageChange={setPage}
          onRowClick={(r) => router.push(`/employees/${r.id}`)}
          emptyTitle="No employees added yet"
          emptyDescription="Import your workforce via Excel or add your first employee."
          emptyAction={
            canCreate ? (
              <div className="flex gap-2">
                <Button variant="outline" onClick={() => setImportOpen(true)}>
                  Bulk Import Excel
                </Button>
                <Button onClick={() => setAddOpen(true)}>Add Employee</Button>
              </div>
            ) : undefined
          }
        />
      </div>

      <Drawer
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add Employee"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            createEmp.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label="Employee Code"
            placeholder="Leave blank to auto-assign"
            value={empCode}
            onChange={(e) => setEmpCode(e.target.value)}
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <Input
              label="First Name"
              required
              value={firstName}
              onChange={(e) => setFirstName(e.target.value)}
            />
            <Input
              label="Last Name"
              required
              value={lastName}
              onChange={(e) => setLastName(e.target.value)}
            />
          </div>
          <Input
            label="Work Email"
            type="email"
            required
            value={workEmail}
            onChange={(e) => setWorkEmail(e.target.value)}
          />
          <Input
            label="Date of Joining"
            type="date"
            required
            value={doj}
            onChange={(e) => setDoj(e.target.value)}
          />

          <div className="grid gap-3 sm:grid-cols-3">
            <select
              aria-label="Branch"
              required
              value={branchId}
              onChange={(e) => setBranchId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
            >
              <option value="">Select Branch*</option>
              {(branchesQ.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Department"
              required
              value={deptId}
              onChange={(e) => setDeptId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
            >
              <option value="">Select Dept*</option>
              {(deptsQ.data ?? []).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Designation"
              required
              value={desigId}
              onChange={(e) => setDesigId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
            >
              <option value="">Select Role*</option>
              {(desigsQ.data ?? []).map((ds) => (
                <option key={ds.id} value={ds.id}>
                  {ds.name}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-2">
            <label
              htmlFor="add-shift"
              className="text-[16px] leading-6 font-medium"
            >
              Default Shift
            </label>
            <select
              id="add-shift"
              value={shiftId}
              onChange={(e) => setShiftId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[16px] leading-6"
            >
              <option value="">Use company policy shift</option>
              {(shiftsQ.data ?? []).map((shift) => (
                <option key={shift.id} value={shift.id}>
                  {shift.name}
                </option>
              ))}
            </select>
          </div>

          <SearchableSelect
            label="Reporting Manager"
            value={managerId}
            placeholder="Search employee"
            options={(managersQ.data ?? []).map((emp) => ({
              id: emp.id,
              label: `${emp.emp_code} — ${emp.first_name} ${emp.last_name}`,
              keywords: `${emp.emp_code} ${emp.first_name} ${emp.last_name}`,
            }))}
            onChange={setManagerId}
          />

          <Input
            label="Annual CTC (INR)"
            type="number"
            min="0"
            value={annualCtc}
            onChange={(e) => setAnnualCtc(e.target.value)}
          />

          <div className="space-y-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] p-3">
            <label className="flex items-center gap-2 text-[16px] leading-6 font-medium">
              <input
                type="checkbox"
                checked={provisionLogin}
                onChange={(e) => setProvisionLogin(e.target.checked)}
                className="h-4 w-4 rounded border-[var(--karya-border-default)]"
              />
              <span>Provision workspace login &amp; role immediately</span>
            </label>
            {provisionLogin && (
              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  label="Initial Password"
                  type="password"
                  required
                  minLength={12}
                  placeholder="Min 12 characters"
                  value={initialPassword}
                  onChange={(e) => setInitialPassword(e.target.value)}
                />
                <WorkspaceRoleChecklist
                  roles={assignableRoles}
                  selected={selectedRoles}
                  onChange={setSelectedRoles}
                />
              </div>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={createEmp.isPending}>
              Create Employee
            </Button>
          </div>
        </form>
      </Drawer>

      <Drawer
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Bulk Employee Import (Excel)"
        description="Download the template, upload your .xlsx, and inspect row-level validation before committing."
        width="lg"
      >
        <div className="space-y-4">
          <Button
            type="button"
            variant="outline"
            loading={templateDownloading}
            onClick={() => void downloadImportTemplate()}
          >
            <Download className="h-4 w-4" /> Download .xlsx Import Template
          </Button>

          <input
            type="file"
            accept=".xlsx"
            aria-label="Upload employee Excel workbook"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleFileUpload(f);
            }}
            className="block w-full rounded-[var(--karya-radius-sm)] border border-dashed border-[var(--karya-border-strong)] p-4 text-[16px] leading-6"
          />

          {preview && (
            <div className="space-y-3">
              <div className="flex gap-3 text-[16px] leading-6">
                <StatusBadge tone="success">
                  Valid: {preview.valid_count}
                </StatusBadge>
                <StatusBadge
                  tone={preview.error_count > 0 ? "danger" : "neutral"}
                >
                  Errors: {preview.error_count}
                </StatusBadge>
              </div>
              {preview.errors.length > 0 && (
                <ul className="max-h-48 space-y-1 overflow-y-auto rounded bg-[var(--karya-danger-bg)] p-3 karya-caption text-[var(--karya-danger-fg)]">
                  {preview.errors.map((er, i) => (
                    <li key={i}>
                      Row {er.row_number} ({er.field}): {er.message}
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex justify-end">
                <Button
                  disabled={
                    preview.valid_count === 0 || preview.error_count > 0
                  }
                  loading={commitImport.isPending}
                  onClick={() => commitImport.mutate()}
                >
                  Commit {preview.valid_count} Valid Employees
                </Button>
              </div>
            </div>
          )}
        </div>
      </Drawer>
    </AppShell>
  );
}
