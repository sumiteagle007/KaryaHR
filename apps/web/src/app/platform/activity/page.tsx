"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Card } from "@/components/ui/card";
import { PageHeader, PageShell } from "@/components/ui/page-header";

interface ActivityItem {
  id: string;
  source: string;
  tenant_name: string | null;
  action: string;
  entity_type: string;
  created_at: string;
}

export default function PlatformActivityPage() {
  const { token } = useAuth();
  const activityQ = useQuery({
    queryKey: ["platform", "activity", token],
    enabled: Boolean(token),
    queryFn: () =>
      apiFetch<ActivityItem[]>("/platform/console/activity", { token }),
  });

  return (
    <PageShell>
      <PageHeader
        title="Activity"
        description="Recent platform and workspace actions across KaryaHR."
      />
      <Card>
        <div className="divide-y divide-[var(--karya-border-default)]">
          {(activityQ.data ?? []).length === 0 && (
            <p className="py-4 text-[16px] leading-6 text-[var(--karya-text-muted)]">
              No activity recorded yet.
            </p>
          )}
          {(activityQ.data ?? []).map((item) => (
            <div
              key={`${item.source}-${item.id}`}
              className="py-3 text-[16px] leading-6"
            >
              <div className="font-medium">{item.action}</div>
              <div className="karya-caption text-[var(--karya-text-muted)]">
                {item.tenant_name ?? "Platform"} · {item.entity_type} ·{" "}
                {item.source} · {new Date(item.created_at).toLocaleString()}
              </div>
            </div>
          ))}
        </div>
      </Card>
    </PageShell>
  );
}
