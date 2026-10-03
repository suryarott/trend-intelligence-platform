import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { ADMIN_ROLES } from "@/lib/nav";

export interface Session {
  accessToken: string;
  organizationId: string;
  role: string;
  userEmail?: string;
}

const STORAGE_KEY = "nexsys_trend_intel_session";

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
  if (typeof window === "undefined") return;
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(STORAGE_KEY);
}

/**
 * Shared page guard: every real screen needs the same "read session, bounce
 * to sign-in if missing/wrong role" behavior. Admin routes bounce to
 * /admin/login, everything else to /login — the two apps have separate
 * sign-in flows (see lib/nav.ts's ADMIN_ROLES split), so a client user
 * hitting an admin-only page is treated the same as no session at all.
 */
export function useRequireSession(opts: { adminOnly?: boolean } = {}): { session: Session | null; ready: boolean } {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const s = getSession();
    const signInPath = opts.adminOnly ? "/admin/login" : "/login";
    if (!s || (opts.adminOnly && !ADMIN_ROLES.has(s.role))) {
      router.push(signInPath);
      return;
    }
    // An admin session has no client workspace: keep it out of client pages.
    if (!opts.adminOnly && ADMIN_ROLES.has(s.role)) {
      router.push("/admin");
      return;
    }
    setSessionState(s);
    setReady(true);
     
  }, [router, opts.adminOnly]);

  return { session, ready };
}
