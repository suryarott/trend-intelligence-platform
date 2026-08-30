/**
 * Client-side session storage — a stand-in for Clerk's hosted sign-in
 * (apps/api/README.md: "Real Clerk verification is written but not yet
 * exercised end-to-end"). Login/Signup below go through the API's
 * /auth/dev-login + /auth/signup|login endpoints, which only work in
 * apps/api's `environment == "local"` — this whole file is local-dev
 * scaffolding to unblock Sprint 1-2 screens, not the real auth UI.
 *
 * localStorage, not a cookie: nothing here is read by the API server
 * (every request carries the token explicitly via Authorization header —
 * see api.ts), so there's no SSR/cookie-forwarding need yet.
 */

export interface Session {
  accessToken: string;
  organizationId: string;
  role: string;
}

const STORAGE_KEY = "trend_intel_session";

export function getSession(): Session | null {
  if (typeof window === "undefined") return null;
  const raw = window.localStorage.getItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Session;
  } catch {
    return null;
  }
}

export function setSession(session: Session): void {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  window.localStorage.removeItem(STORAGE_KEY);
}
