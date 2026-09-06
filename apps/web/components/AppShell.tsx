"use client";

/** Dark sidebar + header shell restyled to match a reference walkthrough
 * video of a "Trendline AI" dashboard mockup (user-supplied, 2026-09-05).
 * Scoped to the Dashboard ("/") for this pass — see NavBar.tsx's early
 * return for "/" and this file's sibling components/NavBar.tsx docstring.
 * Every other route keeps the existing light NavBar until it gets its own
 * restyle pass.
 *
 * The floating "Ask about your trends..." bar is a deliberate visual stub,
 * not a real feature: there is no LLM-backed chat endpoint in this
 * codebase yet. Clicking it opens a preview panel that says so plainly —
 * matching the reference's shape without pretending it can answer.
 */

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { getMyOrganization } from "@/lib/api";
import { clearSession, getSession } from "@/lib/session";
import * as t from "@/lib/theme";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);

interface NavLink {
  href: string;
  label: string;
  badge?: number;
}
interface NavGroup {
  label: string;
  links: NavLink[];
}

export function AppShell({
  children,
  navGroups,
}: {
  children: React.ReactNode;
  navGroups: NavGroup[];
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [orgName, setOrgName] = useState<string | null>(null);
  const [orgStatus, setOrgStatus] = useState<string | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);

  useEffect(() => {
    const session = getSession();
    if (!session) return;
    setIsAdmin(ADMIN_ROLES.has(session.role));
    getMyOrganization(session.accessToken)
      .then((org) => {
        setOrgName(org.name);
        setOrgStatus(org.status);
      })
      .catch(() => {
        // Admin-role sessions have no real org (NavBar.tsx's own comment) —
        // fails here, harmlessly, same as it already does elsewhere.
      });
  }, []);

  const initial = orgName ? orgName.charAt(0).toUpperCase() : "•";

  return (
    <div className={t.page} style={{ fontFamily: "var(--font-body)" }}>
      <header className={`sticky top-0 z-20 ${t.surfaceHeader}`}>
        <div className="flex items-center gap-4 px-5 py-3">
          <Link href="/" className="flex items-center gap-3">
            <span className={`flex h-9 w-9 items-center justify-center rounded-xl ${t.gradientIcon}`} />
            <span className="leading-tight">
              <span className={t.displayFont("text-base font-bold text-white")}>
                Trendline <span className="text-teal-300">AI</span>
              </span>
              <span className="block text-[10px] font-semibold tracking-widest text-white/40">
                MARKET TREND INTELLIGENCE
              </span>
            </span>
          </Link>

          <div className="ml-2 flex items-center gap-1 rounded-full border border-white/10 bg-white/[0.02] p-1">
            <span className={`${t.pillActive} px-3 py-1`}>Client app</span>
            {isAdmin && (
              <Link href="/admin" className={`${t.pill} px-3 py-1 text-white/50 hover:text-white/80`}>
                Admin app
              </Link>
            )}
          </div>

          <div className="flex-1" />

          {orgName && (
            <span className={`${t.pill} flex items-center gap-2 px-3 py-1.5`}>
              <span
                className={`h-1.5 w-1.5 rounded-full ${orgStatus?.toLowerCase() === "active" ? "bg-emerald-400" : "bg-white/30"}`}
                aria-hidden
              />
              {orgName}
            </span>
          )}

          <button
            onClick={() => setAiOpen(true)}
            className={`${t.pill} hidden px-3 py-1.5 text-white/40 sm:block`}
          >
            / to ask AI
          </button>

          <button
            onClick={() => {
              clearSession();
              router.push("/login");
            }}
            title="Sign out"
            className={`flex h-8 w-8 items-center justify-center rounded-full text-sm font-bold text-[#0a0b0f] ${t.gradientIcon}`}
          >
            {initial}
          </button>
        </div>
      </header>

      <div className="mx-auto flex max-w-[1400px]">
        <aside className={`sticky top-[57px] hidden h-[calc(100vh-57px)] w-60 shrink-0 overflow-y-auto py-6 md:block ${t.surfaceSidebar}`}>
          <nav className="flex flex-col gap-6">
            {navGroups.map((group) => (
              <div key={group.label} className="flex flex-col gap-1">
                <span className={t.navGroupLabel}>{group.label}</span>
                {group.links.map((link) => {
                  const active = pathname === link.href;
                  return (
                    <Link key={link.href} href={link.href} className={active ? t.navItemActive : t.navItem}>
                      {link.label}
                      {!!link.badge && <span className={t.badge}>{link.badge}</span>}
                    </Link>
                  );
                })}
              </div>
            ))}
          </nav>
        </aside>

        <main className="min-w-0 flex-1 px-6 py-8 pb-28 md:px-10">{children}</main>
      </div>

      <button
        onClick={() => setAiOpen(true)}
        className={`fixed bottom-6 left-1/2 z-20 flex w-[min(640px,90vw)] -translate-x-1/2 items-center gap-3 rounded-full border border-white/10 bg-[#101218]/95 px-4 py-3 text-left shadow-2xl backdrop-blur transition hover:border-white/20 md:left-[calc(50%+7.5rem)]`}
      >
        <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${t.gradientIcon}`} />
        <span className={`flex-1 text-sm ${t.mutedText}`}>Ask about your trends, products, or opportunities…</span>
      </button>

      {aiOpen && (
        <div className="fixed inset-0 z-30 flex items-end justify-center bg-black/50 md:items-center" onClick={() => setAiOpen(false)}>
          <div
            className={`mb-28 w-[min(560px,92vw)] rounded-2xl border border-white/10 bg-[#101218] p-5 shadow-2xl md:mb-0`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className={t.displayFont("text-base font-bold text-white")}>AI assistant</h2>
              <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] font-semibold text-white/60">
                Coming soon
              </span>
            </div>
            <p className={`mt-2 text-sm ${t.subtleText}`}>
              Ask anything about this cycle&apos;s trends, products, or recommendations — not wired up to a real
              answer yet, so nothing you type here is sent anywhere.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              {["What should I act on this week?", "Why is a trend only Monitor?", "What products does a trend affect?"].map(
                (prompt) => (
                  <span
                    key={prompt}
                    className="cursor-not-allowed rounded-full border border-white/10 px-3 py-1.5 text-xs text-white/40"
                  >
                    {prompt}
                  </span>
                ),
              )}
            </div>
            <input
              disabled
              placeholder="Ask about your trends, products, or opportunities… (coming soon)"
              className="mt-4 w-full cursor-not-allowed rounded-full border border-white/10 bg-white/[0.02] px-4 py-2.5 text-sm text-white/40 placeholder:text-white/30"
            />
            <button
              onClick={() => setAiOpen(false)}
              className="mt-4 w-full rounded-full border border-white/10 py-2 text-sm text-white/60 hover:bg-white/5"
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
