import { STORAGE_KEYS } from "@/lib/constants";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000/api";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Supabase access/refresh pair, persisted by the auth flow (F1). */
export interface SessionTokens {
  accessToken: string;
  refreshToken: string;
}

// Single source of truth for the key (lib/constants.ts) — a duplicated
// literal here once risked desynchronizing the purge guard and the reader.
const SESSION_KEY = STORAGE_KEYS.session;

export function readSession(): SessionTokens | null {
  try {
    const raw =
      window.localStorage.getItem(SESSION_KEY) ??
      window.sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      typeof (parsed as SessionTokens).accessToken === "string" &&
      typeof (parsed as SessionTokens).refreshToken === "string"
    ) {
      return parsed as SessionTokens;
    }
    return null;
  } catch {
    return null;
  }
}

export function writeSession(session: SessionTokens, remember: boolean): void {
  try {
    const primary = remember ? window.localStorage : window.sessionStorage;
    const other = remember ? window.sessionStorage : window.localStorage;
    primary.setItem(SESSION_KEY, JSON.stringify(session));
    other.removeItem(SESSION_KEY);
  } catch {
    // Ignore storage errors.
  }
}

export function clearSession(): void {
  try {
    window.localStorage.removeItem(SESSION_KEY);
    window.sessionStorage.removeItem(SESSION_KEY);
  } catch {
    // Ignore storage errors.
  }
}

async function requestSessionRefresh(
  refreshToken: string
): Promise<SessionTokens | null> {
  try {
    const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refreshToken }),
    });
    if (!res.ok) return null;
    const data: unknown = await res.json();
    if (
      typeof data === "object" &&
      data !== null &&
      typeof (data as SessionTokens).accessToken === "string" &&
      typeof (data as SessionTokens).refreshToken === "string"
    ) {
      const session = data as SessionTokens;
      // Keep the tokens in whichever storage currently holds the session.
      const remember = window.localStorage.getItem(SESSION_KEY) !== null;
      writeSession(session, remember);
      return session;
    }
    return null;
  } catch {
    return null;
  }
}

let refreshInFlight: Promise<SessionTokens | null> | null = null;

/**
 * One shared refresh per burst: parallel 401s (cart + orders firing together)
 * must not race two rotations — under one-time-use refresh tokens the loser
 * would fail and clear a valid session.
 */
function refreshSession(refreshToken: string): Promise<SessionTokens | null> {
  if (!refreshInFlight) {
    refreshInFlight = requestSessionRefresh(refreshToken).finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

/** Shared refresh entry point for helpers that bypass apiFetch (e.g. the
 *  multipart upload, which cannot send a JSON content-type). */
export async function refreshSessionTokens(): Promise<SessionTokens | null> {
  const session = readSession();
  if (!session) return null;
  return refreshSession(session.refreshToken);
}

/**
 * Small wrapper around fetch for the backend API. Attaches the Bearer token
 * when a session exists; on 401, refreshes the session once and retries the
 * request once; if the refresh fails the session is cleared (specs/04).
 */
export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const session = readSession();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((options.headers as Record<string, string>) ?? {}),
  };
  if (session) {
    headers["Authorization"] = `Bearer ${session.accessToken}`;
  }

  let response = await fetch(`${API_BASE_URL}${path}`, { ...options, headers });

  if (response.status === 401 && session) {
    const refreshed = await refreshSession(session.refreshToken);
    if (refreshed) {
      headers["Authorization"] = `Bearer ${refreshed.accessToken}`;
      response = await fetch(`${API_BASE_URL}${path}`, { ...options, headers });
    } else {
      clearSession();
    }
  }

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body: unknown = await response.json();
      if (
        typeof body === "object" &&
        body !== null &&
        typeof (body as { detail?: unknown }).detail === "string"
      ) {
        detail = (body as { detail: string }).detail;
      }
    } catch {
      // Non-JSON error body — keep the status text.
    }
    throw new ApiError(detail, response.status);
  }

  return (await response.json()) as T;
}

export { API_BASE_URL };
