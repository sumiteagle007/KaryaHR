"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { generateId } from "@/lib/utils";
import { formatLabel } from "@/lib/format-label";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";

interface SupportGrant {
  id: string;
  tenant_id: string;
  access_level: "read_only" | "edit";
  reason: string;
  expires_at: string;
  revoked_at: string | null;
  created_at: string;
}

export function SupportAccessPanel() {
  const { token, me } = useAuth();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [reason, setReason] = React.useState("");
  const [accessLevel, setAccessLevel] = React.useState<"read_only" | "edit">(
    "read_only",
  );
  const [durationHours, setDurationHours] = React.useState<4 | 24>(4);
  const [mfaCode, setMfaCode] = React.useState("");
  const canManageSupport = Boolean(
    me?.permissions.includes("support_access.view"),
  );

  const grantsQuery = useQuery({
    queryKey: ["support-access", me?.tenant_id],
    enabled: Boolean(token && canManageSupport),
    queryFn: () => apiFetch<SupportGrant[]>("/support-access", { token }),
  });

  const createGrant = useMutation({
    mutationFn: () =>
      apiFetch<SupportGrant>("/support-access", {
        method: "POST",
        token,
        idempotencyKey: generateId(),
        body: JSON.stringify({
          access_level: accessLevel,
          duration_hours: durationHours,
          reason,
          mfa_code: accessLevel === "edit" ? mfaCode : undefined,
        }),
      }),
    onSuccess: () => {
      setReason("");
      void queryClient.invalidateQueries({
        queryKey: ["support-access", me?.tenant_id],
      });
      pushToast({ tone: "success", title: "Temporary support access granted" });
    },
    onError: (err) => {
      pushToast({
        tone: "error",
        title: "Could not grant support access",
        description: err instanceof ApiError ? err.message : undefined,
      });
    },
  });

  const revokeGrant = useMutation({
    mutationFn: (grantId: string) =>
      apiFetch<SupportGrant>(`/support-access/${grantId}`, {
        method: "DELETE",
        token,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["support-access", me?.tenant_id],
      });
      pushToast({
        tone: "success",
        title: "Support access revoked immediately",
      });
    },
  });

  if (!canManageSupport) return null;

  return (
    <Card>
      <div id="support-access">
        <h2 className="karya-section-title">Support access</h2>
        <p className="mt-1 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
          Temporary, read-only diagnostic access for platform support. Disabled
          by default.
        </p>
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (reason.trim().length >= 5) createGrant.mutate();
        }}
        className="mt-4 grid gap-3 md:grid-cols-4"
      >
        <div className="md:col-span-2">
          <Input
            label="Support ticket or reason"
            required
            minLength={5}
            placeholder="Verify payroll tax mapping"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </div>
        <div className="flex flex-col gap-2">
          <label
            htmlFor="access_level"
            className="text-[16px] leading-6 font-medium"
          >
            Access level
          </label>
          <select
            id="access_level"
            value={accessLevel}
            onChange={(event) =>
              setAccessLevel(event.target.value as "read_only" | "edit")
            }
            className="h-10 karya-glass-1 rounded-[var(--karya-radius-sm)] px-3 text-[16px] leading-6"
          >
            <option value="read_only">Read only</option>
            <option value="edit">Edit, fully audited</option>
          </select>
        </div>
        <div className="flex items-end gap-2">
          <select
            aria-label="Duration"
            value={durationHours}
            onChange={(event) =>
              setDurationHours(Number(event.target.value) as 4 | 24)
            }
            className="h-10 karya-glass-1 rounded-[var(--karya-radius-sm)] px-2 text-[16px] leading-6"
          >
            <option value={4}>4 hours</option>
            <option value={24}>24 hours</option>
          </select>
          <Button
            type="submit"
            loading={createGrant.isPending}
            disabled={
              reason.trim().length < 5 ||
              (accessLevel === "edit" && mfaCode.trim().length < 6)
            }
          >
            Grant
          </Button>
        </div>
        {accessLevel === "edit" && (
          <div className="md:col-span-2">
            <Input
              label="Authenticator code"
              required
              minLength={6}
              maxLength={8}
              placeholder="Owner MFA code required for edit access"
              value={mfaCode}
              onChange={(event) => setMfaCode(event.target.value)}
            />
          </div>
        )}
      </form>

      <div className="mt-5">
        {grantsQuery.isLoading ? (
          <Skeleton className="h-20 w-full" />
        ) : (grantsQuery.data ?? []).length === 0 ? (
          <EmptyState
            title="No support grants"
            description="Platform administrators cannot view this workspace until you grant temporary access."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[16px] leading-6">
              <thead className="border-b border-[var(--karya-border-default)] bg-[var(--karya-bg-subtle)] karya-caption uppercase tracking-wider text-[var(--karya-text-secondary)]">
                <tr>
                  <th className="px-3 py-3">Level</th>
                  <th className="px-3 py-3">Reason</th>
                  <th className="px-3 py-3">Expires</th>
                  <th className="px-3 py-3">Status</th>
                  <th className="px-3 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--karya-border-default)]">
                {(grantsQuery.data ?? []).map((grant) => {
                  const active =
                    !grant.revoked_at &&
                    new Date(grant.expires_at) > new Date();
                  return (
                    <tr key={grant.id}>
                      <td className="px-3 py-3">
                        {formatLabel(grant.access_level)}
                      </td>
                      <td className="px-3 py-3">{grant.reason}</td>
                      <td className="px-3 py-3 tabular-nums">
                        {new Date(grant.expires_at).toLocaleString()}
                      </td>
                      <td className="px-3 py-3">
                        <StatusBadge tone={active ? "success" : "neutral"}>
                          {grant.revoked_at
                            ? "Revoked"
                            : active
                              ? "Active"
                              : "Expired"}
                        </StatusBadge>
                      </td>
                      <td className="px-3 py-3 text-right">
                        {active && (
                          <Button
                            variant="destructive"
                            size="sm"
                            loading={revokeGrant.isPending}
                            onClick={() => revokeGrant.mutate(grant.id)}
                          >
                            Revoke
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}
