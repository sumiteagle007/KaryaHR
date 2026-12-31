"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, Play, Plus, Shield } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { SupportAccessPanel } from "@/components/settings/support-access-panel";
import { PageHeader, PageShell } from "@/components/ui/page-header";
import { formatLabel } from "@/lib/format-label";

interface RoleRow {
  id: string;
  code: string;
  name: string;
  is_system_template: boolean;
  requires_mfa: boolean;
  permissions: string[];
}

interface WorkflowRow {
  id: string;
  module: string;
  workflow_version: number;
  sla_escalation_hours: number;
  steps: Array<{ approver_role: string; sla_hours?: number }>;
}

interface SimResult {
  workflow_version: number;
  workflow_matched: boolean;
  active_steps: Array<{
    step_no: number;
    approver_role: string;
    resolved_role_after_ooo: string;
    reason: string;
  }>;
  skipped_steps: Array<{
    step_no: number;
    approver_role: string;
    reason: string;
  }>;
}

interface CustomFieldRow {
  id: string;
  entity_type: string;
  field_key: string;
  label: string;
  field_type: string;
  is_required: boolean;
}

export default function SettingsBuildersPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const isCompanyOwner = Boolean(me?.role_codes.includes("company_owner"));
  const canViewRoles = Boolean(me?.permissions.includes("roles.view"));
  const canCreateRoles = Boolean(me?.permissions.includes("roles.create"));
  const canViewWorkflows = Boolean(me?.permissions.includes("workflows.view"));
  const canManageSupport = Boolean(
    me?.permissions.includes("support_access.view"),
  );
  const canOpenSettings = canViewRoles || canViewWorkflows || canManageSupport;
  const [tab, setTab] = React.useState("workflows");

  // Workflow Simulator state
  const [simDays, setSimDays] = React.useState("5");
  const [simAmount, setSimAmount] = React.useState("12000");
  const [simResult, setSimResult] = React.useState<SimResult | null>(null);

  // Custom field form
  const [cfKey, setCfKey] = React.useState("");
  const [cfLabel, setCfLabel] = React.useState("");
  const [cfType, setCfType] = React.useState<
    "text" | "number" | "date" | "dropdown"
  >("text");
  const [roleName, setRoleName] = React.useState("");
  const [roleTemplate, setRoleTemplate] = React.useState("employee");

  const rolesQ = useQuery({
    queryKey: ["builders", "roles", me?.tenant_id],
    enabled: Boolean(token && canViewRoles && tab === "roles"),
    queryFn: () => apiFetch<RoleRow[]>("/builders/roles", { token }),
  });

  const workflowsQ = useQuery({
    queryKey: ["builders", "workflows", me?.tenant_id],
    enabled: Boolean(token && canViewWorkflows && tab === "workflows"),
    queryFn: () => apiFetch<WorkflowRow[]>("/builders/workflows", { token }),
  });

  const fieldsQ = useQuery({
    queryKey: ["builders", "custom-fields", me?.tenant_id],
    enabled: Boolean(token && canOpenSettings && tab === "fields"),
    queryFn: () =>
      apiFetch<CustomFieldRow[]>("/builders/custom-fields", { token }),
  });

  const seedWfMut = useMutation({
    mutationFn: () =>
      apiFetch<WorkflowRow>("/builders/workflows", {
        method: "POST",
        token,
        body: JSON.stringify({
          module: "leave",
          conditions_jsonb: {},
          sla_escalation_hours: 48,
          steps: [
            { approver_role: "reporting_manager", sla_hours: 24 },
            {
              approver_role: "hr_head",
              sla_hours: 48,
              condition: { field: "days", op: "gt", value: 3 },
            },
          ],
          delegation_rules_jsonb: { ooo_delegates: {} },
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["builders", "workflows"],
      });
      pushToast({
        tone: "success",
        title: "Conditional 2-step Leave Workflow saved (versioned).",
      });
    },
  });

  const simMut = useMutation({
    mutationFn: (workflowId: string) =>
      apiFetch<SimResult>(`/builders/workflows/${workflowId}/simulate`, {
        method: "POST",
        token,
        body: JSON.stringify({
          sample_context: { days: Number(simDays), amount: Number(simAmount) },
        }),
      }),
    onSuccess: (res) => setSimResult(res),
  });

  const createRoleMut = useMutation({
    mutationFn: () => {
      const template = (rolesQ.data ?? []).find(
        (role) => role.code === roleTemplate,
      );
      const employee = (rolesQ.data ?? []).find(
        (role) => role.code === "employee",
      );
      const actorPerms = new Set(me?.permissions ?? []);
      const ownerRestricted = new Set([
        "emp.compensation.view",
        "emp.compensation.create",
        "emp.compensation.edit",
        "emp.compensation.approve",
        "emp.compensation.export",
        "payroll.run.view",
        "payroll.run.create",
        "payroll.run.edit",
        "payroll.run.approve",
        "payroll.run.export",
        "payroll.pre_disburse_unlock",
        "statutory.view",
        "statutory.edit",
        "statutory.approve",
        "statutory.export",
      ]);
      const source = template?.permissions?.length
        ? template.permissions
        : (employee?.permissions ?? ["emp.view"]);
      const permissions = isCompanyOwner
        ? source
        : source.filter(
            (permission) =>
              actorPerms.has(permission) && !ownerRestricted.has(permission),
          );
      const code = roleName
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_+|_+$/g, "");
      return apiFetch("/builders/roles", {
        method: "POST",
        token,
        body: JSON.stringify({
          code,
          name: roleName.trim(),
          requires_mfa: false,
          permissions,
          sensitive_flags: [],
        }),
      });
    },
    onSuccess: () => {
      setRoleName("");
      setRoleTemplate("employee");
      void queryClient.invalidateQueries({ queryKey: ["builders", "roles"] });
      pushToast({ tone: "success", title: "Workspace role created." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to create workspace role.",
      });
    },
  });

  const createFieldMut = useMutation({
    mutationFn: () =>
      apiFetch("/builders/custom-fields", {
        method: "POST",
        token,
        body: JSON.stringify({
          entity_type: "employee",
          field_key: cfKey,
          label: cfLabel,
          field_type: cfType,
          options: cfType === "dropdown" ? ["Option A", "Option B"] : [],
          is_required: false,
        }),
      }),
    onSuccess: () => {
      setCfKey("");
      setCfLabel("");
      void queryClient.invalidateQueries({
        queryKey: ["builders", "custom-fields"],
      });
      pushToast({ tone: "success", title: "Custom field created." });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Failed to create custom field.",
      });
    },
  });

  React.useEffect(() => {
    if (window.location.hash === "#support-access" && canManageSupport) {
      setTab("security");
      return;
    }
    if (canViewWorkflows) setTab("workflows");
    else if (canViewRoles) setTab("roles");
    else if (canManageSupport) setTab("security");
  }, [canViewRoles, canViewWorkflows, canManageSupport]);

  if (!me) {
    return (
      <AppShell>
        <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
          Loading settings…
        </p>
      </AppShell>
    );
  }

  if (!canOpenSettings) {
    return (
      <AppShell>
        <div className="rounded-[var(--karya-radius-md)] border border-[var(--karya-border-default)] p-6">
          <h1 className="text-[20px] font-semibold">Settings unavailable</h1>
          <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
            You do not have permission to view workspace settings.
          </p>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell>
      <PageShell>
        <PageHeader
          title="Settings"
          description="Workflows, roles, custom fields, and security controls for this workspace."
        />

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            ...(canViewWorkflows
              ? [{ id: "workflows", label: "Workflow Builder & Simulator" }]
              : []),
            ...(canViewRoles
              ? [{ id: "roles", label: "Roles & Permissions" }]
              : []),
            ...(canViewRoles || canViewWorkflows
              ? [{ id: "fields", label: "Custom Fields" }]
              : []),
            ...(isCompanyOwner
              ? [{ id: "portability", label: "Workspace Data Takeout" }]
              : []),
            ...(canManageSupport
              ? [{ id: "security", label: "Security" }]
              : []),
          ]}
        />

        {tab === "workflows" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-[16px] font-semibold">
                  Configured Approval Workflows
                </h2>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => seedWfMut.mutate()}
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Create Leave 2-Step Rule</span>
                </Button>
              </div>
              <div className="space-y-3">
                {(workflowsQ.data ?? []).length === 0 ? (
                  <p className="py-6 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No conditional workflows configured yet.
                  </p>
                ) : (
                  (workflowsQ.data ?? []).map((wf) => (
                    <div
                      key={wf.id}
                      className="flex items-center justify-between rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3.5"
                    >
                      <div>
                        <div className="font-semibold">
                          {formatLabel(wf.module)} (v{wf.workflow_version})
                        </div>
                        <div className="karya-caption text-[var(--karya-text-secondary)]">
                          {wf.steps.length} step(s) • SLA{" "}
                          {wf.sla_escalation_hours}h
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => simMut.mutate(wf.id)}
                      >
                        <Play className="h-3.5 w-3.5" />
                        <span>Simulate</span>
                      </Button>
                    </div>
                  ))
                )}
              </div>
            </Card>

            <Card className="space-y-4 p-6">
              <h2 className="text-[16px] font-semibold">
                Workflow Dry-Run Simulator
              </h2>
              <p className="karya-caption text-[var(--karya-text-secondary)]">
                Test sample payloads against conditional approval steps with
                zero database side-effects.
              </p>
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Sample Days"
                  type="number"
                  value={simDays}
                  onChange={(e) => setSimDays(e.target.value)}
                />
                <Input
                  label="Sample Amount (INR)"
                  type="number"
                  value={simAmount}
                  onChange={(e) => setSimAmount(e.target.value)}
                />
              </div>
              {simResult && (
                <div className="space-y-2 rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] p-3.5 text-[16px] leading-6">
                  <div className="font-semibold">
                    Simulation Trace (v{simResult.workflow_version})
                  </div>
                  {simResult.active_steps.map((s) => (
                    <div key={s.step_no} className="flex justify-between">
                      <span>
                        Step {s.step_no}:{" "}
                        <strong>
                          {formatLabel(s.resolved_role_after_ooo)}
                        </strong>
                      </span>
                      <span className="karya-caption text-[var(--karya-text-secondary)]">
                        {s.reason}
                      </span>
                    </div>
                  ))}
                  {simResult.skipped_steps.map((s) => (
                    <div
                      key={s.step_no}
                      className="karya-caption text-[var(--karya-text-muted)]"
                    >
                      Skipped Step {s.step_no} ({formatLabel(s.approver_role)}):{" "}
                      {s.reason}
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        )}

        {tab === "roles" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {canCreateRoles && (
              <Card className="space-y-4 p-6">
                <h2 className="text-[16px] font-semibold">
                  Create Workspace Role
                </h2>
                <p className="karya-caption text-[var(--karya-text-secondary)]">
                  Add roles such as Team Coach, Quality, Manager, or Developer.
                  New roles start with the access of the template you choose,
                  limited to permissions you already hold.
                </p>
                <Input
                  label="Role name"
                  placeholder="Team Coach"
                  value={roleName}
                  onChange={(e) => setRoleName(e.target.value)}
                />
                <div className="flex flex-col gap-2">
                  <label
                    htmlFor="role-template"
                    className="text-[16px] leading-6 font-medium"
                  >
                    Start from
                  </label>
                  <select
                    id="role-template"
                    value={roleTemplate}
                    onChange={(e) => setRoleTemplate(e.target.value)}
                    className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                  >
                    {(rolesQ.data ?? [])
                      .filter((role) => role.code !== "company_owner")
                      .filter((role) => {
                        if (isCompanyOwner) return true;
                        const actorPerms = new Set(me?.permissions ?? []);
                        const ownerRestricted = new Set([
                          "emp.compensation.view",
                          "emp.compensation.create",
                          "emp.compensation.edit",
                          "emp.compensation.approve",
                          "emp.compensation.export",
                          "payroll.run.view",
                          "payroll.run.create",
                          "payroll.run.edit",
                          "payroll.run.approve",
                          "payroll.run.export",
                          "payroll.pre_disburse_unlock",
                          "statutory.view",
                          "statutory.edit",
                          "statutory.approve",
                          "statutory.export",
                        ]);
                        return (
                          role.permissions.every((permission) =>
                            actorPerms.has(permission),
                          ) &&
                          !role.permissions.some((permission) =>
                            ownerRestricted.has(permission),
                          )
                        );
                      })
                      .map((role) => (
                        <option key={role.id} value={role.code}>
                          {role.name}
                        </option>
                      ))}
                  </select>
                </div>
                <Button
                  loading={createRoleMut.isPending}
                  disabled={roleName.trim().length < 2}
                  onClick={() => createRoleMut.mutate()}
                >
                  Create Role
                </Button>
              </Card>
            )}
            <Card className="divide-y divide-[var(--karya-border-default)]">
              {(rolesQ.data ?? []).map((r) => (
                <div
                  key={r.id}
                  className="flex items-center justify-between px-4 py-3 text-[16px] leading-6"
                >
                  <div className="flex items-center gap-3">
                    <Shield className="h-4 w-4 text-[var(--karya-brand)]" />
                    <div>
                      <div className="font-semibold">{r.name}</div>
                      <div className="karya-caption text-[var(--karya-text-secondary)]">
                        {r.permissions.length} permission(s) •{" "}
                        {r.requires_mfa ? "MFA Mandatory" : "Standard"}
                      </div>
                    </div>
                  </div>
                  <StatusBadge tone={r.is_system_template ? "neutral" : "info"}>
                    {r.is_system_template ? "Template" : "Custom"}
                  </StatusBadge>
                </div>
              ))}
            </Card>
          </div>
        )}

        {tab === "fields" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <h2 className="text-[16px] font-semibold">
                Add Employee Custom Field
              </h2>
              <Input
                label="Field key"
                placeholder="t_shirt_size"
                value={cfKey}
                onChange={(e) => setCfKey(e.target.value)}
              />
              <Input
                label="Display Label"
                placeholder="T-Shirt Size"
                value={cfLabel}
                onChange={(e) => setCfLabel(e.target.value)}
              />
              <div className="flex flex-col gap-2">
                <label className="text-[16px] leading-6 font-medium">
                  Field Type
                </label>
                <select
                  value={cfType}
                  onChange={(e) =>
                    setCfType(
                      e.target.value as "text" | "number" | "date" | "dropdown",
                    )
                  }
                  className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
                >
                  <option value="text">Text</option>
                  <option value="number">Number</option>
                  <option value="date">Date</option>
                  <option value="dropdown">Dropdown</option>
                </select>
              </div>
              <Button
                loading={createFieldMut.isPending}
                onClick={() => createFieldMut.mutate()}
              >
                Add Custom Field
              </Button>
            </Card>

            <Card className="divide-y divide-[var(--karya-border-default)]">
              {(fieldsQ.data ?? []).length === 0 ? (
                <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                  No custom fields defined yet.
                </div>
              ) : (
                (fieldsQ.data ?? []).map((f) => (
                  <div
                    key={f.id}
                    className="flex items-center justify-between px-4 py-3 text-[16px] leading-6"
                  >
                    <div>
                      <div className="font-medium">{f.label}</div>
                      <div className="font-mono karya-caption text-[var(--karya-text-muted)]">
                        {f.entity_type}.{f.field_key}
                      </div>
                    </div>
                    <StatusBadge tone="neutral">{f.field_type}</StatusBadge>
                  </div>
                ))
              )}
            </Card>
          </div>
        )}

        {tab === "portability" && isCompanyOwner && (
          <Card className="space-y-4 p-6">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-[16px] font-semibold">
                  1-Click Workspace Data Takeout ZIP (DPDP &amp; SaaS
                  Portability)
                </h2>
                <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  Exports your entire workspace (Org Structure, Employees with
                  masked Aadhaar, Attendance, Append-Only Leave Ledger,
                  Finalized Payroll Runs &amp; Normalized Lines, Expenses,
                  Exits, and Audit Logs) with a SHA-256 checksum manifest.
                </p>
              </div>
              <Button
                onClick={async () => {
                  const base =
                    process.env.NEXT_PUBLIC_API_URL ??
                    "http://localhost:8000/api/v1";
                  const res = await fetch(`${base}/platform/takeout.zip`, {
                    headers: { Authorization: `Bearer ${token ?? ""}` },
                  });
                  if (!res.ok) {
                    pushToast({
                      tone: "danger",
                      title: "Takeout export failed.",
                    });
                    return;
                  }
                  const blob = await res.blob();
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement("a");
                  a.href = url;
                  a.download = `karyahr_takeout_${me?.tenant_slug ?? "workspace"}.zip`;
                  a.click();
                  URL.revokeObjectURL(url);
                }}
              >
                <Archive className="h-4 w-4" />
                <span>Download Workspace ZIP</span>
              </Button>
            </div>
          </Card>
        )}

        {tab === "security" && canManageSupport && <SupportAccessPanel />}
      </PageShell>
    </AppShell>
  );
}
