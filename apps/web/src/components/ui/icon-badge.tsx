import * as React from "react";
import { cn } from "@/lib/utils";

export type IconDomain = "core" | "talent" | "time" | "absence" | "ops";
export type IconBadgeSize = "nav" | "kpi";

const domainClass: Record<IconDomain, string> = {
  core: "bg-[var(--karya-domain-core-bg)] text-[var(--karya-domain-core-fg)]",
  talent:
    "bg-[var(--karya-domain-talent-bg)] text-[var(--karya-domain-talent-fg)]",
  time: "bg-[var(--karya-domain-time-bg)] text-[var(--karya-domain-time-fg)]",
  absence:
    "bg-[var(--karya-domain-absence-bg)] text-[var(--karya-domain-absence-fg)]",
  ops: "bg-[var(--karya-domain-ops-bg)] text-[var(--karya-domain-ops-fg)]",
};

export function IconBadge({
  domain = "core",
  size = "kpi",
  active = false,
  className,
  children,
}: {
  domain?: IconDomain;
  size?: IconBadgeSize;
  active?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-[var(--karya-radius-sm)]",
        size === "nav" ? "h-8 w-8" : "h-10 w-10",
        active
          ? "bg-[var(--karya-brand-solid)] text-white"
          : domainClass[domain],
        className,
      )}
    >
      {children}
    </span>
  );
}
