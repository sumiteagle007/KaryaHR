"use client";

import * as React from "react";
import { MutationCache, QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import {
  AUTH_CHANNEL,
  ApiError,
  TOKEN_STORAGE_KEY,
  apiFetch,
  isAccessTokenFresh,
  publishLogout,
  readAccessTokenExpiryMs,
  refreshAccessToken,
  registerTokenRefreshListener,
} from "@/lib/api-client";
import { emitGlobalToast } from "@/components/ui/toast";

export interface AccountChoice {
  role_code: string;
  label: string;
}

export interface WorkspaceSummary {
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  membership_id: string;
  role_codes: string[];
  requires_mfa: boolean;
}

export interface SetupChecklistItem {
  id: string;
  title: string;
  completed: boolean;
  phase: string;
}

export interface AuthMe {
  identity_id: string;
  email: string;
  full_name: string;
  mfa_enabled: boolean;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  multi_entity_enabled: boolean;
  membership_id: string;
  employee_id: string | null;
  role_codes: string[];
  active_role?: string | null;
  accounts?: AccountChoice[];
  permissions: string[];
  sensitive_flags: string[];
  workspaces: WorkspaceSummary[];
  setup_checklist: SetupChecklistItem[];
  server_time_utc: string;
  is_platform_admin?: boolean;
}

export function readAccessTokenType(token: string | null): string | null {
  if (!token) return null;
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const normalized = payload.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
    const claims = JSON.parse(atob(padded)) as { type?: unknown };
    return typeof claims.type === "string" ? claims.type : null;
  } catch {
    return null;
  }
}

interface AuthContextValue {
  token: string | null;
  me: AuthMe | null;
  isLoading: boolean;
  setToken: (token: string | null) => void;
  switchWorkspace: (tenantId: string) => Promise<void>;
  switchAccount: (roleCode: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = React.createContext<AuthContextValue | null>(null);
const REFRESH_LEAD_MS = 2 * 60_000;

const queryClient = new QueryClient({
  mutationCache: new MutationCache({
    onError: (err, _variables, _context, mutation) => {
      if (!mutation.options.onError) {
        emitGlobalToast({
          tone: "danger",
          title: err instanceof ApiError ? err.message : "Action could not be completed.",
        });
      }
    },
  }),
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
    },
  },
});

function AuthStateProvider({ children }: { children: React.ReactNode }) {
  const [token, setTokenState] = React.useState<string | null>(null);
  const [hydrated, setHydrated] = React.useState(false);

  React.useEffect(() => {
    let cancelled = false;
    registerTokenRefreshListener((rotated) => {
      setTokenState(rotated);
      if (!rotated) {
        queryClient.clear();
      }
    });

    const channel =
      typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(AUTH_CHANNEL);
    if (channel) {
      channel.onmessage = (event: MessageEvent<{ type?: string; token?: string | null }>) => {
        if (event.data?.type !== "token") return;
        const nextToken = event.data.token ?? null;
        setTokenState(nextToken);
        if (nextToken) {
          window.sessionStorage.setItem(TOKEN_STORAGE_KEY, nextToken);
        } else {
          window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
          queryClient.clear();
        }
      };
    }

    void (async () => {
      const saved = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
      if (isAccessTokenFresh(saved)) {
        if (!cancelled) {
          setTokenState(saved);
          setHydrated(true);
        }
        return;
      }
      const outcome = await refreshAccessToken();
      if (cancelled) return;
      if (outcome.status === "refreshed") {
        setTokenState(outcome.token);
      } else if (outcome.status === "unavailable" && saved) {
        setTokenState(saved);
      } else {
        setTokenState(null);
      }
      setHydrated(true);
    })();

    return () => {
      cancelled = true;
      registerTokenRefreshListener(null);
      channel?.close();
    };
  }, []);

  const setToken = React.useCallback((nextToken: string | null) => {
    setTokenState(nextToken);
    if (nextToken) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, nextToken);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      queryClient.clear();
      publishLogout();
    }
  }, []);

  React.useEffect(() => {
    if (!token) return;
    const expiresAt = readAccessTokenExpiryMs(token);
    if (expiresAt == null) return;

    const refreshIfNeeded = () => {
      const current = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
      if (!isAccessTokenFresh(current, REFRESH_LEAD_MS)) {
        void refreshAccessToken();
      }
    };

    const delay = Math.max(5_000, expiresAt - REFRESH_LEAD_MS - Date.now());
    const timer = window.setTimeout(refreshIfNeeded, delay);
    const onVisible = () => {
      if (document.visibilityState === "visible") refreshIfNeeded();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [token]);

  const meQuery = useQuery({
    queryKey: ["auth", "me", token],
    enabled: hydrated && Boolean(token) && readAccessTokenType(token) !== "platform_access",
    queryFn: () => apiFetch<AuthMe>("/auth/me", { token }),
  });

  const switchWorkspace = React.useCallback(
    async (tenantId: string) => {
      if (!token) return;
      const res = await apiFetch<{ status: string; access_token?: string }>(
        "/auth/switch-tenant",
        {
          method: "POST",
          token,
          body: JSON.stringify({ tenant_id: tenantId }),
        }
      );
      if (res.access_token) {
        // D-024: Wipe 100% of cached Tenant-A state before switching to Tenant-B
        queryClient.clear();
        setToken(res.access_token);
      }
    },
    [token, setToken]
  );

  const switchAccount = React.useCallback(
    async (roleCode: string) => {
      if (!token) return;
      const res = await apiFetch<{ status: string; access_token?: string }>("/auth/switch-role", {
        method: "POST",
        token,
        body: JSON.stringify({ role_code: roleCode }),
      });
      if (res.access_token) {
        queryClient.clear();
        setToken(res.access_token);
      }
    },
    [token, setToken]
  );

  const logout = React.useCallback(async () => {
    try {
      await apiFetch("/auth/logout", { method: "POST", token });
    } finally {
      setToken(null);
    }
  }, [token, setToken]);

  return (
    <AuthContext.Provider
      value={{
        token,
        me: meQuery.data ?? null,
        isLoading: !hydrated || (Boolean(token) && meQuery.isLoading),
        setToken,
        switchWorkspace,
        switchAccount,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function AppProviders({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthStateProvider>{children}</AuthStateProvider>
    </QueryClientProvider>
  );
}

export function useAuth() {
  const ctx = React.useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AppProviders");
  }
  return ctx;
}
