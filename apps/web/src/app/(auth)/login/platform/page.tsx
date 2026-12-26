"use client";

import * as React from "react";
import { useSearchParams } from "next/navigation";
import { LoginForm } from "@/components/auth/login-form";

function PlatformLoginInner() {
  const search = useSearchParams();
  const initialError =
    search.get("error") === "console"
      ? "The Platform Console could not be opened. Sign in again."
      : null;
  return <LoginForm mode="platform" initialError={initialError} />;
}

export default function PlatformLoginPage() {
  return (
    <React.Suspense fallback={null}>
      <PlatformLoginInner />
    </React.Suspense>
  );
}
