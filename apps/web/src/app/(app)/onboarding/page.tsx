"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Laptop,
  Plus,
  ShieldAlert,
  UserPlus,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { PageHeader } from "@/components/ui/page-header";
import { formatLabel } from "@/lib/format-label";

interface PreJoinerRow {
  id: string;
  email: string;
  full_name: string;
  expected_doj: string;
  status: string;
  converted_employee_id: string | null;
  invite_url?: string | null;
  invite_email_status?: string;
  invite_email_error?: string | null;
}

interface InviteResult {
  id: string;
  email: string;
  invite_url?: string | null;
  invite_email_status?: string;
  invite_email_error?: string | null;
}

interface OnboardingTaskRow {
  id: string;
  employee_id: string;
  title: string;
  category: string;
  due_date: string | null;
  completed_at: string | null;
  can_complete: boolean;
}

interface AssetRow {
  id: string;
  emp_code: string;
  emp_name: string;
  asset_type: string;
  serial_no: string;
  issued_date: string;
  returned_date: string | null;
  status: string;
  created_by_name: string | null;
}

interface AssetTypeRow {
  id: string;
  code: string;
  name: string;
}

interface PickerEmployee {
  id: string;
  emp_code: string;
  first_name: string;
  last_name: string;
}

function todayIso(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(
    new Date(),
  );
}

interface DisciplinaryRow {
  id: string;
  emp_code: string;
  emp_name: string;
  record_type: string;
  incident_date: string;
  summary: string;
  status: string;
}

function inviteStatusText(result: {
  email?: string;
  invite_email_status?: string;
  invite_email_error?: string | null;
}): string {
  if (result.invite_email_status === "sent") {
    return result.email
      ? `KYC invitation emailed to ${result.email}.`
      : "KYC invitation emailed.";
  }
  if (result.invite_email_status === "logged") {
    return "KYC invitation saved. Email is logged locally until SES is enabled.";
  }
  if (result.invite_email_status === "failed") {
    return result.invite_email_error
      ? `Invite saved, but email failed: ${result.invite_email_error}`
      : "Invite saved, but the email could not be sent. Copy the link and share it.";
  }
  return "Pre-Joiner KYC invitation created.";
}

const pjTone: Record<string, BadgeTone> = {
  invited: "warning",
  docs_submitted: "info",
  converted: "success",
  issued: "info",
  returned: "success",
};

