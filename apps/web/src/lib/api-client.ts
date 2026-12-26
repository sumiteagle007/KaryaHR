export interface FieldError {
  field: string;
  message: string;
}

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly fieldErrors: FieldError[];
  readonly requestId?: string;

  constructor(params: {
    code: string;
    message: string;
    status: number;
    fieldErrors?: FieldError[];
    requestId?: string;
  }) {
    super(params.message);
    this.code = params.code;
    this.status = params.status;
    this.fieldErrors = params.fieldErrors ?? [];
    this.requestId = params.requestId;
  }
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
export const TOKEN_STORAGE_KEY = "karyahr_access_token";
const REFRESH_LOCK = "karyahr-refresh";
export const AUTH_CHANNEL = "karyahr-auth";

let memoryAccessToken: string | null = null;

export function readMemoryAccessToken(): string | null {
  return memoryAccessToken;
}

export function writeMemoryAccessToken(token: string | null): void {
  memoryAccessToken = token;
  if (typeof window !== "undefined") {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export type RefreshOutcome =
  | { status: "refreshed"; token: string }
  | { status: "unauthorized" }
  | { status: "unavailable" };

type TokenRefreshListener = (nextToken: string | null) => void;
let refreshListener: TokenRefreshListener | null = null;
let inflightRefresh: Promise<RefreshOutcome> | null = null;

export function registerTokenRefreshListener(listener: TokenRefreshListener | null): void {
  refreshListener = listener;
}

export function readAccessTokenExpiryMs(token: string): number | null {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const normalized = payload.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
    const claims = JSON.parse(atob(padded)) as { exp?: unknown };
    return typeof claims.exp === "number" ? claims.exp * 1000 : null;
  } catch {
    return null;
  }
}

export function isAccessTokenFresh(token: string | null, minRemainingMs = 60_000): boolean {
  if (!token) return false;
  const expiresAt = readAccessTokenExpiryMs(token);
  if (expiresAt == null) return false;
  return expiresAt - Date.now() > minRemainingMs;
}

function broadcastAuth(token: string | null): void {
  if (typeof BroadcastChannel === "undefined") return;
  try {
    const channel = new BroadcastChannel(AUTH_CHANNEL);
    channel.postMessage({ type: "token", token });
    channel.close();
  } catch {
    // Other tabs can still refresh from the cookie on their next request.
  }
}

async function withRefreshLock<T>(work: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks?.request) {
    return navigator.locks.request(REFRESH_LOCK, work);
  }
  return work();
}

async function performRefresh(): Promise<RefreshOutcome> {
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      credentials: "include",
    });
    if (res.status === 401 || res.status === 403) {
      writeMemoryAccessToken(null);
      refreshListener?.(null);
      return { status: "unauthorized" };
    }
    if (!res.ok) {
      return { status: "unavailable" };
    }
    const data = (await res.json()) as { access_token?: string | null };
    const next = data.access_token ?? null;
    if (!next) {
      return { status: "unavailable" };
    }
    writeMemoryAccessToken(next);
    refreshListener?.(next);
    broadcastAuth(next);
    return { status: "refreshed", token: next };
  } catch {
    return { status: "unavailable" };
  }
}

export async function refreshAccessToken(): Promise<RefreshOutcome> {
  if (inflightRefresh) return inflightRefresh;
  inflightRefresh = withRefreshLock(performRefresh).finally(() => {
    inflightRefresh = null;
  });
  return inflightRefresh;
}

export function publishLogout(): void {
  broadcastAuth(null);
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit & { token?: string | null; idempotencyKey?: string; _retried?: boolean } = {}
): Promise<T> {
  const { token, idempotencyKey, headers, _retried, ...rest } = options;
  const mergedHeaders = new Headers(headers);
  if (!mergedHeaders.has("Content-Type") && rest.body) {
    mergedHeaders.set("Content-Type", "application/json");
  }
  if (token) {
    mergedHeaders.set("Authorization", `Bearer ${token}`);
  }
  if (idempotencyKey) {
    mergedHeaders.set("Idempotency-Key", idempotencyKey);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: mergedHeaders,
    credentials: "include",
  });

  if (
    res.status === 401 &&
    !_retried &&
    token &&
    !path.startsWith("/auth/login") &&
    !path.startsWith("/auth/refresh") &&
    !path.startsWith("/auth/mfa") &&
    !path.startsWith("/auth/forgot-password") &&
    !path.startsWith("/auth/reset-password") &&
    !path.startsWith("/auth/change-temporary-password")
  ) {
    const outcome = await refreshAccessToken();
    if (outcome.status === "refreshed") {
      return apiFetch<T>(path, { ...options, token: outcome.token, _retried: true });
    }
  }

  if (!res.ok) {
    let parsed: {
      code?: string;
      message?: string;
      field_errors?: FieldError[];
      request_id?: string;
    } = {};
    try {
      parsed = await res.json();
    } catch {
      // ignore non-JSON errors
    }
    const baseMsg = parsed.message ?? `Request failed (${res.status})`;
    const fieldSummary =
      parsed.field_errors && parsed.field_errors.length > 0
        ? parsed.field_errors.map((fe) => `${fe.field}: ${fe.message}`).join(" • ")
        : "";
    throw new ApiError({
      code: parsed.code ?? "API_ERROR",
      message: fieldSummary ? `${baseMsg} (${fieldSummary})` : baseMsg,
      status: res.status,
      fieldErrors: parsed.field_errors,
      requestId: parsed.request_id,
    });
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}
