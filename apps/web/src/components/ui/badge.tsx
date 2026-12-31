import * as React from "react";
import { cn } from "@/lib/utils";

export type BadgeTone = "success" | "warning" | "danger" | "info" | "neutral";

const toneStyles: Record<BadgeTone, string> = {
  success:
    "bg-[var(--karya-success-bg)] text-[var(--karya-success-fg)] border-[var(--karya-success-border)]",
  warning:
    "bg-[var(--karya-warning-bg)] text-[var(--karya-warning-fg)] border-[var(--karya-warning-border)]",
  danger:
    "bg-[var(--karya-danger-bg)] text-[var(--karya-danger-fg)] border-[var(--karya-danger-border)]",
  info: "bg-[var(--karya-info-bg)] text-[var(--karya-info-fg)] border-[var(--karya-info-border)]",
  neutral:
    "bg-[var(--karya-bg-subtle)] text-[var(--karya-text-secondary)] border-[var(--karya-border-default)]",
};

const toneDot: Record<BadgeTone, string> = {
  success: "bg-[var(--karya-success-fg)]",
  warning: "bg-[var(--karya-warning-fg)]",
  danger: "bg-[var(--karya-danger-fg)]",
  info: "bg-[var(--karya-info-fg)]",
  neutral: "bg-[var(--karya-text-muted)]",
};

export function StatusBadge({
  tone = "neutral",
  children,
  className,
}: {
  tone?: BadgeTone;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "karya-caption inline-flex items-center gap-2 rounded-full border px-2 py-1",
        toneStyles[tone],
        className,
      )}
    >
      <span
        className={cn("h-1.5 w-1.5 shrink-0 rounded-full", toneDot[tone])}
        aria-hidden="true"
      />
      <span>{children}</span>
    </span>
  );
}
