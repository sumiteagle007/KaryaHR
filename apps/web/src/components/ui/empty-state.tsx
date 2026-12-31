import * as React from "react";
import { Tray } from "@phosphor-icons/react";
import { cn } from "@/lib/utils";

export function EmptyState({
  title,
  description,
  action,
  icon,
  className,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center rounded-[var(--karya-radius-md)] border border-dashed border-[var(--karya-border-default)] bg-transparent px-6 py-10 text-center",
        className,
      )}
    >
      <span className="mb-3 inline-flex h-12 w-12 items-center justify-center rounded-full bg-[var(--karya-bg-subtle)] text-[var(--karya-text-secondary)]">
        {icon ?? <Tray size={20} weight="regular" aria-hidden="true" />}
      </span>
      <p className="karya-title text-[var(--karya-text-primary)]">{title}</p>
      <p className="mt-2 max-w-md text-[16px] leading-6 text-[var(--karya-text-secondary)]">
        {description}
      </p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
