"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, FileBarChart2, History } from "lucide-react";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";
import { PageHeader } from "@/components/ui/page-header";

interface ReportCatalogItem {
  code: string;
  name: string;
  category: string;
  description: string;
  requires_payroll_access: boolean;
}

interface ReportPreview {
  code: string;
  name: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  total_rows: number;
  generated_at: string;
}

interface ActivityLogEntry {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  created_at: string;
}

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

export default function ReportsPage() {
  const { token, me } = useAuth();
  const { pushToast } = useToast();

  const canExport = Boolean(me?.permissions.includes("reports.export"));
  const canViewAudit = Boolean(me?.permissions.includes("audit.view"));

  const [tab, setTab] = React.useState("library");
  const [selectedCode, setSelectedCode] = React.useState("");
  const [dateFrom, setDateFrom] = React.useState("");
  const [dateTo, setDateTo] = React.useState("");

  const catalogQ = useQuery({
    queryKey: ["reports", "catalog", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<ReportCatalogItem[]>("/reports/catalog", { token }),
  });

  React.useEffect(() => {
    if (!selectedCode && catalogQ.data && catalogQ.data.length > 0) {
      setSelectedCode(catalogQ.data[0].code);
    }
  }, [catalogQ.data, selectedCode]);

  const qs = React.useMemo(() => {
    const p = new URLSearchParams();
    if (dateFrom) p.set("date_from", dateFrom);
    if (dateTo) p.set("date_to", dateTo);
    const s = p.toString();
    return s ? `?${s}` : "";
  }, [dateFrom, dateTo]);

  const previewQ = useQuery({
    queryKey: ["reports", "preview", selectedCode, qs],
    enabled: Boolean(token && selectedCode && tab === "library"),
    queryFn: () =>
      apiFetch<ReportPreview>(`/reports/${selectedCode}${qs}`, { token }),
  });

  const activityQ = useQuery({
    queryKey: ["reports", "activity", me?.tenant_id],
    enabled: Boolean(token && canViewAudit && tab === "activity"),
    queryFn: () =>
      apiFetch<ActivityLogEntry[]>("/reports/activity?limit=100", { token }),
  });

  async function handleExportCsv() {
    if (!token || !selectedCode) return;
    const res = await fetch(`${API_BASE}/reports/${selectedCode}/export${qs}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Export blocked or failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${selectedCode}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Reports"
          description="Workforce, attendance, leave, payroll, and statutory registers."
        />

        <Tabs
          activeId={tab}
          onChange={setTab}
          items={[
            {
              id: "library",
              label: "Standard Report Library",
              count: catalogQ.data?.length ?? 0,
            },
            ...(canViewAudit
              ? [{ id: "activity", label: "Immutable Activity Log" }]
              : []),
          ]}
        />

        {tab === "library" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="space-y-2 lg:col-span-4">
              {(catalogQ.data ?? []).map((rep) => (
                <button
                  key={rep.code}
                  type="button"
                  onClick={() => setSelectedCode(rep.code)}
                  className={`w-full rounded-[var(--karya-radius-md)] border p-3.5 text-left transition-colors ${
                    rep.code === selectedCode
                      ? "border-[var(--karya-brand)] bg-[var(--karya-brand-soft)]/40"
                      : "border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] hover:bg-[var(--karya-bg-subtle)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 font-medium text-[16px] leading-6">
                      <FileBarChart2 className="h-4 w-4 text-[var(--karya-brand)]" />
                      <span>{rep.name}</span>
                    </span>
                    <StatusBadge tone="neutral">
                      {formatLabel(rep.category)}
                    </StatusBadge>
                  </div>
                  <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                    {rep.description}
                  </p>
                </button>
              ))}
            </div>

            <div className="space-y-4 lg:col-span-8">
              <Card className="p-4">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:items-end">
                  <Input
                    label="Date From"
                    type="date"
                    value={dateFrom}
                    onChange={(e) => setDateFrom(e.target.value)}
                  />
                  <Input
                    label="Date To"
                    type="date"
                    value={dateTo}
                    onChange={(e) => setDateTo(e.target.value)}
                  />
                  {canExport && (
                    <Button
                      variant="secondary"
                      className="h-10"
                      onClick={() => void handleExportCsv()}
                    >
                      <Download className="h-4 w-4" />
                      <span>Export CSV</span>
                    </Button>
                  )}
                </div>
              </Card>

              <Card className="overflow-x-auto">
                <div className="flex items-center justify-between border-b border-[var(--karya-border-default)] px-4 py-3">
                  <span className="font-semibold text-[16px] leading-6">
                    {previewQ.data?.name ?? "Report Preview"}
                  </span>
                  <span className="tabular-nums karya-caption text-[var(--karya-text-muted)]">
                    {previewQ.data?.total_rows ?? 0} row(s)
                  </span>
                </div>
                {previewQ.data && previewQ.data.rows.length > 0 ? (
                  <table className="w-full text-left text-[16px] leading-6">
                    <thead className="border-b border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] karya-caption text-[var(--karya-text-secondary)]">
                      <tr>
                        {previewQ.data.columns.map((c) => (
                          <th key={c} className="px-4 py-3 font-medium">
                            {formatLabel(c)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--karya-border-default)]">
                      {previewQ.data.rows.map((row, idx) => (
                        <tr
                          key={idx}
                          className="hover:bg-[var(--karya-bg-subtle)]/60"
                        >
                          {previewQ.data.columns.map((c) => (
                            <td
                              key={c}
                              className="whitespace-nowrap px-4 py-3 tabular-nums"
                            >
                              {String(row[c] ?? "")}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                    No records match the selected filters.
                  </div>
                )}
              </Card>
            </div>
          </div>
        )}

        {tab === "activity" && canViewAudit && (
          <Card className="divide-y divide-[var(--karya-border-default)]">
            {(activityQ.data ?? []).length === 0 ? (
              <div className="p-8 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
                No audit activity recorded yet.
              </div>
            ) : (
              (activityQ.data ?? []).map((ev) => (
                <div
                  key={ev.id}
                  className="flex items-center justify-between px-4 py-3 text-[16px] leading-6"
                >
                  <div className="flex items-center gap-3">
                    <History className="h-4 w-4 text-[var(--karya-text-muted)]" />
                    <div>
                      <span className="font-mono karya-caption font-medium">
                        {ev.action}
                      </span>
                      <span className="ml-2 karya-caption text-[var(--karya-text-secondary)]">
                        ({ev.entity_type})
                      </span>
                    </div>
                  </div>
                  <span className="tabular-nums karya-caption text-[var(--karya-text-muted)]">
                    {new Date(ev.created_at).toLocaleString()}
                  </span>
                </div>
              ))
            )}
          </Card>
        )}
      </div>
    </AppShell>
  );
}
