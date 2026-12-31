"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

export interface TabItem {
  id: string;
  label: string;
  count?: number;
}

export function Tabs({
  items,
  activeId,
  onChange,
  className,
}: {
  items: TabItem[];
  activeId: string;
  onChange: (id: string) => void;
  className?: string;
}) {
  return (
    <div
      role="tablist"
      className={cn(
        "flex items-center gap-2 overflow-x-auto border-b border-[var(--karya-border-default)]",
        className,
      )}
    >
      {items.map((tab) => {
        const active = tab.id === activeId;
        return (
          <button
            key={tab.id}
            role="tab"
            type="button"
            aria-selected={active}
            onClick={() => onChange(tab.id)}
            className={cn(
              "inline-flex min-h-12 shrink-0 items-center gap-2 border-b-2 px-4 text-[16px] leading-6 font-medium transition-colors duration-[180ms] ease-[cubic-bezier(0.2,0.8,0.2,1)] md:min-h-10",
              active
                ? "border-[var(--karya-brand)] text-[var(--karya-brand)]"
                : "border-transparent text-[var(--karya-text-secondary)] hover:text-[var(--karya-text-primary)]",
            )}
          >
            <span>{tab.label}</span>
            {typeof tab.count === "number" && (
              <span className="karya-caption rounded-full bg-[var(--karya-bg-subtle)] px-2 py-1 tabular-nums text-[var(--karya-text-secondary)]">
                {tab.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
