"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  ArrowUpRight,
  BookMarked,
  Send,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatLabel } from "@/lib/format-label";

interface PolicyCitation {
  policy_id: string;
  title: string;
  version_label: string;
  category: string;
  excerpt: string;
}

interface DataPreviewRow {
  label: string;
  detail: string;
  badge: string | null;
  href: string | null;
}

interface AskResponse {
  conversation_id: string;
  message_id: string;
  intent_code: string;
  guardrail_status:
    "allowed" | "blocked_injection" | "blocked_high_impact" | "blocked_rbac";
  redacted_prompt: string;
  answer_markdown: string;
  citations: PolicyCitation[];
  data_rows: DataPreviewRow[];
  suggested_followups: string[];
}

export function CopilotDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const pathname = usePathname();
  const { token, me } = useAuth();
  const { pushToast } = useToast();

  const [prompt, setPrompt] = React.useState("");
  const [conversationId, setConversationId] = React.useState<string | null>(
    null,
  );
  const [lastExchange, setLastExchange] = React.useState<AskResponse | null>(
    null,
  );

  const contextModule = React.useMemo(() => {
    const seg = (pathname ?? "/dashboard").split("/").filter(Boolean)[0];
    return seg || "general";
  }, [pathname]);

  const promptsQ = useQuery({
    queryKey: ["ai", "prompts", me?.tenant_id],
    enabled: Boolean(open && token),
    queryFn: () => apiFetch<string[]>("/ai/prompts", { token }),
  });

  const askMut = useMutation({
    mutationFn: (text: string) =>
      apiFetch<AskResponse>("/ai/copilot/ask", {
        method: "POST",
        token,
        body: JSON.stringify({
          prompt: text,
          conversation_id: conversationId,
          context_module: contextModule,
        }),
      }),
    onSuccess: (res) => {
      setConversationId(res.conversation_id);
      setLastExchange(res);
      setPrompt("");
    },
    onError: (err: unknown) => {
      pushToast({
        tone: "danger",
        title:
          err instanceof ApiError ? err.message : "AI Co-Pilot request failed.",
      });
    },
  });

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title="KaryaHR AI Co-Pilot"
      description={`Context: /${contextModule} • RBAC-scoped • PII-masked • Zero autonomous mutations`}
    >
      <div className="flex flex-col gap-4">
        <div className="flex items-center justify-between rounded-[var(--karya-radius-sm)] bg-[var(--karya-bg-subtle)] px-3 py-2 karya-caption">
          <span className="flex items-center gap-2 text-[var(--karya-text-secondary)]">
            <Sparkles className="h-3.5 w-3.5 text-[var(--karya-brand)]" />
            <span>Need charts, CSV exports, or announcement drafts?</span>
          </span>
          <Link
            href="/ai"
            onClick={onClose}
            className="inline-flex items-center gap-1 font-medium text-[var(--karya-brand)] hover:underline"
          >
            <span>Open AI Co-Pilot</span>
            <ArrowUpRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <div className="space-y-2">
          <div className="karya-caption font-semibold uppercase tracking-wider text-[var(--karya-text-muted)]">
            Suggested Prompts for Your Role
          </div>
          <div className="flex flex-wrap gap-2">
            {(promptsQ.data ?? []).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => askMut.mutate(p)}
                disabled={askMut.isPending}
                className="rounded-full border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 py-1 text-left karya-caption text-[var(--karya-text-secondary)] hover:border-[var(--karya-brand)] hover:text-[var(--karya-brand)]"
              >
                {p}
              </button>
            ))}
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (prompt.trim().length >= 3) askMut.mutate(prompt);
          }}
          className="flex items-end gap-2"
        >
          <div className="flex-1">
            <Input
              label="Ask KaryaHR AI"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Ask about leave policies, expiring docs, pending approvals..."
            />
          </div>
          <Button
            type="submit"
            loading={askMut.isPending}
            disabled={prompt.trim().length < 3}
          >
            <Send className="h-3.5 w-3.5" />
            <span>Ask</span>
          </Button>
        </form>

        {lastExchange && (
          <div className="space-y-3 rounded-[var(--karya-radius-md)] border border-[var(--karya-border-default)] p-3.5 text-[16px] leading-6">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono karya-caption text-[var(--karya-text-muted)]">
                intent: {lastExchange.intent_code}
              </span>
              <StatusBadge
                tone={
                  lastExchange.guardrail_status === "allowed"
                    ? "success"
                    : "danger"
                }
              >
                {formatLabel(lastExchange.guardrail_status)}
              </StatusBadge>
            </div>

            {lastExchange.guardrail_status !== "allowed" && (
              <div className="flex items-center gap-2 rounded bg-red-50/80 px-3 py-2 karya-caption text-red-900">
                <ShieldAlert className="h-4 w-4 shrink-0" />
                <span>
                  Guardrail Enforced — Action blocked &amp; recorded in Audit
                  Trail.
                </span>
              </div>
            )}

            <p className="whitespace-pre-line leading-relaxed text-[var(--karya-text-primary)]">
              {lastExchange.answer_markdown}
            </p>

            {lastExchange.citations.length > 0 && (
              <div className="space-y-2 border-t border-[var(--karya-border-default)] pt-3">
                <div className="flex items-center gap-2 karya-caption font-semibold text-[var(--karya-text-secondary)]">
                  <BookMarked className="h-3.5 w-3.5 text-[var(--karya-brand)]" />
                  <span>Verified Policy Sources</span>
                </div>
                {lastExchange.citations.map((c) => (
                  <Link
                    key={c.policy_id}
                    href="/ess"
                    onClick={onClose}
                    className="block rounded bg-[var(--karya-bg-subtle)] p-2 karya-caption hover:border-[var(--karya-brand)]"
                  >
                    <div className="font-medium">
                      {c.title} ({c.version_label})
                    </div>
                    <div className="mt-1 line-clamp-2 text-[var(--karya-text-secondary)]">
                      {c.excerpt}
                    </div>
                  </Link>
                ))}
              </div>
            )}

            {lastExchange.data_rows.length > 0 && (
              <div className="max-h-56 divide-y divide-[var(--karya-border-default)] overflow-y-auto rounded border border-[var(--karya-border-default)]">
                {lastExchange.data_rows.map((r, idx) => (
                  <div
                    key={`${r.label}-${idx}`}
                    className="flex items-center justify-between gap-2 px-3 py-2 karya-caption"
                  >
                    <div>
                      <div className="font-medium">{r.label}</div>
                      <div className="text-[var(--karya-text-secondary)]">
                        {r.detail}
                      </div>
                    </div>
                    {r.href && (
                      <Link
                        href={r.href}
                        onClick={onClose}
                        className="shrink-0 font-medium text-[var(--karya-brand)] hover:underline"
                      >
                        Open
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </Drawer>
  );
}
