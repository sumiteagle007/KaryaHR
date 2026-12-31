"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { generateId } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader, PageShell } from "@/components/ui/page-header";
import { formatLabel } from "@/lib/format-label";

interface TaskInboxItem {
  task_id: string;
  instance_id: string | null;
  category: "approval" | "probation" | "document_verification";
  entity_type: string;
  entity_id: string;
  title: string;
  subtitle: string;
  priority: "critical" | "high" | "medium";
  due_at: string;
  is_overdue: boolean;
  aging_label: string;
  can_bulk_approve: boolean;
}

interface TaskInboxResponse {
  items: TaskInboxItem[];
  total: number;
  overdue_count: number;
}

const prioTone: Record<TaskInboxItem["priority"], BadgeTone> = {
  critical: "danger",
  high: "warning",
  medium: "info",
};

export default function InboxPage() {
  const router = useRouter();
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [tab, setTab] = React.useState("all");
  const [entityFilter, setEntityFilter] = React.useState<string | null>(null);
  const [selected, setSelected] = React.useState<Record<string, boolean>>({});
  const [rejectRemarks, setRejectRemarks] = React.useState<
    Record<string, string>
  >({});
  const [activeId, setActiveId] = React.useState<string | null>(null);

  React.useEffect(() => {
    const type = new URLSearchParams(window.location.search).get("type");
    if (
      type === "leave_request" ||
      type === "attendance_regularization" ||
      type === "od_request"
    ) {
      setEntityFilter(type);
      setTab("approvals");
    }
  }, []);

  const inboxQ = useQuery({
    queryKey: ["inbox", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<TaskInboxResponse>("/inbox", { token }),
  });

  const decideMutation = useMutation({
    mutationFn: ({
      instanceId,
      decision,
      remarks,
    }: {
      instanceId: string;
      decision: "approve" | "reject";
      remarks?: string;
    }) =>
      apiFetch(`/inbox/${instanceId}/decision`, {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({ decision, remarks }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["inbox"] });
      pushToast({ tone: "success", title: "Decision recorded" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Decision failed",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const bulkMutation = useMutation({
    mutationFn: (instanceIds: string[]) =>
      apiFetch("/inbox/bulk-approve", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({ instance_ids: instanceIds }),
      }),
    onSuccess: () => {
      setSelected({});
      void queryClient.invalidateQueries({ queryKey: ["inbox"] });
      pushToast({ tone: "success", title: "Selected approvals completed" });
    },
  });

  const allItems = inboxQ.data?.items ?? [];
  const filtered = allItems.filter((item) => {
    if (entityFilter && item.entity_type !== entityFilter) return false;
    if (tab === "approvals") return item.category === "approval";
    if (tab === "hr_alerts") return item.category !== "approval";
    return true;
  });

  const selectedIds = Object.entries(selected)
    .filter(([, checked]) => checked)
    .map(([id]) => id);
  const activeItem =
    filtered.find((item) => item.task_id === activeId) ?? filtered[0] ?? null;

  const filterTabs = [
    { id: "all", label: "All" },
    { id: "leave_request", label: "Leave" },
    { id: "od_request", label: "OD" },
    { id: "attendance_regularization", label: "Regularization" },
    { id: "production", label: "Production" },
    { id: "asset", label: "Assets" },
  ];

  return (
    <AppShell>
      <PageShell>
        <PageHeader
          title={
            entityFilter === "leave_request"
              ? "Leave Approval"
              : entityFilter === "attendance_regularization"
                ? "Regularization Approval"
                : entityFilter === "od_request"
                  ? "OD Days Approval"
                  : "Task Inbox"
          }
          description={
            entityFilter
              ? "Approve or reject the requests waiting for you."
              : "Approvals, overdue items, and pending verifications."
          }
          actions={
            selectedIds.length > 0 ? (
              <Button
                loading={bulkMutation.isPending}
                onClick={() => bulkMutation.mutate(selectedIds)}
              >
                Approve selected ({selectedIds.length})
              </Button>
            ) : undefined
          }
        />

        <div className="flex gap-2 overflow-x-auto pb-1">
          {filterTabs.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                if (item.id === "all") {
                  setEntityFilter(null);
                  setTab("all");
                } else {
                  setEntityFilter(item.id);
                  setTab("all");
                }
              }}
              className={`min-h-12 shrink-0 rounded-full border px-3 text-[16px] leading-6 ${
                (item.id === "all" && !entityFilter) || entityFilter === item.id
                  ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)] text-[var(--karya-brand)]"
                  : "border-[var(--karya-border-default)] text-[var(--karya-text-secondary)]"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            { id: "all", label: "All Tasks", count: allItems.length },
            {
              id: "approvals",
              label: "Approvals",
              count: allItems.filter((i) => i.category === "approval").length,
            },
            {
              id: "hr_alerts",
              label: "Probation & Docs",
              count: allItems.filter((i) => i.category !== "approval").length,
            },
          ]}
        />

        {inboxQ.isLoading ? (
          <div className="space-y-3">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            title="You are all caught up"
            description="There are no pending tasks in this queue."
          />
        ) : (
          <div className="grid gap-4 lg:grid-cols-[minmax(0,22rem)_1fr]">
            <div className="space-y-2">
              {filtered.map((item) => (
                <button
                  key={item.task_id}
                  type="button"
                  onClick={() => setActiveId(item.task_id)}
                  className={`flex w-full items-start gap-3 rounded-xl border p-3 text-left ${
                    activeItem?.task_id === item.task_id
                      ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)]"
                      : "border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)]"
                  }`}
                >
                  {item.can_bulk_approve && item.instance_id && (
                    <input
                      type="checkbox"
                      aria-label={`Select ${item.title}`}
                      checked={Boolean(selected[item.instance_id])}
                      onChange={(event) =>
                        setSelected((prev) => ({
                          ...prev,
                          [item.instance_id as string]: event.target.checked,
                        }))
                      }
                      onClick={(event) => event.stopPropagation()}
                      className="mt-1 h-4 w-4 accent-[var(--karya-brand)]"
                    />
                  )}
                  <span className="min-w-0">
                    <span className="block text-[16px] leading-6 font-semibold">
                      {item.title}
                    </span>
                    <span className="mt-1 block karya-caption text-[var(--karya-text-secondary)]">
                      {item.subtitle}
                    </span>
                  </span>
                </button>
              ))}
            </div>

            {activeItem && (
              <Card>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="karya-section-title">{activeItem.title}</h2>
                  <StatusBadge tone={prioTone[activeItem.priority]}>
                    {activeItem.aging_label}
                  </StatusBadge>
                  <StatusBadge tone="neutral">
                    {formatLabel(activeItem.entity_type)}
                  </StatusBadge>
                </div>
                <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                  {activeItem.subtitle}
                </p>
                {activeItem.instance_id ? (
                  <div className="mt-4 space-y-3">
                    <input
                      placeholder="Rejection remarks"
                      value={rejectRemarks[activeItem.instance_id] ?? ""}
                      onChange={(event) =>
                        setRejectRemarks((prev) => ({
                          ...prev,
                          [activeItem.instance_id as string]:
                            event.target.value,
                        }))
                      }
                      className="h-10 w-full rounded-lg border border-[var(--karya-border-default)] px-3 text-[16px] leading-6"
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="outline"
                        onClick={() =>
                          decideMutation.mutate({
                            instanceId: activeItem.instance_id as string,
                            decision: "reject",
                            remarks:
                              rejectRemarks[activeItem.instance_id as string] ||
                              "Rejected",
                          })
                        }
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        Reject
                      </Button>
                      <Button
                        onClick={() =>
                          decideMutation.mutate({
                            instanceId: activeItem.instance_id as string,
                            decision: "approve",
                          })
                        }
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        Approve
                      </Button>
                    </div>
                  </div>
                ) : (
                  <Button
                    className="mt-4"
                    variant="outline"
                    onClick={() =>
                      router.push(
                        activeItem.entity_type === "employee"
                          ? `/employees/${activeItem.entity_id}`
                          : "/employees",
                      )
                    }
                  >
                    Open record
                  </Button>
                )}
              </Card>
            )}
          </div>
        )}
      </PageShell>
    </AppShell>
  );
}
