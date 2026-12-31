"use client";

import * as React from "react";
import { Button } from "@/components/ui/button";

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  tone = "danger",
  remarkLabel,
  remarkRequired = false,
  loading = false,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "danger" | "primary";
  remarkLabel?: string;
  remarkRequired?: boolean;
  loading?: boolean;
  onConfirm: (remark: string) => void;
  onClose: () => void;
}) {
  const [remark, setRemark] = React.useState("");

  React.useEffect(() => {
    if (open) setRemark("");
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const blocked = remarkRequired && remark.trim().length === 0;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-[var(--karya-scrim)] p-4 sm:items-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
      onClick={onClose}
    >
      <div
        className="karya-glass-2 w-full max-w-md rounded-[var(--karya-radius-md)] p-6"
        onClick={(event) => event.stopPropagation()}
      >
        <h2
          id="confirm-dialog-title"
          className="karya-title text-[var(--karya-text-primary)]"
        >
          {title}
        </h2>
        <p className="mt-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]">
          {description}
        </p>
        {remarkLabel && (
          <label className="karya-caption mt-4 block text-[var(--karya-text-primary)]">
            {remarkLabel}
            <textarea
              value={remark}
              onChange={(event) => setRemark(event.target.value)}
              rows={3}
              className="mt-2 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] px-4 py-2 text-[16px] leading-6"
            />
          </label>
        )}
        <div className="mt-6 flex justify-end gap-2">
          <Button variant="outline" onClick={onClose}>
            {cancelLabel}
          </Button>
          <Button
            variant={tone === "danger" ? "destructive" : "primary"}
            loading={loading}
            disabled={blocked}
            onClick={() => onConfirm(remark.trim())}
          >
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
