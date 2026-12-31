"use client";

import * as React from "react";
import { useParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { PageHeader, PageShell } from "@/components/ui/page-header";
import { StatusBadge } from "@/components/ui/badge";
import { useToast } from "@/components/ui/toast";

interface Person {
  employee_id: string | null;
  membership_id: string | null;
  identity_id: string | null;
  full_name: string;
  email: string;
  employee_status: string | null;
  role_codes: string[];
  is_owner: boolean;
  has_login: boolean;
  access_locked: boolean;
  lock_scope: string | null;
  no_login_message: string | null;
}

interface WorkspaceDetail {
  tenant_id: string;
  name: string;
  slug: string;
  status: string;
  access_locked: boolean;
  deletion_status: string | null;
  plan_name: string | null;
  billed_seats: number;
  subscription_amount_inr: string;
  employee_active: number;
  employee_inactive: number;
  employee_all: number;
  only_owner_locked: boolean;
  people: Person[];
  roles: Array<{ code: string; name: string }>;
  retention_until: string | null;
  export_completed_at: string | null;
}

export default function PlatformWorkspaceDetailPage() {
  const params = useParams<{ id: string }>();
  const tenantId = params.id;
  const { token } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [reason, setReason] = React.useState("Temporary platform access lock");
  const [confirmSlug, setConfirmSlug] = React.useState("");
  const [roleDrafts, setRoleDrafts] = React.useState<Record<string, string>>(
    {},
  );

  const detailQ = useQuery({
    queryKey: ["platform", "workspace", tenantId, token],
    enabled: Boolean(token && tenantId),
    queryFn: () =>
      apiFetch<WorkspaceDetail>(`/platform/console/workspaces/${tenantId}`, {
        token,
      }),
  });

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["platform"] });
  };

  const run = useMutation({
    mutationFn: async (work: () => Promise<unknown>) => work(),
    onSuccess: async () => {
      await refresh();
    },
    onError: (err) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError
            ? err.message
            : "Action could not be completed.",
      });
    },
  });

  const ws = detailQ.data;

  const downloadExport = async () => {
    if (!token) return;
    const res = await fetch(
      `${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1"}/platform/console/workspaces/${tenantId}/export.zip`,
      { headers: { Authorization: `Bearer ${token}` }, credentials: "include" },
    );
    if (!res.ok) {
      pushToast({ tone: "danger", title: "Export failed." });
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${ws?.slug ?? "workspace"}-takeout.zip`;
    link.click();
    URL.revokeObjectURL(url);
    await refresh();
    pushToast({ tone: "success", title: "Workspace export downloaded" });
  };

  return (
    <PageShell>
      <PageHeader
        title={ws?.name ?? "Workspace"}
        description={
          ws
            ? `${ws.slug} · ${ws.plan_name ?? "No plan"} · ₹${ws.subscription_amount_inr}`
            : "Loading workspace"
        }
        status={
          ws ? (
            <StatusBadge tone={ws.access_locked ? "danger" : "success"}>
              {ws.access_locked ? "disabled" : ws.status}
            </StatusBadge>
          ) : null
        }
      />
      {detailQ.isError && (
        <p className="text-[16px] leading-6 text-[var(--karya-danger-fg)]">
          Unable to load this workspace.
        </p>
      )}
      {ws && (
        <>
          {ws.only_owner_locked && (
            <Card>
              <p className="text-[16px] leading-6 text-[var(--karya-warning-fg)]">
                Every owner of this workspace is locked. You can still reopen
                access from this console.
              </p>
            </Card>
          )}
          <Card>
            <div className="flex flex-col gap-3 md:flex-row md:items-end">
              <div className="flex-1">
                <Input
                  label="Lock reason"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
              {ws.access_locked ? (
                <Button
                  onClick={() =>
                    run.mutate(() =>
                      apiFetch(
                        `/platform/console/workspaces/${tenantId}/enable`,
                        { method: "POST", token },
                      ),
                    )
                  }
                >
                  Enable workspace
                </Button>
              ) : (
                <Button
                  variant="destructive"
                  onClick={() =>
                    run.mutate(() =>
                      apiFetch(
                        `/platform/console/workspaces/${tenantId}/disable`,
                        {
                          method: "POST",
                          token,
                          body: JSON.stringify({ reason }),
                        },
                      ),
                    )
                  }
                >
                  Disable workspace
                </Button>
              )}
            </div>
            <p className="mt-3 karya-caption text-[var(--karya-text-muted)]">
              Disable is an access lock only. Employee records, roles, payroll,
              attendance, leave, and documents stay unchanged. Enabling the
              workspace does not clear a separate owner or employee lock.
            </p>
          </Card>

          <Card>
            <h2 className="mb-3 text-[16px] leading-6 font-semibold">People</h2>
            <div className="space-y-4">
              {ws.people.map((person) => (
                <div
                  key={`${person.employee_id ?? person.membership_id}`}
                  className="rounded-lg border border-[var(--karya-border-default)] p-3"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="font-medium">{person.full_name}</p>
                    <span className="karya-caption text-[var(--karya-text-muted)]">
                      {person.email}
                    </span>
                    {person.is_owner && (
                      <StatusBadge tone="info">Owner</StatusBadge>
                    )}
                    {person.access_locked && (
                      <StatusBadge tone="danger">Login disabled</StatusBadge>
                    )}
                    {person.employee_status && (
                      <StatusBadge>
                        HR status: {person.employee_status}
                      </StatusBadge>
                    )}
                  </div>
                  <p className="mt-1 karya-caption text-[var(--karya-text-muted)]">
                    Roles: {person.role_codes.join(", ") || "none"}
                  </p>
                  {person.no_login_message && (
                    <p className="mt-1 karya-caption text-[var(--karya-text-secondary)]">
                      {person.no_login_message}
                    </p>
                  )}
                  <div className="mt-3 flex flex-wrap gap-2">
                    {person.has_login &&
                      person.is_owner &&
                      person.membership_id &&
                      (person.access_locked && person.lock_scope === "owner" ? (
                        <Button
                          size="sm"
                          onClick={() =>
                            run.mutate(() =>
                              apiFetch(
                                `/platform/console/workspaces/${tenantId}/owners/${person.membership_id}/enable`,
                                { method: "POST", token },
                              ),
                            )
                          }
                        >
                          Enable owner access
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            run.mutate(() =>
                              apiFetch(
                                `/platform/console/workspaces/${tenantId}/owners/${person.membership_id}/disable`,
                                {
                                  method: "POST",
                                  token,
                                  body: JSON.stringify({ reason }),
                                },
                              ),
                            )
                          }
                        >
                          Disable owner access
                        </Button>
                      ))}
                    {person.has_login &&
                      !person.is_owner &&
                      person.employee_id &&
                      (person.access_locked ? (
                        <Button
                          size="sm"
                          onClick={() =>
                            run.mutate(() =>
                              apiFetch(
                                `/platform/console/workspaces/${tenantId}/employees/${person.employee_id}/enable`,
                                { method: "POST", token },
                              ),
                            )
                          }
                        >
                          Enable employee login
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            run.mutate(() =>
                              apiFetch(
                                `/platform/console/workspaces/${tenantId}/employees/${person.employee_id}/disable`,
                                {
                                  method: "POST",
                                  token,
                                  body: JSON.stringify({ reason }),
                                },
                              ),
                            )
                          }
                        >
                          Disable employee login
                        </Button>
                      ))}
                    {person.identity_id && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          run.mutate(() =>
                            apiFetch(
                              `/platform/console/identities/${person.identity_id}/password-reset`,
                              {
                                method: "POST",
                                token,
                              },
                            ),
                          )
                        }
                      >
                        Send password reset
                      </Button>
                    )}
                  </div>
                  {person.membership_id && (
                    <div className="mt-3 flex flex-col gap-2 md:flex-row md:items-end">
                      <div className="flex-1">
                        <Input
                          label="Role codes (comma separated)"
                          value={
                            roleDrafts[person.membership_id] ??
                            person.role_codes.join(", ")
                          }
                          onChange={(e) =>
                            setRoleDrafts((prev) => ({
                              ...prev,
                              [person.membership_id!]: e.target.value,
                            }))
                          }
                        />
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          const raw =
                            roleDrafts[person.membership_id!] ??
                            person.role_codes.join(", ");
                          const role_codes = raw
                            .split(",")
                            .map((code) => code.trim())
                            .filter(Boolean);
                          run.mutate(() =>
                            apiFetch(
                              `/platform/console/workspaces/${tenantId}/memberships/${person.membership_id}/roles`,
                              {
                                method: "POST",
                                token,
                                body: JSON.stringify({ role_codes }),
                              },
                            ),
                          );
                        }}
                      >
                        Change roles
                      </Button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </Card>

          <Card>
            <h2 className="mb-2 text-[16px] leading-6 font-semibold">
              Delete workspace
            </h2>
            <p className="mb-3 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
              Deletion requires a data export, a typed workspace slug, and a
              30-day retention period. Immediate hard delete is not available.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => void downloadExport()}>
                Export workspace data
              </Button>
            </div>
            <div className="mt-3 max-w-md">
              <Input
                label="Type the workspace slug to confirm"
                value={confirmSlug}
                onChange={(e) => setConfirmSlug(e.target.value)}
              />
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                variant="destructive"
                onClick={() =>
                  run.mutate(() =>
                    apiFetch(
                      `/platform/console/workspaces/${tenantId}/delete`,
                      {
                        method: "POST",
                        token,
                        body: JSON.stringify({
                          confirmation_slug: confirmSlug,
                        }),
                      },
                    ),
                  )
                }
              >
                Schedule deletion
              </Button>
              {ws.deletion_status === "pending_retention" && (
                <>
                  <Button
                    variant="outline"
                    onClick={() =>
                      run.mutate(() =>
                        apiFetch(
                          `/platform/console/workspaces/${tenantId}/delete/cancel`,
                          {
                            method: "POST",
                            token,
                          },
                        ),
                      )
                    }
                  >
                    Cancel deletion
                  </Button>
                  <Button
                    variant="destructive"
                    onClick={() =>
                      run.mutate(() =>
                        apiFetch(
                          `/platform/console/workspaces/${tenantId}/delete/complete`,
                          {
                            method: "POST",
                            token,
                            body: JSON.stringify({
                              confirmation_slug: confirmSlug,
                            }),
                          },
                        ),
                      )
                    }
                  >
                    Complete deletion after retention
                  </Button>
                </>
              )}
            </div>
            {ws.retention_until && (
              <p className="mt-2 karya-caption text-[var(--karya-text-muted)]">
                Retention ends {new Date(ws.retention_until).toLocaleString()}.
              </p>
            )}
            {ws.export_completed_at && (
              <p className="mt-1 karya-caption text-[var(--karya-text-muted)]">
                Last export {new Date(ws.export_completed_at).toLocaleString()}.
              </p>
            )}
          </Card>
        </>
      )}
    </PageShell>
  );
}
