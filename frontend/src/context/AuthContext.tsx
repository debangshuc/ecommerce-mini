"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { DATA_VERSION_KEY, STORAGE_KEYS } from "@/lib/constants";
import { INTERESTS } from "@/data/interests";
import {
  fetchCurrentUser,
  login as authServiceLogin,
  logout as authServiceLogout,
} from "@/services/authService";
import {
  addAddress as apiAddAddress,
  deleteAddress as apiDeleteAddress,
  setDefaultAddress as apiSetDefaultAddress,
  updateCategoryPicks,
  updateProfile as apiUpdateProfile,
} from "@/services/profileService";
import type { Address, User } from "@/types/user";

interface AuthResult {
  ok: boolean;
  error?: string;
}

type EditableProfile = Pick<User, "fullName" | "phone" | "college">;

interface AuthContextValue {
  user: User | null;
  isHydrated: boolean;
  /** Server-verified student: allowlisted email + confirmed (FR-7). */
  isStudent: boolean;
  login: (email: string, password: string, remember: boolean) => Promise<AuthResult>;
  logout: () => void;
  updateProfile: (data: Partial<EditableProfile>) => Promise<AuthResult>;
  updateInterests: (interests: string[]) => Promise<AuthResult>;
  addAddress: (address: Omit<Address, "id" | "isDefault">) => Promise<AuthResult>;
  removeAddress: (id: string) => Promise<AuthResult>;
  setDefaultAddress: (id: string) => Promise<AuthResult>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function isUser(value: unknown): value is User {
  if (typeof value !== "object" || value === null) return false;
  const u = value as Partial<User>;
  return (
    typeof u.id === "string" &&
    typeof u.fullName === "string" &&
    typeof u.email === "string" &&
    Array.isArray(u.addresses)
  );
}

/** Older saved users may not have an interests list yet. */
function normalizeUser(user: User): User {
  return {
    ...user,
    interests: Array.isArray(user.interests)
      ? user.interests.filter((i): i is string => typeof i === "string")
      : [],
  };
}

function authError(error: unknown): AuthResult {
  return {
    ok: false,
    error:
      error instanceof Error && error.message
        ? error.message
        : "Something went wrong — try again.",
  };
}

/** Mock "registered accounts" so a returning email gets its data back. */
function readAccounts(): Record<string, User> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEYS.accounts);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return {};
    }
    const result: Record<string, User> = {};
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (isUser(value)) result[key] = normalizeUser(value);
    }
    return result;
  } catch {
    return {};
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [remember, setRemember] = useState(true);
  const [isHydrated, setIsHydrated] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function hydrate() {
      // One-time migration: mock-era local data holds IDs that don't exist in
      // the backend (specs/04). Cleared exactly once, guarded by a version key.
      try {
        if (!window.localStorage.getItem(DATA_VERSION_KEY)) {
          for (const key of Object.values(STORAGE_KEYS)) {
            if (key === STORAGE_KEYS.session) continue; // never nuke a real session
            window.localStorage.removeItem(key);
            window.sessionStorage.removeItem(key);
          }
          window.localStorage.setItem(DATA_VERSION_KEY, "1");
        }
      } catch {
        // Ignore storage errors.
      }

      // Mock-era hydration (pre-F2 flows still read this).
      try {
        const local = window.localStorage.getItem(STORAGE_KEYS.user);
        const session = window.sessionStorage.getItem(STORAGE_KEYS.user);
        const raw = local ?? session;
        if (raw) {
          const parsed: unknown = JSON.parse(raw);
          if (isUser(parsed)) {
            setUser(normalizeUser(parsed));
            setRemember(local !== null);
          }
        }
      } catch {
        // Ignore corrupt or unavailable storage.
      }

      // A real backend session always wins over the mock user. Transient
      // failures (cold start, offline) keep the session and whatever state
      // we have — only an auth failure signs the user out (authService).
      try {
        const me = await fetchCurrentUser();
        if (!cancelled) {
          if (me) {
            setUser(normalizeUser(me));
            setRemember(window.localStorage.getItem(STORAGE_KEYS.session) !== null);
          }
        }
      } catch {
        // Transient — keep the session for the next reload.
      }
      if (!cancelled) {
        setIsHydrated(true);
      }
    }

    hydrate();
    return () => {
      cancelled = true;
    };
  }, []);

  // Keep the current session user saved.
  useEffect(() => {
    if (!isHydrated) return;
    try {
      const primary = remember ? window.localStorage : window.sessionStorage;
      const other = remember ? window.sessionStorage : window.localStorage;
      if (user) {
        primary.setItem(STORAGE_KEYS.user, JSON.stringify(user));
        other.removeItem(STORAGE_KEYS.user);
      } else {
        window.localStorage.removeItem(STORAGE_KEYS.user);
        window.sessionStorage.removeItem(STORAGE_KEYS.user);
      }
    } catch {
      // Ignore storage errors.
    }
  }, [user, remember, isHydrated]);

  // Keep the mock "account" for this email up to date.
  useEffect(() => {
    if (!isHydrated || !user) return;
    try {
      const accounts = readAccounts();
      accounts[user.email.toLowerCase()] = user;
      window.localStorage.setItem(STORAGE_KEYS.accounts, JSON.stringify(accounts));
    } catch {
      // Ignore storage errors.
    }
  }, [user, isHydrated]);

  const login = useCallback(
    async (email: string, password: string, rememberMe: boolean) => {
      const result = await authServiceLogin(email, password, rememberMe);
      if (!result.ok) {
        return { ok: false as const, error: result.error };
      }
      setRemember(rememberMe);
      setUser(normalizeUser(result.user));
      return { ok: true as const };
    },
    [],
  );

  const logout = useCallback(() => {
    void authServiceLogout(); // best-effort revocation + session clear
    setUser(null);
  }, []);

  const updateProfile = useCallback(
    async (data: Partial<EditableProfile>) => {
      try {
        // FR-22: phone is immutable — the server ignores it; only the
        // editable fields are sent (an empty college string clears it).
        // Merge just those fields: a concurrent address mutation in flight
        // must not be clobbered by the PATCH's addresses snapshot.
        const server = await apiUpdateProfile({
          fullName: data.fullName,
          college: data.college,
        });
        setUser((prev) =>
          prev
            ? {
                ...prev,
                fullName: server.fullName,
                college: server.college,
                // Every real account's phone was OTP-verified at signup.
                phoneVerified: true,
              }
            : prev
        );
        return { ok: true as const };
      } catch (error) {
        return authError(error);
      }
    },
    [],
  );

  const updateInterests = useCallback(async (interests: string[]) => {
    try {
      // Same mapping as signup (FR-3): interest ids → deduped category slugs.
      const categorySlugs = Array.from(
        new Set(
          INTERESTS.filter((interest) => interests.includes(interest.id)).flatMap(
            (interest) => interest.categories
          )
        )
      );
      await updateCategoryPicks(categorySlugs);
      setUser((prev) => (prev ? { ...prev, interests } : prev));
      return { ok: true as const };
    } catch (error) {
      return authError(error);
    }
  }, []);

  const addAddress = useCallback(
    async (address: Omit<Address, "id" | "isDefault">) => {
      try {
        // The first address becomes the default server-side (FR-22).
        const saved = await apiAddAddress(address);
        setUser((prev) => {
          if (!prev) return prev;
          const others = saved.isDefault
            ? prev.addresses.map((a) => ({ ...a, isDefault: false }))
            : prev.addresses;
          return { ...prev, addresses: [...others, saved] };
        });
        return { ok: true as const };
      } catch (error) {
        return authError(error);
      }
    },
    [],
  );

  const removeAddress = useCallback(async (id: string) => {
    try {
      await apiDeleteAddress(id);
      // The server reassigns the default to the lexicographically-first
      // remaining id (list_addresses orders by id) — mirror it exactly.
      setUser((prev) => {
        if (!prev) return prev;
        const remaining = prev.addresses.filter((a) => a.id !== id);
        if (remaining.length === 0 || remaining.some((a) => a.isDefault)) {
          return { ...prev, addresses: remaining };
        }
        const nextDefault = remaining.reduce(
          (min, a) => (a.id < min.id ? a : min),
          remaining[0]
        );
        return {
          ...prev,
          addresses: remaining.map((a) => ({
            ...a,
            isDefault: a.id === nextDefault.id,
          })),
        };
      });
      return { ok: true as const };
    } catch (error) {
      return authError(error);
    }
  }, []);

  const setDefaultAddress = useCallback(async (id: string) => {
    try {
      const updated = await apiSetDefaultAddress(id);
      setUser((prev) =>
        prev
          ? {
              ...prev,
              addresses: prev.addresses.map((a) =>
                a.id === id ? updated : { ...a, isDefault: false }
              ),
            }
          : prev
      );
      return { ok: true as const };
    } catch (error) {
      return authError(error);
    }
  }, []);

  const isStudent =
    isHydrated && user !== null && user.isStudentVerified === true;

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isHydrated,
      isStudent,
      login,
      logout,
      updateProfile,
      updateInterests,
      addAddress,
      removeAddress,
      setDefaultAddress,
    }),
    [
      user,
      isHydrated,
      isStudent,
      login,
      logout,
      updateProfile,
      updateInterests,
      addAddress,
      removeAddress,
      setDefaultAddress,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside <AuthProvider>");
  }
  return context;
}