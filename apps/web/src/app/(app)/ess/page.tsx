"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Megaphone,
  MessageSquarePlus,
  Plus,
  ShieldCheck,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataColumn } from "@/components/ui/data-table";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface AnnouncementItem {
  id: string;
  title: string;
  content: string;
  is_pinned: boolean;
  published_at: string;
}

interface PolicyItem {
  id: string;
  title: string;
  category: string;
  version_label: string;
  content_or_s3_key: string;
  requires_ack: boolean;
  acknowledged: boolean;
  acknowledged_at: string | null;
}

interface HrQueryItem {
  id: string;
  ticket_no: string;
  emp_code: string;
  emp_name: string;
  category: string;
  subject: string;
  status: string;
  messages: Array<{ sender_name: string; message: string; sent_at: string }>;
  created_at: string;
}

interface MyRequestItem {
  request_id: string;
  category: string;
  title: string;
  subtitle: string;
  status: string;
  submitted_at: string;
}

interface DirectoryRow {
  id: string;
  emp_code: string;
  full_name: string;
  work_email: string;
  branch_name: string;
  dept_name: string;
  designation_name: string;
  status: string;
}

const statusTone: Record<string, BadgeTone> = {
  open: "warning",
  in_progress: "info",
  resolved: "success",
  approved: "success",
  pending: "warning",
  rejected: "danger",
  active: "success",
  probation: "info",
  notice: "warning",
};

