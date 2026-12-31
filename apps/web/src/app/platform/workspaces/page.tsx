"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageHeader, PageShell } from "@/components/ui/page-header";
import { StatusBadge } from "@/components/ui/badge";

interface WorkspaceSummary {
  tenant_id: string;
  name: string;
  slug: string;
  status: string;
  access_locked: boolean;
  plan_name: string | null;
  subscription_amount_inr: string;
  employee_all: number;
  employee_active: number;
  employee_inactive: number;
  owners: Array<{ membership_id: string; full_name: string; email: string }>;
  last_activity_at: string | null;
}

export default function PlatformWorkspacesPage() {
  const { token } = useAuth();
  const listQ = useQuery({
    queryKey: ["platform", "workspaces", token],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<WorkspaceSummary[]>("/platform/console/workspaces", { token }),
  });

  return (
    <PageShell>
      <PageHeader
        title="Workspaces"
        description="Owners, employee counts, status, plan, and subscription amount for every KaryaHR workspace."
        actions={
          <Link href="/signup">
            <Button>Create workspace</Button>
          </Link>
        }
      />
      <Card>
        <div className="overflow-x-auto">
          <table className="min-w-full text-left text-[16px] leading-6">
            <thead className="karya-caption text-[var(--karya-text-muted)]">
              <tr>
                <th className="py-2 pr-3 font-medium">Workspace</th>
                <th className="py-2 pr-3 font-medium">Owners</th>
                <th className="py-2 pr-3 font-medium">Employees</th>
                <th className="py-2 pr-3 font-medium">Plan</th>
                <th className="py-2 pr-3 font-medium">Amount</th>
                <th className="py-2 pr-3 font-medium">Last activity</th>
                <th className="py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {(listQ.data ?? []).map((ws) => (
                <tr
                  key={ws.tenant_id}
                  className="border-t border-[var(--karya-border-default)]"
                >
                  <td className="py-2 pr-3">
                    <Link
                      href={`/platform/workspaces/${ws.tenant_id}`}
                      className="font-medium text-[var(--karya-brand)]"
                    >
                      {ws.name}
                    </Link>
                    <div className="karya-caption text-[var(--karya-text-muted)]">
                      {ws.slug}
                    </div>
                  </td>
                  <td className="py-2 pr-3">
                    {ws.owners.map((owner) => (
                      <div key={owner.membership_id}>
                        {owner.full_name} · {owner.email}
                      </div>
                    ))}
                  </td>
                  <td className="py-2 pr-3">
                    {ws.employee_all} / {ws.employee_active} active /{" "}
                    {ws.employee_inactive} inactive
                  </td>
                  <td className="py-2 pr-3">{ws.plan_name ?? "—"}</td>
                  <td className="py-2 pr-3">₹{ws.subscription_amount_inr}</td>
                  <td className="py-2 pr-3">
                    {ws.last_activity_at
                      ? new Date(ws.last_activity_at).toLocaleString()
                      : "—"}
                  </td>
                  <td className="py-2">
                    <StatusBadge tone={ws.access_locked ? "danger" : "success"}>
                      {ws.access_locked ? "disabled" : ws.status}
                    </StatusBadge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </PageShell>
  );
}
