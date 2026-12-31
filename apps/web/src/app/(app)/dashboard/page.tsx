"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  CalendarX,
  FingerprintSimple,
  Tray,
  UsersThree,
} from "@phosphor-icons/react";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatLabel } from "@/lib/format-label";
import { AppShell } from "@/components/layout/app-shell";
import { EmployeeHome } from "@/components/dashboard/employee-home";
import { StatusBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { KpiCard } from "@/components/ui/kpi-card";
import { LoadingSkeleton } from "@/components/ui/loading-skeleton";
import { PageShell } from "@/components/ui/page-header";

interface LeaveBalanceSummary {
  leave_type_id: string;
  leave_code: string;
  leave_name: string;
  available: string;
}

interface TodayAttItem {
  status: string;
  worked_mins: number;
}

interface AnnouncementItem {
  id: string;
  title: string;
  content: string;
  is_pinned: boolean;
  published_at: string;
}

interface EmployeePageSummary {
  total: number;
}

interface InboxSummary {
  items: Array<{ id: string }>;
}

interface TeamToday {
  present_count: number;
  total_direct_reports: number;
}

const CHECKLIST_LINKS: Record<string, string> = {
  legal_entity: "/org",
  org_policies: "/org",
  employee_import: "/employees",
  dry_run_payroll: "/payroll",
};

export default function DashboardPage() {
  const router = useRouter();
  const { token, me, isLoading } = useAuth();
  const [checklistOpen, setChecklistOpen] = React.useState(true);

  React.useEffect(() => {
    if (!isLoading && !token) {
      router.replace("/login/employee");
    }
  }, [isLoading, token, router]);

  const permSet = React.useMemo(() => new Set(me?.permissions ?? []), [me]);
  const hasNonSelfRole = Boolean(
    me?.role_codes.some((role) => role !== "employee"),
  );
  const canViewDirectory = hasNonSelfRole && permSet.has("emp.view");
  const canViewInbox = [
    "leave.approve",
    "attendance.approve",
    "payroll.run.approve",
    "expense.approve",
    "emp.approve",
    "exit.approve",
    "recruitment.approve",
    "performance.approve",
  ].some((permission) => permSet.has(permission));

  const empSummaryQ = useQuery({
    queryKey: ["dashboard", "employees-count", me?.tenant_id],
    enabled: Boolean(token && canViewDirectory),
    queryFn: () =>
      apiFetch<EmployeePageSummary>("/employees?page=1&page_size=1", { token }),
  });

  const leaveBalancesQ = useQuery({
    queryKey: ["dashboard", "leave-balances", me?.tenant_id],
    enabled: Boolean(token && permSet.has("leave.view")),
    queryFn: () =>
      apiFetch<LeaveBalanceSummary[]>("/leave/balances", { token }),
  });

  const teamTodayQ = useQuery({
    queryKey: ["attendance", "team-today", me?.tenant_id],
    enabled: Boolean(
      token && me?.employee_id && permSet.has("attendance.view"),
    ),
    queryFn: () => apiFetch<TeamToday>("/attendance/team-today", { token }),
  });

  const todayAttQ = useQuery({
    queryKey: ["attendance", "today", me?.tenant_id],
    enabled: Boolean(
      token && me?.employee_id && permSet.has("attendance.view"),
    ),
    queryFn: () => apiFetch<TodayAttItem>("/attendance/today", { token }),
  });

  const inboxQ = useQuery({
    queryKey: ["dashboard", "inbox", me?.tenant_id],
    enabled: Boolean(token && canViewInbox),
    queryFn: () => apiFetch<InboxSummary>("/inbox", { token }),
  });

  const announcementsQ = useQuery({
    queryKey: ["dashboard", "announcements", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<AnnouncementItem[]>("/ess/announcements", { token }),
  });

  if (isLoading || !me) {
    return (
      <AppShell>
        <LoadingSkeleton />
      </AppShell>
    );
  }

  const totalLeaveAvailable = (leaveBalancesQ.data ?? []).reduce(
    (sum, balance) => sum + (Number(balance.available) || 0),
    0,
  );
  const completed = me.setup_checklist.filter((item) => item.completed).length;
  const totalSteps = me.setup_checklist.length;
  const progress =
    totalSteps === 0 ? 0 : Math.round((completed / totalSteps) * 100);

  return (
    <AppShell>
      <PageShell>
        <EmployeeHome />

        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
          <KpiCard
            label="Today’s attendance"
            value={
              todayAttQ.data
                ? formatLabel(todayAttQ.data.status)
                : me.employee_id
                  ? "Not punched"
                  : "Unlinked"
            }
            hint={
              todayAttQ.data
                ? `${(todayAttQ.data.worked_mins / 60).toFixed(1)} hrs logged today`
                : "Open attendance"
            }
            href="/attendance"
            domain="time"
            icon={<FingerprintSimple size={20} weight="regular" />}
          />
          <KpiCard
            label="Available paid leave"
            value={`${totalLeaveAvailable.toFixed(1)} days`}
            hint={
              (leaveBalancesQ.data ?? [])
                .map((balance) => `${balance.leave_code}: ${balance.available}`)
                .join(" · ") || "View leave ledger"
            }
            href="/leave"
            domain="absence"
            icon={<CalendarX size={20} weight="regular" />}
          />
          <KpiCard
            label={
              teamTodayQ.data && teamTodayQ.data.total_direct_reports > 0
                ? "Team attendance"
                : "Employees"
            }
            value={
              teamTodayQ.data && teamTodayQ.data.total_direct_reports > 0
                ? `${teamTodayQ.data.present_count} / ${teamTodayQ.data.total_direct_reports}`
                : canViewDirectory
                  ? (empSummaryQ.data?.total ?? "—")
                  : "—"
            }
            hint={
              teamTodayQ.data && teamTodayQ.data.total_direct_reports > 0
                ? "Present today"
                : "Open directory"
            }
            href={canViewDirectory ? "/employees" : "/attendance"}
            domain="core"
            icon={<UsersThree size={20} weight="regular" />}
          />
          <KpiCard
            label="Pending action items"
            value={canViewInbox ? (inboxQ.data?.items.length ?? 0) : 0}
            hint={canViewInbox ? "Open task inbox" : "No approval queue"}
            href={canViewInbox ? "/inbox" : "/ess"}
            domain="core"
            icon={<Tray size={20} weight="regular" />}
          />
        </div>

        <div className="grid gap-4 lg:grid-cols-12 lg:gap-6">
          <Card className="lg:col-span-7">
            <div className="flex items-center justify-between">
              <h2 className="karya-section-title">Announcements</h2>
              <Link
                href="/ess"
                className="karya-caption text-[var(--karya-brand)] hover:underline"
              >
                View all
              </Link>
            </div>
            <div className="mt-3">
              {(announcementsQ.data ?? []).length === 0 ? (
                <EmptyState
                  title="No announcements"
                  description="Company updates will appear here when HR publishes them."
                />
              ) : (
                <div className="divide-y divide-[var(--karya-border-default)]">
                  {(announcementsQ.data ?? []).slice(0, 3).map((item) => (
                    <div key={item.id} className="py-3">
                      <div className="flex items-center gap-2">
                        <span className="text-[16px] leading-6 font-medium">
                          {item.title}
                        </span>
                        {item.is_pinned && (
                          <StatusBadge tone="info">Pinned</StatusBadge>
                        )}
                      </div>
                      <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                        {item.content}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>

          {hasNonSelfRole && (
            <Card className="lg:col-span-5">
              <div
                id="checklist"
                className="flex items-start justify-between gap-3"
              >
                <div>
                  <h2 className="karya-section-title">Workspace readiness</h2>
                  <p className="karya-caption mt-1 tabular-nums text-[var(--karya-text-secondary)]">
                    {completed} of {totalSteps} · {progress}%
                  </p>
                </div>
                <button
                  type="button"
                  className="karya-caption text-[var(--karya-brand)]"
                  onClick={() => setChecklistOpen((open) => !open)}
                >
                  {checklistOpen ? "Collapse" : "Expand"}
                </button>
              </div>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-[var(--karya-bg-subtle)]">
                <div
                  className="h-full rounded-full bg-[var(--karya-brand)]"
                  style={{ width: `${progress}%` }}
                />
              </div>
              {checklistOpen && (
                <ul className="mt-3 divide-y divide-[var(--karya-border-default)]">
                  {me.setup_checklist.map((item) => (
                    <li key={item.id}>
                      <Link
                        href={CHECKLIST_LINKS[item.id] ?? "/org"}
                        className="flex min-h-12 items-center justify-between gap-3 py-3"
                      >
                        <span className="text-[16px] leading-6 font-medium">
                          {item.title}
                        </span>
                        <StatusBadge
                          tone={item.completed ? "success" : "warning"}
                        >
                          {item.completed ? "Ready" : formatLabel(item.phase)}
                        </StatusBadge>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
        </div>
      </PageShell>
    </AppShell>
  );
}