export default function EssPortalPage() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const canPublish = Boolean(me?.permissions.includes("org.edit"));
  const canManageHr = Boolean(me?.permissions.includes("emp.edit"));

  const [tab, setTab] = React.useState("policies");
  const [dirSearch, setDirSearch] = React.useState("");

  // Modals / Drawers
  const [annOpen, setAnnOpen] = React.useState(false);
  const [annTitle, setAnnTitle] = React.useState("");
  const [annContent, setAnnContent] = React.useState("");

  const [polOpen, setPolOpen] = React.useState(false);
  const [polTitle, setPolTitle] = React.useState("");
  const [polContent, setPolContent] = React.useState("");

  const [queryOpen, setQueryOpen] = React.useState(false);
  const [queryCategory, setQueryCategory] = React.useState("payroll");
  const [querySubject, setQuerySubject] = React.useState("");
  const [queryMsg, setQueryMsg] = React.useState("");
  const [activeQuery, setActiveQuery] = React.useState<HrQueryItem | null>(
    null,
  );
  const [replyText, setReplyText] = React.useState("");

  // Approval-Gated Bank/PAN Profile Change
  const [profOpen, setProfOpen] = React.useState(false);
  const [fieldGroup, setFieldGroup] = React.useState<
    "bank_account" | "pan" | "legal_name"
  >("bank_account");
  const [propVal1, setPropVal1] = React.useState("");
  const [propVal2, setPropVal2] = React.useState("");

  const announcementsQ = useQuery({
    queryKey: ["ess", "announcements", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<AnnouncementItem[]>("/ess/announcements", { token }),
  });

  const policiesQ = useQuery({
    queryKey: ["ess", "policies", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<PolicyItem[]>("/ess/policies", { token }),
  });

  const queriesQ = useQuery({
    queryKey: ["ess", "queries", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<HrQueryItem[]>("/ess/queries", { token }),
  });

  const myReqsQ = useQuery({
    queryKey: ["ess", "my-requests", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<MyRequestItem[]>("/ess/my-requests", { token }),
  });

  const directoryQ = useQuery({
    queryKey: ["ess", "directory", me?.tenant_id, dirSearch],
    enabled: Boolean(token && tab === "directory"),
    queryFn: () =>
      apiFetch<DirectoryRow[]>(
        `/ess/directory${dirSearch ? `?search=${encodeURIComponent(dirSearch)}` : ""}`,
        { token },
      ),
  });

  const ackPolicyMut = useMutation({
    mutationFn: (policyId: string) =>
      apiFetch(`/ess/policies/${policyId}/acknowledge`, {
        method: "POST",
        token,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["ess", "policies"] });
      pushToast({
        tone: "success",
        title: "Policy acknowledged and timestamped.",
      });
    },
  });

  const createAnnMut = useMutation({
    mutationFn: () =>
      apiFetch("/ess/announcements", {
        method: "POST",
        token,
        body: JSON.stringify({
          title: annTitle,
          content: annContent,
          target_scope: { scope: "all", ids: [] },
          is_pinned: false,
        }),
      }),
    onSuccess: () => {
      setAnnOpen(false);
      setAnnTitle("");
      setAnnContent("");
      void queryClient.invalidateQueries({
        queryKey: ["ess", "announcements"],
      });
      pushToast({ tone: "success", title: "Announcement published." });
    },
  });

  const createPolMut = useMutation({
    mutationFn: () =>
      apiFetch("/ess/policies", {
        method: "POST",
        token,
        body: JSON.stringify({
          title: polTitle,
          category: "hr_policy",
          version_label: "v1.0",
          content_or_s3_key: polContent,
          requires_ack: true,
        }),
      }),
    onSuccess: () => {
      setPolOpen(false);
      setPolTitle("");
      setPolContent("");
      void queryClient.invalidateQueries({ queryKey: ["ess", "policies"] });
      pushToast({ tone: "success", title: "Policy added to SOP Library." });
    },
  });

  const createQueryMut = useMutation({
    mutationFn: () =>
      apiFetch("/ess/queries", {
        method: "POST",
        token,
        body: JSON.stringify({
          category: queryCategory,
          subject: querySubject,
          message: queryMsg,
        }),
      }),
    onSuccess: () => {
      setQueryOpen(false);
      setQuerySubject("");
      setQueryMsg("");
      void queryClient.invalidateQueries({ queryKey: ["ess", "queries"] });
      pushToast({ tone: "success", title: "HR query ticket created." });
    },
  });

  const replyQueryMut = useMutation({
    mutationFn: (queryId: string) =>
      apiFetch<HrQueryItem>(`/ess/queries/${queryId}/reply`, {
        method: "POST",
        token,
        body: JSON.stringify({ message: replyText }),
      }),
    onSuccess: (updated) => {
      setActiveQuery(updated);
      setReplyText("");
      void queryClient.invalidateQueries({ queryKey: ["ess", "queries"] });
    },
  });

  const resolveQueryMut = useMutation({
    mutationFn: (queryId: string) =>
      apiFetch<HrQueryItem>(`/ess/queries/${queryId}/status`, {
        method: "PATCH",
        token,
        body: JSON.stringify({ status: "resolved" }),
      }),
    onSuccess: (updated) => {
      setActiveQuery(updated);
      void queryClient.invalidateQueries({ queryKey: ["ess", "queries"] });
      pushToast({ tone: "success", title: "Ticket marked resolved." });
    },
  });

  const submitProfileChangeMut = useMutation({
    mutationFn: () => {
      const proposed: Record<string, string> =
        fieldGroup === "bank_account"
          ? { bank_account: propVal1, bank_ifsc: propVal2 }
          : fieldGroup === "pan"
            ? { pan: propVal1 }
            : { first_name: propVal1, last_name: propVal2 };
      return apiFetch("/ess/profile-change-requests", {
        method: "POST",
        token,
        body: JSON.stringify({
          field_group: fieldGroup,
          proposed_values: proposed,
        }),
      });
    },
    onSuccess: () => {
      setProfOpen(false);
      setPropVal1("");
      setPropVal2("");
      void queryClient.invalidateQueries({ queryKey: ["ess", "my-requests"] });
      pushToast({
        tone: "success",
        title: "Sensitive profile change submitted for HR approval.",
      });
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Could not submit change request.",
      });
    },
  });

  const dirCols: DataColumn<DirectoryRow>[] = [
    {
      key: "emp_code",
      header: "ID",
      render: (r) => (
        <span className="font-mono karya-caption">{r.emp_code}</span>
      ),
    },
    {
      key: "full_name",
      header: "Name",
      render: (r) => <span className="font-medium">{r.full_name}</span>,
    },
    {
      key: "designation",
      header: "Designation",
      render: (r) => r.designation_name,
    },
    { key: "dept", header: "Department", render: (r) => r.dept_name },
    { key: "branch", header: "Branch", render: (r) => r.branch_name },
    { key: "email", header: "Work Email", render: (r) => r.work_email },
  ];

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <PageHeader
            title="ESS & Policies"
            description="Announcements, policies, HR queries, and the employee directory."
          />
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setProfOpen(true)}
            >
              <ShieldCheck className="h-4 w-4" />
              <span>Request Bank/PAN Change</span>
            </Button>
            <Button size="sm" onClick={() => setQueryOpen(true)}>
              <MessageSquarePlus className="h-4 w-4" />
              <span>New HR Query</span>
            </Button>
          </div>
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            {
              id: "policies",
              label: "Announcements & Policies",
              count: policiesQ.data?.length ?? 0,
            },
            {
              id: "queries",
              label: "HR Queries",
              count: queriesQ.data?.length ?? 0,
            },
            {
              id: "requests",
              label: "My Requests",
              count: myReqsQ.data?.length ?? 0,
            },
            { id: "directory", label: "Directory" },
          ]}
        />

        {tab === "policies" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card className="space-y-4 p-6">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-[16px] font-semibold">
                  <Megaphone className="h-4 w-4 text-[var(--karya-brand)]" />
                  <span>Announcements</span>
                </h2>
                {canPublish && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setAnnOpen(true)}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Publish</span>
                  </Button>
                )}
              </div>
              <div className="space-y-3">
                {(announcementsQ.data ?? []).length === 0 ? (
                  <p className="py-6 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No active company announcements.
                  </p>
                ) : (
                  (announcementsQ.data ?? []).map((ann) => (
                    <div
                      key={ann.id}
                      className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3.5"
                    >
                      <div className="font-semibold text-[16px] leading-6">
                        {ann.title}
                      </div>
                      <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                        {ann.content}
                      </p>
                    </div>
                  ))
                )}
              </div>
            </Card>

            <Card className="space-y-4 p-6">
              <div className="flex items-center justify-between">
                <h2 className="text-[16px] font-semibold">
                  Policies & SOP Library
                </h2>
                {canPublish && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setPolOpen(true)}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Add Policy</span>
                  </Button>
                )}
              </div>
              <div className="space-y-3">
                {(policiesQ.data ?? []).length === 0 ? (
                  <p className="py-6 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No policies uploaded yet.
                  </p>
                ) : (
                  (policiesQ.data ?? []).map((pol) => (
                    <div
                      key={pol.id}
                      className="flex items-start justify-between gap-3 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3.5"
                    >
                      <div>
                        <div className="font-semibold text-[16px] leading-6">
                          {pol.title}{" "}
                          <span className="karya-caption font-normal text-[var(--karya-text-muted)]">
                            {pol.version_label}
                          </span>
                        </div>
                        <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                          {pol.content_or_s3_key}
                        </p>
                      </div>
                      {pol.requires_ack &&
                        (pol.acknowledged ? (
                          <StatusBadge tone="success">Acknowledged</StatusBadge>
                        ) : (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => ackPolicyMut.mutate(pol.id)}
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            <span>Acknowledge</span>
                          </Button>
                        ))}
                    </div>
                  ))
                )}
              </div>
            </Card>
          </div>
        )}

        {tab === "queries" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(queriesQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No HR queries submitted yet.
              </div>
            ) : (
              (queriesQ.data ?? []).map((q) => (
                <button
                  key={q.id}
                  type="button"
                  onClick={() => setActiveQuery(q)}
                  className="flex w-full items-center justify-between px-4 py-4 text-left hover:bg-[var(--karya-bg-subtle)]"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono karya-caption text-[var(--karya-text-muted)]">
                        {q.ticket_no}
                      </span>
                      <span className="font-medium text-[16px] leading-6">
                        {q.subject}
                      </span>
                    </div>
                    <div className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                      {q.emp_name} • {formatLabel(q.category)} •{" "}
                      {q.messages.length} message(s)
                    </div>
                  </div>
                  <StatusBadge tone={statusTone[q.status] ?? "neutral"}>
                    {formatLabel(q.status)}
                  </StatusBadge>
                </button>
              ))
            )}
          </Card>
        )}

        {tab === "requests" && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(myReqsQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                You have no submitted leave, attendance, profile, or exit
                requests yet.
              </div>
            ) : (
              (myReqsQ.data ?? []).map((req) => (
                <div
                  key={req.request_id}
                  className="flex items-center justify-between px-4 py-4"
                >
                  <div>
                    <div className="font-medium text-[16px] leading-6">
                      {req.title}
                    </div>
                    <div className="karya-caption text-[var(--karya-text-secondary)]">
                      {formatLabel(req.category)} • {req.subtitle}
                    </div>
                  </div>
                  <StatusBadge tone={statusTone[req.status] ?? "neutral"}>
                    {formatLabel(req.status)}
                  </StatusBadge>
                </div>
              ))
            )}
          </Card>
        )}

        {tab === "directory" && (
          <div className="space-y-3">
            <div className="max-w-sm">
              <Input
                label="Search Directory"
                placeholder="Name, Emp ID, Department or Branch..."
                value={dirSearch}
                onChange={(e) => setDirSearch(e.target.value)}
              />
            </div>
            <DataTable
              columns={dirCols}
              rows={directoryQ.data ?? []}
              rowKey={(r) => r.id}
              isLoading={directoryQ.isLoading}
              emptyTitle="No matching colleagues"
              emptyDescription="Try searching by another name, department, or branch."
            />
          </div>
        )}
      </div>

      {/* Drawers */}
      <Drawer
        open={annOpen}
        onClose={() => setAnnOpen(false)}
        title="Publish Announcement"
      >
        <div className="space-y-4">
          <Input
            label="Title"
            required
            value={annTitle}
            onChange={(e) => setAnnTitle(e.target.value)}
          />
          <Input
            label="Announcement Message"
            required
            value={annContent}
            onChange={(e) => setAnnContent(e.target.value)}
          />
          <Button
            loading={createAnnMut.isPending}
            onClick={() => createAnnMut.mutate()}
          >
            Publish to Organization
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={polOpen}
        onClose={() => setPolOpen(false)}
        title="Add Policy / SOP"
      >
        <div className="space-y-4">
          <Input
            label="Policy Title"
            required
            value={polTitle}
            onChange={(e) => setPolTitle(e.target.value)}
          />
          <Input
            label="Summary or Document Link"
            required
            value={polContent}
            onChange={(e) => setPolContent(e.target.value)}
          />
          <Button
            loading={createPolMut.isPending}
            onClick={() => createPolMut.mutate()}
          >
            Save & Require Acknowledgment
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={queryOpen}
        onClose={() => setQueryOpen(false)}
        title="Submit HR Query Ticket"
      >
        <div className="space-y-4">
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Category
            </label>
            <select
              value={queryCategory}
              onChange={(e) => setQueryCategory(e.target.value)}
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="payroll">Payroll & Payslip</option>
              <option value="leave">Leave Balance</option>
              <option value="attendance">Attendance</option>
              <option value="policy">Policy Clarification</option>
              <option value="documents">Documents & Letters</option>
              <option value="general">General HR</option>
            </select>
          </div>
          <Input
            label="Subject"
            required
            value={querySubject}
            onChange={(e) => setQuerySubject(e.target.value)}
          />
          <Input
            label="Details"
            required
            value={queryMsg}
            onChange={(e) => setQueryMsg(e.target.value)}
          />
          <Button
            loading={createQueryMut.isPending}
            onClick={() => createQueryMut.mutate()}
          >
            Submit Ticket
          </Button>
        </div>
      </Drawer>

      <Drawer
        open={Boolean(activeQuery)}
        onClose={() => setActiveQuery(null)}
        title={
          activeQuery
            ? `${activeQuery.ticket_no}: ${activeQuery.subject}`
            : "Query"
        }
      >
        {activeQuery && (
          <div className="space-y-4">
            <div className="space-y-2.5">
              {activeQuery.messages.map((m, i) => (
                <div
                  key={i}
                  className="rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] p-3 text-[16px] leading-6"
                >
                  <div className="font-semibold karya-caption">
                    {m.sender_name}
                  </div>
                  <div className="mt-1 text-[var(--karya-text-secondary)]">
                    {m.message}
                  </div>
                </div>
              ))}
            </div>
            <Input
              label="Reply"
              placeholder="Write a reply..."
              value={replyText}
              onChange={(e) => setReplyText(e.target.value)}
            />
            <div className="flex gap-2">
              <Button
                loading={replyQueryMut.isPending}
                onClick={() => replyQueryMut.mutate(activeQuery.id)}
              >
                Send Reply
              </Button>
              {canManageHr && activeQuery.status !== "resolved" && (
                <Button
                  variant="secondary"
                  loading={resolveQueryMut.isPending}
                  onClick={() => resolveQueryMut.mutate(activeQuery.id)}
                >
                  Mark Resolved
                </Button>
              )}
            </div>
          </div>
        )}
      </Drawer>

      <Drawer
        open={profOpen}
        onClose={() => setProfOpen(false)}
        title="Approval-Gated Sensitive Profile Change"
        description="Bank Account, PAN, and Legal Name edits require HR verification before taking effect."
      >
        <div className="space-y-4">
          <div className="flex flex-col gap-2">
            <label className="text-[16px] leading-6 font-medium">
              Field Group
            </label>
            <select
              value={fieldGroup}
              onChange={(e) =>
                setFieldGroup(
                  e.target.value as "bank_account" | "pan" | "legal_name",
                )
              }
              className="h-10 rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[16px] leading-6"
            >
              <option value="bank_account">Bank Account & IFSC</option>
              <option value="pan">PAN Number</option>
              <option value="legal_name">Legal Name</option>
            </select>
          </div>
          <Input
            label={
              fieldGroup === "bank_account"
                ? "New Bank Account Number"
                : fieldGroup === "pan"
                  ? "New PAN"
                  : "First Name"
            }
            required
            value={propVal1}
            onChange={(e) => setPropVal1(e.target.value)}
          />
          {fieldGroup !== "pan" && (
            <Input
              label={
                fieldGroup === "bank_account" ? "Bank IFSC Code" : "Last Name"
              }
              required
              value={propVal2}
              onChange={(e) => setPropVal2(e.target.value)}
            />
          )}
          <Button
            loading={submitProfileChangeMut.isPending}
            onClick={() => submitProfileChangeMut.mutate()}
          >
            Submit for HR Approval
          </Button>
        </div>
      </Drawer>
    </AppShell>
  );
}
