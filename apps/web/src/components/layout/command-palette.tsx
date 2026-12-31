"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import { apiFetch } from "@/lib/api-client";
import { useAuth, type AuthMe } from "@/lib/auth-context";
import { filterNavForUser } from "@/config/navigation";

interface GlobalSearchHit {
  kind: "employee" | "policy" | "announcement" | "report";
  id: string;
  title: string;
  subtitle: string;
  href: string;
}

interface GlobalSearchResponse {
  query: string;
  hits: GlobalSearchHit[];
}

export function CommandPalette({
  open,
  onClose,
  me,
}: {
  open: boolean;
  onClose: () => void;
  me: AuthMe | null;
}) {
  const router = useRouter();
  const { token } = useAuth();
  const [query, setQuery] = React.useState("");

  React.useEffect(() => {
    if (open) setQuery("");
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const trimmed = query.trim();
  const searchQ = useQuery({
    queryKey: ["global-search", me?.tenant_id, trimmed],
    enabled: Boolean(open && token && trimmed.length >= 2),
    queryFn: () =>
      apiFetch<GlobalSearchResponse>(
        `/reports/search?q=${encodeURIComponent(trimmed)}`,
        {
          token,
        },
      ),
  });

  const permissions = new Set(me?.permissions ?? []);
  const actions = [
    {
      id: "punch",
      label: "Punch In",
      href: "/attendance",
      show: permissions.has("attendance.view"),
    },
    {
      id: "break",
      label: "Start Break",
      href: "/breaks",
      show: permissions.has("attendance.view"),
    },
    {
      id: "leave",
      label: "Apply Leave",
      href: "/leave",
      show: permissions.has("leave.view"),
    },
  ].filter((action) => action.show);

  const go = (href: string) => {
    onClose();
    router.push(href);
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--karya-scrim)] px-4 pt-24"
      onClick={onClose}
    >
      <Command
        label="Command palette"
        className="karya-glass-2 w-full max-w-lg overflow-hidden rounded-[var(--karya-radius-md)]"
        onClick={(event) => event.stopPropagation()}
      >
        <Command.Input
          autoFocus
          value={query}
          onValueChange={setQuery}
          placeholder="Search pages, employees, actions..."
          className="h-12 w-full border-b border-[var(--karya-border-default)] bg-transparent px-4 text-[16px] leading-6 outline-none"
        />
        <Command.List className="max-h-80 overflow-y-auto p-2">
          <Command.Empty className="px-3 py-6 text-center text-[16px] leading-6 text-[var(--karya-text-muted)]">
            No authorized destinations match “{query}”.
          </Command.Empty>
          <Command.Group heading="Actions">
            {actions.map((action) => (
              <Command.Item
                key={action.id}
                value={action.label}
                onSelect={() => go(action.href)}
                className="min-h-12 cursor-pointer rounded-[var(--karya-radius-sm)] px-3 py-2 text-[16px] leading-6 aria-selected:bg-[var(--karya-bg-subtle)] md:min-h-10"
              >
                {action.label}
              </Command.Item>
            ))}
          </Command.Group>
          {(searchQ.data?.hits ?? []).length > 0 && (
            <Command.Group heading="Workspace">
              {(searchQ.data?.hits ?? []).map((hit) => (
                <Command.Item
                  key={`${hit.kind}-${hit.id}`}
                  value={`${hit.title} ${hit.subtitle}`}
                  onSelect={() => go(hit.href)}
                  className="min-h-12 cursor-pointer rounded-[var(--karya-radius-sm)] px-3 py-2 text-[16px] leading-6 aria-selected:bg-[var(--karya-bg-subtle)] md:min-h-10"
                >
                  <div className="font-medium">{hit.title}</div>
                  <div className="karya-caption text-[var(--karya-text-muted)]">
                    {hit.subtitle}
                  </div>
                </Command.Item>
              ))}
            </Command.Group>
          )}
          <Command.Group heading="Pages">
            {filterNavForUser(me).map((item) => (
              <Command.Item
                key={item.id}
                value={item.label}
                onSelect={() => go(item.href)}
                className="min-h-12 cursor-pointer rounded-[var(--karya-radius-sm)] px-3 py-2 text-[16px] leading-6 aria-selected:bg-[var(--karya-bg-subtle)] md:min-h-10"
              >
                {item.label}
              </Command.Item>
            ))}
          </Command.Group>
        </Command.List>
      </Command>
    </div>
  );
}
