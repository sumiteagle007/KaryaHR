"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Card } from "@/components/ui/card";
import { KpiCard } from "@/components/ui/kpi-card";
import { PageHeader, PageShell } from "@/components/ui/page-header";
import { StatusBadge } from "@/components/ui/badge";
import { Buildings, CurrencyInr, UsersThree } from "@phosphor-icons/react";

interface OwnerSummary {
  membership_id: string;
  full_name: string;
  email: string;
  access_locked: boolean;
}

interface WorkspaceSummary {
  tenant_id: string;
  name: string;
  slug: string;
  status: string;
  access_locked: boolean;
  plan_name: string | null;
  billed_seats: number;
  subscription_amount_inr: string;
  employee_active: number;
  employee_inactive: number;
  employee_all: number;
  owners: OwnerSummary[];
}

interface Overview {
  workspaces_total: number;
  workspaces_trial: number;
  workspaces_active: number;
  workspaces_disabled: number;
  workspaces_deleted: number;
  employees_active: number;
  employees_inactive: number;
  employees_all: number;
  login_accounts: number;
  subscription_amount_inr: string;
  workspaces: WorkspaceSummary[];
}

export default function PlatformOverviewPage() {
  const { token } = useAuth();
  const overviewQ = useQuery({
    queryKey: ["platform", "overview", token],
    enabled: Boolean(token),
    queryFn: () => apiFetch<Overview>("/platform/console/overview", { token }),
  });

  const data = overviewQ.data;

  return (
    <PageShell>
      <PageHeader
        title="Platform Console"
        description="Monitor every KaryaHR workspace, owner, and subscription from one place."
      />
      {overviewQ.isLoading && (
        <p className="text-[16px] leading-6 text-[var(--karya-text-muted)]">
          Loading overview…
        </p>
      )}
      {overviewQ.isError && (
        <p className="text-[16px] leading-6 text-[var(--karya-danger-fg)]">
          Unable to load the Platform Console overview.
        </p>
      )}
      {data && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard
              label="Workspaces"
              value={data.workspaces_total}
              hint={`${data.workspaces_disabled} disabled`}
              icon={<Buildings size={20} />}
            />
            <KpiCard
              label="Trial / Active"
              value={`${data.workspaces_trial} / ${data.workspaces_active}`}
              hint={`${data.workspaces_deleted} deleted`}
              icon={<Buildings size={20} />}
            />
            <KpiCard
              label="Employees"
              value={data.employees_all}
              hint={`${data.employees_active} active · ${data.employees_inactive} inactive`}
              icon={<UsersThree size={20} />}
            />
            <KpiCard
              label="Subscription amount"
              value={`₹${data.subscription_amount_inr}`}
              hint={`${data.login_accounts} login accounts`}
              icon={<CurrencyInr size={20} />}
            />
          </div>
          <Card>
            <h2 className="mb-3 text-[16px] leading-6 font-semibold">
              Workspaces and owners
            </h2>
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-[16px] leading-6">
                <thead className="karya-caption text-[var(--karya-text-muted)]">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Workspace</th>
                    <th className="py-2 pr-3 font-medium">Owners</th>
                    <th className="py-2 pr-3 font-medium">Employees</th>
                    <th className="py-2 pr-3 font-medium">Plan</th>
                    <th className="py-2 pr-3 font-medium">Amount</th>
                    <th className="py-2 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.workspaces.map((ws) => (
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
                            {owner.access_locked ? " · locked" : ""}
                          </div>
                        ))}
                      </td>
                      <td className="py-2 pr-3">
                        {ws.employee_all} all · {ws.employee_active} active ·{" "}
                        {ws.employee_inactive} inactive
                      </td>
                      <td className="py-2 pr-3">{ws.plan_name ?? "—"}</td>
                      <td className="py-2 pr-3">
                        ₹{ws.subscription_amount_inr}
                      </td>
                      <td className="py-2">
                        <StatusBadge
                          tone={
                            ws.access_locked
                              ? "danger"
                              : ws.status === "deleted"
                                ? "neutral"
                                : "success"
                          }
                        >
                          {ws.access_locked ? "disabled" : ws.status}
                        </StatusBadge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </PageShell>
  );
}
