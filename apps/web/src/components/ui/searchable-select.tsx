"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

export interface SearchableOption {
  id: string;
  label: string;
  keywords?: string;
}

export function SearchableSelect({
  label,
  value,
  options,
  onChange,
  placeholder = "Search...",
  required = false,
  disabled = false,
  emptyText = "No matches",
}: {
  label: string;
  value: string;
  options: SearchableOption[];
  onChange: (id: string) => void;
  placeholder?: string;
  required?: boolean;
  disabled?: boolean;
  emptyText?: string;
}) {
  const [query, setQuery] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const selected = options.find((option) => option.id === value);
  const filtered = options.filter((option) => {
    const haystack = `${option.label} ${option.keywords ?? ""}`.toLowerCase();
    return haystack.includes(query.trim().toLowerCase());
  });

  return (
    <div className="relative flex flex-col gap-1.5">
      <label className="text-[13px] font-medium text-[var(--karya-text-primary)]">
        {label}
        {required && (
          <span className="ml-1 text-[var(--karya-danger-fg)]" aria-hidden="true">
            *
          </span>
        )}
      </label>
      <div className="relative w-full">
        <input
          value={open ? query : selected?.label ?? ""}
          placeholder={placeholder}
          required={required && !value}
          disabled={disabled}
          aria-label={label}
          onFocus={() => {
            setOpen(true);
            setQuery("");
          }}
          onChange={(event) => {
            setQuery(event.target.value);
            setOpen(true);
          }}
          onBlur={() => {
            window.setTimeout(() => setOpen(false), 120);
          }}
          className={cn(
            "h-10 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] px-3 text-[14px]",
            disabled && "opacity-60",
            !required && value && "pr-16"
          )}
        />
        {!required && value && !disabled && (
          <button
            type="button"
            className="absolute right-2 top-1/2 -translate-y-1/2 text-[12px] text-[var(--karya-text-secondary)]"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              onChange("");
              setQuery("");
              setOpen(false);
            }}
          >
            Clear
          </button>
        )}
      </div>
      {open && !disabled && (
        <ul className="absolute top-full z-20 mt-1 max-h-48 w-full overflow-y-auto rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-bg-surface)] shadow-sm">
          {filtered.length === 0 ? (
            <li className="px-3 py-2 text-[13px] text-[var(--karya-text-muted)]">{emptyText}</li>
          ) : (
            filtered.map((option) => (
              <li key={option.id}>
                <button
                  type="button"
                  className="w-full px-3 py-2 text-left text-[13px] hover:bg-[var(--karya-bg-subtle)]"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => {
                    onChange(option.id);
                    setOpen(false);
                    setQuery("");
                  }}
                >
                  {option.label}
                </button>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
