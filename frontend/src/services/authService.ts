/**
 * Auth service — typed calls to the backend auth endpoints (specs/03).
 *
 * Owns the session lifecycle: login stores tokens + user, logout revokes and
 * clears, me hydrates the profile. The refresh flow lives in services/api.ts.
 */

import { ApiError, API_BASE_URL, apiFetch, clearSession, readSession, writeSession } from "./api";
import type { SessionTokens } from "./api";
import type { User } from "@/types/user";

export type { SessionTokens };

interface LoginResponse {
  accessToken: string;
  refreshToken: string;
  user: User;
}

export interface AuthResultOk {
  ok: true;
  user: User;
}

export interface AuthResultFailed {
  ok: false;
  error: string;
}

export type AuthResult = AuthResultOk | AuthResultFailed;

export async function login(
  email: string,
  password: string,
  remember: boolean,
): Promise<AuthResult> {
  try {
    const data = await apiFetch<LoginResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    writeSession(
      { accessToken: data.accessToken, refreshToken: data.refreshToken },
      remember,
    );
    return { ok: true, user: data.user };
  } catch (error) {
    const message =
      error instanceof ApiError ? error.message : "Could not log in. Please try again.";
    return { ok: false, error: message };
  }
}

/** Best-effort server revocation. The local session is cleared synchronously
 *  BEFORE the network call so a slow/cold-started revoke can never clobber a
 *  session created by a fast logout→login sequence (audited race). */
export async function logout(): Promise<void> {
  const session = readSession();
  clearSession();
  if (!session) return;
  try {
    await fetch(`${API_BASE_URL}/auth/logout`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${session.accessToken}`,
      },
    });
  } catch {
    // Revocation is best-effort; the client clears state regardless.
  }
}

/** Hydrate the profile from the session (GET /auth/me). Null → signed out.
 *  Only an auth failure (401 after the refresh attempt) clears the session —
 *  transient network/5xx errors keep the tokens (Render cold starts happen). */
export async function fetchCurrentUser(): Promise<User | null> {
  const session = readSession();
  if (!session) return null;
  try {
    return await apiFetch<User>("/auth/me", { method: "GET" });
  } catch (error) {
    if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
      clearSession();
      return null;
    }
    throw error; // transient — callers keep the session and retry later
  }
}

export function currentSession(): SessionTokens | null {
  return readSession();
}

// --- Registration flow (F2) -------------------------------------------------

export interface OtpSendResponse {
  ok: boolean;
  /** Present only when the backend runs with MOCK_OTP=true. */
  devOtp?: string;
}

export async function sendOtp(phone: string): Promise<OtpSendResponse> {
  return apiFetch<OtpSendResponse>("/auth/otp/send", {
    method: "POST",
    body: JSON.stringify({ phone }),
  });
}

export async function verifyOtp(
  phone: string,
  code: string,
): Promise<{ verifyToken: string }> {
  return apiFetch<{ verifyToken: string }>("/auth/otp/verify", {
    method: "POST",
    body: JSON.stringify({ phone, code }),
  });
}

export interface RegisterPayload {
  fullName: string;
  email: string;
  password: string;
  phone: string;
  verifyToken: string;
  categorySlugs: string[];
  college?: string;
}

export async function register(
  payload: RegisterPayload,
): Promise<{ message: string }> {
  return apiFetch<{ message: string }>("/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resendConfirmation(
  email: string,
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>("/auth/resend-confirmation", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}
