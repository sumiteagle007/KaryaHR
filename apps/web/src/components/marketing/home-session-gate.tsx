"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { readAccessTokenType, useAuth } from "@/lib/auth-context";
import { Skeleton } from "@/components/ui/skeleton";

export function HomeSessionGate() {
  const router = useRouter();
  const { token, isLoading } = useAuth();

  useEffect(() => {
    if (!isLoading && token) {
      router.replace(readAccessTokenType(token) === "platform_access" ? "/platform" : "/dashboard");
    }
  }, [token, isLoading, router]);

  if (isLoading || !token) {
    return null;
  }

  return (
    <main className="fixed inset-0 z-50 flex min-h-screen items-center justify-center bg-[#12082a] p-6">
      <div className="w-full max-w-sm space-y-3">
        <Skeleton className="h-8 w-40 bg-white/10" />
        <Skeleton className="h-24 w-full bg-white/10" />
      </div>
    </main>
  );
}
