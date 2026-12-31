"use client";

import * as React from "react";
import { Toaster, toast } from "sonner";

export type ToastTone = "success" | "error" | "danger" | "warning" | "info";

export interface ToastItem {
  id: string;
  tone: ToastTone;
  title: string;
  description?: string;
}

interface ToastContextValue {
  pushToast: (item: Omit<ToastItem, "id">) => void;
}

const ToastContext = React.createContext<ToastContextValue | null>(null);

type GlobalToastListener = (item: Omit<ToastItem, "id">) => void;
let globalToastListener: GlobalToastListener | null = null;

function showToast(item: Omit<ToastItem, "id">) {
  const options = { description: item.description };
  if (item.tone === "success") toast.success(item.title, options);
  else if (item.tone === "warning") toast.warning(item.title, options);
  else if (item.tone === "info") toast.info(item.title, options);
  else toast.error(item.title, options);
}

export function emitGlobalToast(item: Omit<ToastItem, "id">): void {
  if (globalToastListener) globalToastListener(item);
  else showToast(item);
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const pushToast = React.useCallback((item: Omit<ToastItem, "id">) => {
    showToast(item);
  }, []);

  React.useEffect(() => {
    globalToastListener = pushToast;
    return () => {
      if (globalToastListener === pushToast) {
        globalToastListener = null;
      }
    };
  }, [pushToast]);

  return (
    <ToastContext.Provider value={{ pushToast }}>
      {children}
      <Toaster
        position="top-right"
        richColors={false}
        closeButton
        toastOptions={{
          className:
            "karya-glass-2 text-[16px] leading-6 text-[var(--karya-text-primary)]",
        }}
      />
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = React.useContext(ToastContext);
  if (!ctx) {
    throw new Error("useToast must be used within ToastProvider");
  }
  return ctx;
}
