"use client";

import * as React from "react";
import { useParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import {
  assignableWorkspaceRoles,
  preservedAssignedRoles,
  WorkspaceRoleChecklist,
  type AssignableRole,
} from "@/components/employees/workspace-role-checklist";
import {
  buildFullEditPayload,
  canFullyEditEmployeeDetails,
  EmployeeFullEditForm,
  type EmployeeFullEditValues,
} from "@/components/employees/employee-full-edit-form";

interface CompHistory {
  id: string;
  effective_from: string;
  effective_to: string | null;
  annual_ctc: string;
  monthly_gross: string;
  revision_reason: string;
  arrears_processed: boolean;
}

interface JobHistory {
  id: string;
  effective_from: string;
  effective_to: string | null;
  change_reason: string;
}

interface EmployeeDetail {
  id: string;
  legal_entity_id: string;
  emp_code: string;
  first_name: string;
  last_name: string;
  work_email: string;
  phone: string | null;
  dob: string | null;
  gender: string | null;
  branch_id: string;
  dept_id: string;
  designation_id: string;
  grade_id: string | null;
  dotted_manager_id: string | null;
  cost_center_id: string | null;
  pay_group_id: string | null;
  employment_type: string;
  employee_category: string | null;
  status: string;
  doj: string;
  probation_end_date: string | null;
  contract_end_date: string | null;
  custom_fields: Record<string, unknown>;
  membership_id: string | null;
  assigned_roles: string[];
  manager_id: string | null;
  manager_name: string | null;
  manager_needs_reassignment: boolean;
  shift_id: string | null;
  shift_name: string | null;
  sensitive_data: {
    pan?: string | null;
    aadhaar_last4?: string | null;
    uan?: string | null;
    esic_no?: string | null;
    bank_account_masked?: string | null;
    bank_ifsc?: string | null;
    bank_name?: string | null;
  } | null;
  contacts: {
    id: string;
    record_type: string;
    name: string;
    relation: string;
    phone: string | null;
    nomination_pct: string | null;
  }[];
  job_history: JobHistory[];
  compensation_history: CompHistory[] | null;
  documents: { id: string; doc_type: string; file_name: string; scan_status: string }[];
}

function toFullEditValues(emp: EmployeeDetail): EmployeeFullEditValues {
  const customFields: Record<string, string> = {};
  for (const [key, value] of Object.entries(emp.custom_fields ?? {})) {
    customFields[key] = value == null ? "" : String(value);
  }
  return {
    emp_code: emp.emp_code,
    first_name: emp.first_name,
    last_name: emp.last_name,
    work_email: emp.work_email,
    phone: emp.phone ?? "",
    dob: emp.dob ?? "",
    gender: emp.gender ?? "",
    employment_type: emp.employment_type,
    employee_category: emp.employee_category ?? "",
    status: emp.status,
    doj: emp.doj,
    probation_end_date: emp.probation_end_date ?? "",
    contract_end_date: emp.contract_end_date ?? "",
    legal_entity_id: emp.legal_entity_id,
    branch_id: emp.branch_id,
    dept_id: emp.dept_id,
    designation_id: emp.designation_id,
    grade_id: emp.grade_id ?? "",
    manager_id: emp.manager_id ?? "",
    dotted_manager_id: emp.dotted_manager_id ?? "",
    cost_center_id: emp.cost_center_id ?? "",
    pay_group_id: emp.pay_group_id ?? "",
    shift_id: emp.shift_id ?? "",
    shift_effective_from: new Date().toISOString().slice(0, 10),
    job_effective_from: new Date().toISOString().slice(0, 10),
    job_change_reason: "transfer",
    pan: emp.sensitive_data?.pan ?? "",
    aadhaar: emp.sensitive_data?.aadhaar_last4 ?? "",
    uan: emp.sensitive_data?.uan ?? "",
    esic_no: emp.sensitive_data?.esic_no ?? "",
    bank_account: "",
    bank_ifsc: emp.sensitive_data?.bank_ifsc ?? "",
    bank_name: emp.sensitive_data?.bank_name ?? "",
    custom_fields: customFields,
    contacts: (emp.contacts ?? []).map((contact) => ({
      id: contact.id,
      record_type: (["emergency", "dependent", "nominee"].includes(contact.record_type)
        ? contact.record_type
        : "emergency") as "emergency" | "dependent" | "nominee",
      name: contact.name,
      relation: contact.relation,
      phone: contact.phone ?? "",
      nomination_pct: contact.nomination_pct ?? "",
    })),
  };
}

export default function Employee360Page() {
  const params = useParams<{ id: string }>();
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [tab, setTab] = React.useState("overview");
  const [revDrawer, setRevDrawer] = React.useState(false);
  const [revDate, setRevDate] = React.useState("");
  const [revCtc, setRevCtc] = React.useState("");
  const [revReason, setRevReason] = React.useState("Annual Increment");

  const [accessDrawer, setAccessDrawer] = React.useState(false);
  const [accessPassword, setAccessPassword] = React.useState("");
  const [selectedRoles, setSelectedRoles] = React.useState<string[]>(["employee"]);
  const [editOpen, setEditOpen] = React.useState(false);
  const [editCode, setEditCode] = React.useState("");
  const [editManagerId, setEditManagerId] = React.useState("");
  const [editShiftId, setEditShiftId] = React.useState("");
  const [editShiftFrom, setEditShiftFrom] = React.useState("");
  const [fullEditValues, setFullEditValues] = React.useState<EmployeeFullEditValues | null>(null);

  const canFullyEdit = canFullyEditEmployeeDetails(me?.role_codes);
  const canEditManager = Boolean(
    me?.role_codes.some((role) =>
      ["company_owner", "company_admin", "dept_head", "hr_head", "hr_executive"].includes(role)
    )
  );
  const canEditStatutory = Boolean(me?.sensitive_flags.includes("emp.statutory_ids.view"));
  const canEditBank = Boolean(me?.sensitive_flags.includes("emp.bank.view"));
  const managersQ = useQuery({
    queryKey: ["employees", "picker", me?.tenant_id],
    enabled: Boolean(token && editOpen && canEditManager),
    queryFn: () =>
      apiFetch<{ id: string; emp_code: string; first_name: string; last_name: string }[]>(
        "/employees/picker?active_only=true",
        { token }
      ),
  });
  const shiftsQ = useQuery({
    queryKey: ["attendance", "shifts", me?.tenant_id],
    enabled: Boolean(token && editOpen && canEditManager),
    queryFn: () => apiFetch<{ id: string; name: string }[]>("/attendance/shifts", { token }),
  });
  const saveEdit = useMutation({
    mutationFn: () =>
      apiFetch(`/employees/${params.id}`, {
        method: "PATCH",
        token,
        body: JSON.stringify(
          canFullyEdit && fullEditValues
            ? buildFullEditPayload(fullEditValues)
            : {
                emp_code: editCode,
                ...(canEditManager ? { manager_id: editManagerId || null } : {}),
                ...(canEditManager && editShiftId
                  ? { shift_id: editShiftId, shift_effective_from: editShiftFrom || undefined }
                  : {}),
              }
        ),
      }),
    onSuccess: () => {
      setEditOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["employees", "detail", params.id] });
      pushToast({ tone: "success", title: "Employee updated" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not update employee",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const detailQ = useQuery({
    queryKey: ["employees", "detail", params.id],
    enabled: Boolean(token && params.id),
    queryFn: () => apiFetch<EmployeeDetail>(`/employees/${params.id}`, { token }),
  });
  const canManageAccess = Boolean(
    me?.permissions.includes("emp.create") || me?.permissions.includes("roles.edit")
  );
  const rolesQ = useQuery({
    queryKey: ["builders", "roles", me?.tenant_id],
    enabled: Boolean(token && canManageAccess && me?.permissions.includes("roles.view")),
    queryFn: () => apiFetch<AssignableRole[]>("/builders/roles", { token }),
  });
  const assignableRoles = assignableWorkspaceRoles(rolesQ.data, me?.role_codes);

  const reviseComp = useMutation({
    mutationFn: () =>
      apiFetch(`/employees/${params.id}/compensation-revisions`, {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          effective_from: revDate,
          annual_ctc: revCtc,
          revision_reason: revReason,
        }),
      }),
    onSuccess: () => {
      setRevDrawer(false);
      void queryClient.invalidateQueries({ queryKey: ["employees", "detail", params.id] });
      pushToast({ tone: "success", title: "Salary revision recorded" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Revision rejected",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const provisionAccessMut = useMutation({
    mutationFn: () =>
      apiFetch(`/employees/${params.id}/provision-access`, {
        method: "POST",
        token,
        body: JSON.stringify({
          password: accessPassword.trim() || null,
          role_codes: Array.from(
            new Set([
              "employee",
              ...selectedRoles.filter((code) => code !== "company_owner"),
              ...preservedAssignedRoles(detailQ.data?.assigned_roles, me?.role_codes).filter(
                (code) => code !== "company_owner"
              ),
            ])
          ),
        }),
      }),
    onSuccess: () => {
      setAccessDrawer(false);
      setAccessPassword("");
      void queryClient.invalidateQueries({ queryKey: ["employees", "detail", params.id] });
      pushToast({ tone: "success", title: "Workspace login & RBAC role updated" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not update workspace access",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  if (detailQ.isLoading) {
    return (
      <AppShell>
        <div className="space-y-4">
          <Skeleton className="h-10 w-72" />
          <Skeleton className="h-64 w-full" />
        </div>
      </AppShell>
    );
  }

  if (detailQ.isError || !detailQ.data) {
    const status = detailQ.error instanceof ApiError ? detailQ.error.status : 0;
    const title =
      status === 403
        ? "You do not have access to this employee"
        : status === 404
          ? "Employee not found"
          : "Could not load this employee";
    return (
      <AppShell>
        <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-border-default)] p-6">
          <h1 className="text-[20px] font-semibold">{title}</h1>
          <p className="mt-2 text-[13px] text-[var(--karya-text-secondary)]">
            {detailQ.error instanceof ApiError
              ? detailQ.error.message
              : "The employee profile could not be loaded."}
          </p>
        </div>
      </AppShell>
    );
  }

  const emp = detailQ.data;
  const canViewComp = emp.compensation_history !== null;
  const canCreateComp = Boolean(me?.permissions.includes("emp.compensation.create"));

  const tabs = [
    { id: "overview", label: "Overview & Job" },
    ...(canViewComp ? [{ id: "compensation", label: "Compensation", count: emp.compensation_history?.length }] : []),
    { id: "documents", label: "Documents", count: emp.documents.length },
    { id: "history", label: "Job History", count: emp.job_history.length },
  ];

  return (
    <AppShell>
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-[24px] font-semibold tracking-tight">
                {emp.first_name} {emp.last_name}
              </h1>
              <span className="rounded bg-[var(--karya-bg-subtle)] px-2 py-0.5 font-mono text-[12px]">
                {emp.emp_code}
              </span>
              <StatusBadge tone={emp.status === "active" ? "success" : "warning"}>
                {formatLabel(emp.status)}
              </StatusBadge>
            </div>
            <p className="mt-1 text-[13px] text-[var(--karya-text-secondary)]">
              {emp.work_email} • Joined {emp.doj} •{" "}
              {emp.membership_id
                ? `Roles: ${(emp.assigned_roles || []).map((role) => formatLabel(role)).join(", ") || "Employee"}`
                : "No workspace login"}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {(canFullyEdit || canEditManager) && (
              <Button
                variant="outline"
                onClick={() => {
                  setEditCode(emp.emp_code);
                  setEditManagerId(emp.manager_id ?? "");
                  setEditShiftId(emp.shift_id ?? "");
                  setEditShiftFrom(new Date().toISOString().slice(0, 10));
                  setFullEditValues(toFullEditValues(emp));
                  setEditOpen(true);
                }}
              >
                Edit Employee
              </Button>
            )}
            {canManageAccess && (
              <Button
                variant="outline"
                onClick={() => {
                  const current = Array.from(
                    new Set(["employee", ...(emp.assigned_roles || [])])
                  );
                  setSelectedRoles(current);
                  setAccessDrawer(true);
                }}
              >
                {emp.membership_id ? "Manage Login & Roles" : "Provision Login"}
              </Button>
            )}
            {canCreateComp && (
              <Button variant="outline" onClick={() => setRevDrawer(true)}>
                Revise Salary
              </Button>
            )}
          </div>
        </div>

        <Tabs items={tabs} activeId={tab} onChange={setTab} />

        {tab === "overview" && (
          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <h2 className="text-[16px] font-semibold">Employment Details</h2>
              <dl className="mt-3 space-y-2 text-[13px]">
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Employee Code</dt>
                  <dd className="font-mono font-medium">{emp.emp_code}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Phone</dt>
                  <dd className="font-medium">{emp.phone ?? "—"}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Date of Birth</dt>
                  <dd className="tabular-nums font-medium">{emp.dob ?? "—"}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Gender</dt>
                  <dd className="font-medium">{emp.gender ?? "—"}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Category</dt>
                  <dd className="font-medium">{emp.employee_category ?? "—"}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Contract Ends</dt>
                  <dd className="tabular-nums font-medium">{emp.contract_end_date ?? "—"}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-[var(--karya-text-secondary)]">Reporting Manager</dt>
                  <dd className="text-right font-medium">{emp.manager_name ?? "Not assigned"}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-[var(--karya-text-secondary)]">Default Shift</dt>
                  <dd className="text-right font-medium">{emp.shift_name ?? "Policy / unassigned"}</dd>
                </div>
                {emp.manager_needs_reassignment && (
                  <p className="rounded bg-[var(--karya-warning-bg)] px-2 py-1 text-[12px] text-[var(--karya-warning-fg)]">
                    Reporting manager is inactive. Reassign this employee.
                  </p>
                )}
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Employment Type</dt>
                  <dd className="font-medium capitalize">{emp.employment_type.replace("_", " ")}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Date of Joining</dt>
                  <dd className="tabular-nums font-medium">{emp.doj}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--karya-text-secondary)]">Probation Ends</dt>
                  <dd className="tabular-nums font-medium">{emp.probation_end_date ?? "Confirmed / N/A"}</dd>
                </div>
              </dl>
            </Card>

            {emp.sensitive_data && (
              <Card>
                <h2 className="text-[16px] font-semibold">Statutory &amp; Bank Vault</h2>
                <dl className="mt-3 space-y-2 text-[13px]">
                  <div className="flex justify-between">
                    <dt className="text-[var(--karya-text-secondary)]">PAN</dt>
                    <dd className="font-mono">{emp.sensitive_data.pan ?? "—"}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-[var(--karya-text-secondary)]">Aadhaar (Masked)</dt>
                    <dd className="font-mono">
                      {emp.sensitive_data.aadhaar_last4
                        ? `XXXX-XXXX-${emp.sensitive_data.aadhaar_last4}`
                        : "—"}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-[var(--karya-text-secondary)]">Bank Account</dt>
                    <dd className="font-mono">{emp.sensitive_data.bank_account_masked ?? "—"}</dd>
                  </div>
                </dl>
              </Card>
            )}
          </div>
        )}

        {tab === "compensation" && emp.compensation_history && (
          <Card>
            <h2 className="text-[16px] font-semibold">Effective-Dated Compensation Timeline</h2>
            <ul className="mt-4 divide-y divide-[var(--karya-border-default)] text-[13px]">
              {emp.compensation_history.map((c) => (
                <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div>
                    <p className="font-medium">{c.revision_reason}</p>
                    <p className="text-[12px] text-[var(--karya-text-secondary)]">
                      {c.effective_from} → {c.effective_to ?? "Present"}
                    </p>
                  </div>
                  <div className="text-right tabular-nums">
                    <p className="font-semibold">₹{c.annual_ctc} / yr</p>
                    <p className="text-[12px] text-[var(--karya-text-muted)]">
                      Gross ₹{c.monthly_gross} / mo
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        )}

        {tab === "documents" && (
          <Card>
            <h2 className="text-[16px] font-semibold">Document Vault (RBAC Scoped)</h2>
            {emp.documents.length === 0 ? (
              <p className="mt-3 text-[13px] text-[var(--karya-text-muted)]">
                No accessible documents on record.
              </p>
            ) : (
              <ul className="mt-3 divide-y divide-[var(--karya-border-default)] text-[13px]">
                {emp.documents.map((d) => (
                  <li key={d.id} className="flex items-center justify-between py-2.5">
                    <span>{d.file_name}</span>
                    <StatusBadge tone={d.scan_status === "clean" ? "success" : "warning"}>
                      {formatLabel(d.scan_status)}
                    </StatusBadge>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "history" && (
          <Card>
            <h2 className="text-[16px] font-semibold">Job History</h2>
            <ul className="mt-3 divide-y divide-[var(--karya-border-default)] text-[13px]">
              {emp.job_history.map((j) => (
                <li key={j.id} className="flex justify-between py-2.5">
                  <span className="capitalize font-medium">{j.change_reason.replace("_", " ")}</span>
                  <span className="tabular-nums text-[var(--karya-text-secondary)]">
                    {j.effective_from} → {j.effective_to ?? "Present"}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>

      <Drawer open={editOpen} onClose={() => setEditOpen(false)} title="Edit Employee" width={canFullyEdit ? "lg" : "md"}>
        {canFullyEdit && fullEditValues ? (
          <EmployeeFullEditForm
            token={token}
            tenantId={me?.tenant_id}
            employeeId={emp.id}
            values={fullEditValues}
            canEditStatutory={canEditStatutory}
            canEditBank={canEditBank}
            saving={saveEdit.isPending}
            onChange={setFullEditValues}
            onCancel={() => setEditOpen(false)}
            onSubmit={() => saveEdit.mutate()}
          />
        ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            saveEdit.mutate();
          }}
          className="space-y-4"
        >
          <Input label="Employee Code" required value={editCode} onChange={(e) => setEditCode(e.target.value)} />
          {canEditManager ? (
            <SearchableSelect
              label="Reporting Manager"
              value={editManagerId}
              placeholder="Search employee"
              options={(managersQ.data ?? [])
                .filter((item) => item.id !== emp.id)
                .map((item) => ({
                  id: item.id,
                  label: `${item.emp_code} — ${item.first_name} ${item.last_name}`,
                }))}
              onChange={setEditManagerId}
            />
          ) : (
            <p className="text-[13px] text-[var(--karya-text-secondary)]">
              Reporting manager: {emp.manager_name ?? "Not assigned"}
            </p>
          )}
          {canEditManager && (
            <>
              <div className="flex flex-col gap-1.5">
                <label htmlFor="edit-shift" className="text-[13px] font-medium">
                  Default Shift
                </label>
                <select
                  id="edit-shift"
                  value={editShiftId}
                  onChange={(e) => setEditShiftId(e.target.value)}
                  className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] px-2 text-[13px]"
                >
                  <option value="">Keep current / policy shift</option>
                  {(shiftsQ.data ?? []).map((shift) => (
                    <option key={shift.id} value={shift.id}>
                      {shift.name}
                    </option>
                  ))}
                </select>
              </div>
              <Input
                label="Shift effective from"
                type="date"
                value={editShiftFrom}
                onChange={(e) => setEditShiftFrom(e.target.value)}
              />
            </>
          )}
          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setEditOpen(false)}>Cancel</Button>
            <Button type="submit" loading={saveEdit.isPending}>Save</Button>
          </div>
        </form>
        )}
      </Drawer>

      <Drawer open={revDrawer} onClose={() => setRevDrawer(false)} title="Record Salary Revision">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            reviseComp.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label="Effective From"
            type="date"
            required
            value={revDate}
            onChange={(e) => setRevDate(e.target.value)}
          />
          <Input
            label="New Annual CTC (INR)"
            type="number"
            min="1"
            required
            value={revCtc}
            onChange={(e) => setRevCtc(e.target.value)}
          />
          <Input
            label="Revision Reason"
            required
            value={revReason}
            onChange={(e) => setRevReason(e.target.value)}
          />
          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setRevDrawer(false)}>Cancel</Button>
            <Button type="submit" loading={reviseComp.isPending}>Save Revision</Button>
          </div>
        </form>
      </Drawer>

      <Drawer
        open={accessDrawer}
        onClose={() => setAccessDrawer(false)}
        title="Manage Login & Roles"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            provisionAccessMut.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label={emp.membership_id ? "Reset Password (Optional)" : "Initial Login Password"}
            type="password"
            required={!emp.membership_id}
            minLength={12}
            placeholder={
              emp.membership_id
                ? "Leave blank to keep existing password"
                : "Minimum 12 characters"
            }
            value={accessPassword}
            onChange={(e) => setAccessPassword(e.target.value)}
          />
          <WorkspaceRoleChecklist
            roles={assignableRoles}
            selected={selectedRoles}
            locked={(emp.assigned_roles || []).includes("company_owner") ? ["company_owner"] : []}
            onChange={setSelectedRoles}
          />
          {(emp.assigned_roles || []).includes("company_owner") && (
            <p className="text-[12px] text-[var(--karya-text-muted)]">
              Company Owner stays assigned and cannot be added or removed here.
            </p>
          )}
          <div className="flex justify-end gap-2 pt-3">
            <Button variant="outline" onClick={() => setAccessDrawer(false)}>Cancel</Button>
            <Button type="submit" loading={provisionAccessMut.isPending}>
              Save Access
            </Button>
          </div>
        </form>
      </Drawer>
    </AppShell>
  );
}