export default function OnboardingPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canManagePreJoiners = Boolean(me?.permissions.includes("emp.create"));
  const canManageAssets = Boolean(me?.permissions.includes("emp.create"));
  const canViewDisciplinary = Boolean(
    me?.role_codes.some((r) => r === "company_owner" || r === "hr_head"),
  );
  const [tab, setTab] = React.useState("tasks");
  const [inviteOpen, setInviteOpen] = React.useState(false);
  const [assetOpen, setAssetOpen] = React.useState(false);

  const [pjName, setPjName] = React.useState("");
  const [pjEmail, setPjEmail] = React.useState("");
  const [pjDoj, setPjDoj] = React.useState("2027-01-15");
  const [pjBranchId, setPjBranchId] = React.useState("");
  const [pjDeptId, setPjDeptId] = React.useState("");
  const [pjDesigId, setPjDesigId] = React.useState("");
  const [inviteLink, setInviteLink] = React.useState<string | null>(null);
  const [inviteNotice, setInviteNotice] = React.useState<string | null>(null);

  const [assetEmpId, setAssetEmpId] = React.useState("");
  const [assetType, setAssetType] = React.useState("");
  const [assetSerial, setAssetSerial] = React.useState("");
  const [assetIssuedDate, setAssetIssuedDate] = React.useState(todayIso);
  const [assetReturnDate, setAssetReturnDate] = React.useState("");

  React.useEffect(() => {
    if (canManagePreJoiners) {
      setTab("prejoiners");
    }
  }, [canManagePreJoiners]);

  const entitiesQ = useQuery({
    queryKey: ["org", "legal-entities", me?.tenant_id],
    enabled: Boolean(token && inviteOpen),
    queryFn: () =>
      apiFetch<{ id: string; name: string }[]>("/org/legal-entities", {
        token,
      }),
  });
  const branchesQ = useQuery({
    queryKey: ["org", "branches", me?.tenant_id],
    enabled: Boolean(token && inviteOpen),
    queryFn: () =>
      apiFetch<{ id: string; name: string }[]>("/org/branches", { token }),
  });
  const deptsQ = useQuery({
    queryKey: ["org", "departments", me?.tenant_id],
    enabled: Boolean(token && inviteOpen),
    queryFn: () =>
      apiFetch<{ id: string; name: string }[]>("/org/departments", { token }),
  });
  const desigsQ = useQuery({
    queryKey: ["org", "designations", me?.tenant_id],
    enabled: Boolean(token && inviteOpen),
    queryFn: () =>
      apiFetch<{ id: string; name: string }[]>("/org/designations", { token }),
  });
  const empsQ = useQuery({
    queryKey: ["employees", "asset-picker", me?.tenant_id],
    enabled: Boolean(token && assetOpen),
    queryFn: () =>
      apiFetch<PickerEmployee[]>("/employees/picker?active_only=true", {
        token,
      }),
  });
  const assetTypesQ = useQuery({
    queryKey: ["onboarding", "asset-types", me?.tenant_id],
    enabled: Boolean(token && (assetOpen || tab === "assets")),
    queryFn: () =>
      apiFetch<AssetTypeRow[]>("/onboarding/asset-types", { token }),
  });

  const pjQ = useQuery({
    queryKey: ["onboarding", "pre-joiners", me?.tenant_id],
    enabled: Boolean(token && canManagePreJoiners),
    queryFn: () =>
      apiFetch<PreJoinerRow[]>("/onboarding/pre-joiners", { token }),
  });

  const tasksQ = useQuery({
    queryKey: ["onboarding", "tasks", me?.tenant_id],
    enabled: Boolean(token && tab === "tasks"),
    queryFn: () =>
      apiFetch<OnboardingTaskRow[]>("/onboarding/tasks", { token }),
  });

  const assetsQ = useQuery({
    queryKey: ["onboarding", "assets", me?.tenant_id],
    enabled: Boolean(token && tab === "assets"),
    queryFn: () => apiFetch<AssetRow[]>("/onboarding/assets", { token }),
  });

  const discQ = useQuery({
    queryKey: ["onboarding", "disciplinary", me?.tenant_id],
    enabled: Boolean(token && canViewDisciplinary && tab === "disciplinary"),
    queryFn: () =>
      apiFetch<DisciplinaryRow[]>("/onboarding/disciplinary", { token }),
  });

  const convertMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/onboarding/pre-joiners/${id}/convert`, {
        method: "POST",
        token,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["onboarding"] });
      pushToast({
        tone: "success",
        title:
          "Converted to Employee & auto-spawned HR/IT/Manager onboarding checklists.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title: err instanceof ApiError ? err.message : "Conversion failed.",
      });
    },
  });

  const completeTaskMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/onboarding/tasks/${id}/complete`, { method: "POST", token }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["onboarding", "tasks"] });
      pushToast({ tone: "success", title: "Checklist item completed." });
    },
  });

  const invitePjMut = useMutation({
    mutationFn: () => {
      const entityId = entitiesQ.data?.[0]?.id;
      if (!entityId) {
        throw new Error("Legal entity not loaded.");
      }
      return apiFetch<InviteResult>("/onboarding/pre-joiners", {
        method: "POST",
        token,
        body: JSON.stringify({
          legal_entity_id: entityId,
          branch_id: pjBranchId,
          dept_id: pjDeptId,
          designation_id: pjDesigId,
          email: pjEmail,
          full_name: pjName,
          expected_doj: pjDoj,
        }),
      });
    },
    onSuccess: (result) => {
      setInviteOpen(false);
      setPjName("");
      setPjEmail("");
      setInviteLink(result.invite_url ?? null);
      setInviteNotice(inviteStatusText(result));
      void queryClient.invalidateQueries({
        queryKey: ["onboarding", "pre-joiners"],
      });
      pushToast({
        tone: result.invite_email_status === "failed" ? "error" : "success",
        title: inviteStatusText(result),
      });
    },
  });

  const resendPjMut = useMutation({
    mutationFn: (id: string) =>
      apiFetch<InviteResult>(`/onboarding/pre-joiners/${id}/resend`, {
        method: "POST",
        token,
      }),
    onSuccess: (result) => {
      setInviteLink(result.invite_url ?? null);
      setInviteNotice(inviteStatusText(result));
      void queryClient.invalidateQueries({
        queryKey: ["onboarding", "pre-joiners"],
      });
      pushToast({
        tone: result.invite_email_status === "failed" ? "error" : "success",
        title: inviteStatusText(result),
      });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title:
          err instanceof ApiError
            ? err.message
            : "Could not resend the invitation.",
      });
    },
  });

  const issueAssetMut = useMutation({
    mutationFn: () =>
      apiFetch("/onboarding/assets", {
        method: "POST",
        token,
        body: JSON.stringify({
          employee_id: assetEmpId,
          asset_type: assetType,
          serial_no: assetSerial,
          issued_date: assetIssuedDate,
          returned_date: assetReturnDate || null,
        }),
      }),
    onSuccess: () => {
      setAssetOpen(false);
      setAssetSerial("");
      setAssetReturnDate("");
      setAssetEmpId("");
      setTab("assets");
      void queryClient.invalidateQueries({
        queryKey: ["onboarding", "assets"],
      });
      pushToast({
        tone: "success",
        title: "Company asset allocated to employee.",
      });
    },
  });

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PageHeader
            title="Onboarding & Assets"
            description="Pre-joiner pipeline, checklists, and the asset register."
          />
          <div className="flex flex-wrap gap-2">
            {canManageAssets && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setAssetOpen(true)}
              >
                <span className="inline-flex items-center gap-2">
                  <Laptop className="h-4 w-4 shrink-0" />
                  <span>Allocate Asset</span>
                </span>
              </Button>
            )}
            {canManagePreJoiners && (
              <Button size="sm" onClick={() => setInviteOpen(true)}>
                <span className="inline-flex items-center gap-2">
                  <Plus className="h-4 w-4 shrink-0" />
                  <span>Invite Pre-Joiner</span>
                </span>
              </Button>
            )}
          </div>
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            ...(canManagePreJoiners
              ? [
                  {
                    id: "prejoiners",
                    label: "Pre-Joiner KYC",
                    count: pjQ.data?.length ?? 0,
                  },
                ]
              : []),
            { id: "tasks", label: "Checklists" },
            { id: "assets", label: "Asset Register" },
            ...(canViewDisciplinary
              ? [{ id: "disciplinary", label: "Disciplinary Vault" }]
              : []),
          ]}
        />

        {tab === "prejoiners" && inviteNotice && (
          <Card>
            <p className="text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              {inviteNotice}
            </p>
            {inviteLink && (
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <code className="max-w-full break-all rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] px-2 py-1 karya-caption">
                  {inviteLink}
                </code>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    void navigator.clipboard.writeText(inviteLink);
                    pushToast({
                      tone: "success",
                      title: "Invite link copied.",
                    });
                  }}
                >
                  Copy link
                </Button>
              </div>
            )}
          </Card>
        )}

        {tab === "prejoiners" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(pjQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No Pre-Joiners invited yet.
              </div>
            ) : (
              (pjQ.data ?? []).map((p) => (
                <div
                  key={p.id}
                  className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0">
                    <div className="font-medium text-[16px] leading-6">
                      {p.full_name}
                    </div>
                    <div className="break-words karya-caption text-[var(--karya-text-secondary)]">
                      {p.email} • Expected DOJ: {p.expected_doj}
                    </div>
                    <div className="karya-caption text-[var(--karya-text-muted)]">
                      {p.invite_email_status === "sent"
                        ? "Invite email sent"
                        : p.invite_email_status === "failed"
                          ? "Invite email failed"
                          : p.invite_email_status === "logged"
                            ? "Invite email logged locally"
                            : "Invite email pending"}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <StatusBadge tone={pjTone[p.status] ?? "neutral"}>
                      {formatLabel(p.status)}
                    </StatusBadge>
                    {p.status !== "converted" && (
                      <Button
                        size="sm"
                        variant="outline"
                        className="whitespace-nowrap"
                        loading={resendPjMut.isPending}
                        onClick={() => resendPjMut.mutate(p.id)}
                      >
                        Resend invite
                      </Button>
                    )}
                    {p.status !== "converted" && (
                      <Button
                        size="sm"
                        className="whitespace-nowrap"
                        loading={convertMut.isPending}
                        onClick={() => convertMut.mutate(p.id)}
                      >
                        <span className="inline-flex items-center gap-2">
                          <UserPlus className="h-3.5 w-3.5 shrink-0" />
                          <span>Convert to Employee</span>
                        </span>
                      </Button>
                    )}
                  </div>
                </div>
              ))
            )}
          </Card>
        )}

        {tab === "tasks" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(tasksQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No onboarding checklist tasks yet.
              </div>
            ) : (
              (tasksQ.data ?? []).map((t) => (
                <div
                  key={t.id}
                  className="flex items-center justify-between px-4 py-3"
                >
                  <div>
                    <div className="font-medium text-[16px] leading-6">
                      {t.title}
                    </div>
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      Owner: {formatLabel(t.category)} • Due:{" "}
                      {t.due_date ?? "—"}
                    </div>
                  </div>
                  {t.completed_at ? (
                    <StatusBadge tone="success">Completed</StatusBadge>
                  ) : t.can_complete ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => completeTaskMut.mutate(t.id)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      <span>Complete</span>
                    </Button>
                  ) : (
                    <StatusBadge tone="warning">Pending</StatusBadge>
                  )}
                </div>
              ))
            )}
          </Card>
        )}

        {tab === "assets" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(assetsQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No company assets allocated yet.
              </div>
            ) : (
              (assetsQ.data ?? []).map((a) => (
                <div
                  key={a.id}
                  className="flex items-center justify-between px-4 py-3 text-[16px] leading-6"
                >
                  <div>
                    <div className="font-medium">
                      {a.asset_type} —{" "}
                      <span className="font-mono karya-caption">
                        {a.serial_no}
                      </span>
                    </div>
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      {a.emp_name} ({a.emp_code}) • Issued {a.issued_date}
                      {a.returned_date ? ` • Returned ${a.returned_date}` : ""}
                      {a.created_by_name
                        ? ` • Entry by ${a.created_by_name}`
                        : ""}
                    </div>
                  </div>
                  <StatusBadge tone={pjTone[a.status] ?? "neutral"}>
                    {formatLabel(a.status)}
                  </StatusBadge>
                </div>
              ))
            )}
          </Card>
        )}

        {tab === "disciplinary" && canViewDisciplinary && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            <div className="flex items-center gap-2 bg-red-50/70 px-4 py-3 karya-caption font-medium text-red-900">
              <ShieldAlert className="h-4 w-4" />
              <span>
                Strictly Restricted Vault — Visible only to HR Head &amp;
                Company Owner.
              </span>
            </div>
            {(discQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No disciplinary or compliance records logged.
              </div>
            ) : (
              (discQ.data ?? []).map((d) => (
                <div key={d.id} className="px-4 py-3 text-[16px] leading-6">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">
                      {d.emp_name} ({d.emp_code}) — {formatLabel(d.record_type)}
                    </span>
                    <StatusBadge tone="warning">
                      {formatLabel(d.status)}
                    </StatusBadge>
                  </div>
                  <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                    {d.summary}
                  </p>
                </div>
              ))
            )}
          </Card>
        )}
      </div>

      <Drawer
        open={inviteOpen}
        onClose={() => setInviteOpen(false)}
        title="Invite Pre-Joiner for KYC"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            invitePjMut.mutate();
          }}
          className="space-y-4"
        >
          <Input
            label="Candidate Full Name"
            required
            placeholder="Aarav Mehta"
            value={pjName}
            onChange={(e) => setPjName(e.target.value)}
          />
          <Input
            label="Candidate Email"
            type="email"
            required
            placeholder="aarav.mehta@example.com"
            value={pjEmail}
            onChange={(e) => setPjEmail(e.target.value)}
          />
          <Input
            label="Expected Date of Joining"
            type="date"
            required
            value={pjDoj}
            onChange={(e) => setPjDoj(e.target.value)}
          />
          <div className="grid gap-3 sm:grid-cols-3">
            <select
              aria-label="Branch"
              required
              value={pjBranchId}
              onChange={(e) => setPjBranchId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-2 text-[16px] leading-6"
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
              value={pjDeptId}
              onChange={(e) => setPjDeptId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-2 text-[16px] leading-6"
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
              value={pjDesigId}
              onChange={(e) => setPjDesigId(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-2 text-[16px] leading-6"
            >
              <option value="">Select Role*</option>
              {(desigsQ.data ?? []).map((ds) => (
                <option key={ds.id} value={ds.id}>
                  {ds.name}
                </option>
              ))}
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setInviteOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={invitePjMut.isPending}>
              Send KYC Invite
            </Button>
          </div>
        </form>
      </Drawer>

      <Drawer
        open={assetOpen}
        onClose={() => setAssetOpen(false)}
        title="Allocate Company Asset"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            issueAssetMut.mutate();
          }}
          className="space-y-4"
        >
          <SearchableSelect
            label="Assigned To"
            required
            value={assetEmpId}
            placeholder="Search active employee"
            options={(empsQ.data ?? []).map((emp) => ({
              id: emp.id,
              label: `${emp.emp_code} — ${emp.first_name} ${emp.last_name}`,
              keywords: `${emp.emp_code} ${emp.first_name} ${emp.last_name}`,
            }))}
            onChange={setAssetEmpId}
          />
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">Asset *</label>
            <select
              aria-label="Asset"
              required
              value={assetType}
              onChange={(e) => setAssetType(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="">Select asset...</option>
              {(assetTypesQ.data ?? []).map((item) => (
                <option key={item.id} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
          <Input
            label="Serial Number"
            required
            placeholder="SN-BLR-2026-041"
            value={assetSerial}
            onChange={(e) => setAssetSerial(e.target.value)}
          />
          <Input
            label="Issue Date"
            type="date"
            required
            value={assetIssuedDate}
            onChange={(e) => setAssetIssuedDate(e.target.value)}
          />
          <Input
            label="Return Date"
            type="date"
            min={assetIssuedDate}
            value={assetReturnDate}
            onChange={(e) => setAssetReturnDate(e.target.value)}
          />
          <Input
            label="Entry Made By"
            value={me?.full_name ?? ""}
            readOnly
            helperText="Captured automatically from your login."
          />
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setAssetOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={issueAssetMut.isPending}>
              Allocate Asset
            </Button>
          </div>
        </form>
      </Drawer>
    </AppShell>
  );
}
