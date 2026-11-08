"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useClerk } from "@clerk/nextjs";
import { Menu, X, Search, LogOut } from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { getSession, clearSession, Session } from "@/lib/session";
import { activeHref, navForRole, sectionTabs, ADMIN_ROLES } from "@/lib/nav";
import { CommandPalette } from "./CommandPalette";

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { signOut } = useClerk();
  // Server has no access to localStorage, so the initial render must assume
  // signed-out on both server and client (matching) — the real session is
  // only read in the effect below, after hydration. Reading it eagerly in
  // useState's initializer would make the client's first render diverge
  // from the server's and trigger a hydration mismatch.
  const [session, setSessionState] = useState<Session | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);

  useEffect(() => {
    setSessionState(getSession());

    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setCmdOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [pathname]);

  const isAdmin = session !== null && ADMIN_ROLES.has(session.role);
  const navigation = navForRole(session?.role);

  // Ends the Clerk session too: clearing only our own session left Clerk
  // signed in, so the next visit to a sign-in page logged the same account
  // straight back in (an admin could never test as a client).
  const handleLogout = async () => {
    clearSession();
    await signOut();
    router.push(isAdmin ? "/admin/login" : "/login");
  };

  const current = activeHref(pathname, navigation);
  const tabs = sectionTabs(pathname, navigation);
  const isActive = (href: string) => href === current;

  return (
    <div className="min-h-screen bg-surface-base text-white flex flex-col antialiased selection:bg-teal-500/30 selection:text-teal-200">
      <CommandPalette isOpen={cmdOpen} onClose={() => setCmdOpen(false)} navigation={navigation} />

      {/* Top Header */}
      <header className="sticky top-0 z-40 h-16 border-b border-white/[0.08] bg-surface-base/80 backdrop-blur-xl flex items-center justify-between px-4 lg:px-8">
        <div className="flex items-center gap-4">
          <button
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            className="lg:hidden rounded-lg p-2 text-white/70 hover:bg-white/[0.06] hover:text-white"
          >
            {mobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>

          <div
            onClick={() => router.push(isAdmin ? "/admin" : "/")}
            className="flex items-center gap-3 cursor-pointer group"
          >
            <div className="h-9 w-9 rounded-xl bg-gradient-to-tr from-teal-400 to-indigo-600 p-[1px] shadow-lg shadow-teal-500/20 group-hover:shadow-teal-500/40 transition-all">
              <div className="h-full w-full rounded-xl bg-surface-base flex items-center justify-center">
                <span className="font-mono font-black text-transparent bg-clip-text bg-gradient-to-r from-teal-400 to-indigo-400 text-lg">
                  N
                </span>
              </div>
            </div>
            <div>
              <span className="font-extrabold tracking-tight text-base bg-gradient-to-r from-white via-white to-white/70 bg-clip-text text-transparent">
                NEXSYS
              </span>
              <p className="text-[10px] text-white/40 tracking-wider uppercase font-medium">
                {isAdmin ? "Platform Admin" : "Trend Intelligence"}
              </p>
            </div>
          </div>
        </div>

        <div className="hidden md:flex items-center">
          <button
            onClick={() => setCmdOpen(true)}
            className="flex items-center gap-3 rounded-xl bg-white/[0.03] border border-white/[0.08] px-4 py-2 text-xs text-white/40 hover:border-white/[0.18] hover:text-white/80 transition-all w-80 shadow-inner"
          >
            <Search className="h-3.5 w-3.5 text-teal-400" />
            <span className="flex-1 text-left">Quick search or navigate...</span>
            <kbd className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono text-[10px] text-white/60">⌘K</kbd>
          </button>
        </div>

        <div className="flex items-center gap-4">
          <ThemeToggle />
          {session ? (
            <div className="flex items-center gap-3 pl-3 border-l border-white/[0.08]">
              <div className="text-right hidden sm:block">
                <div className="text-xs font-medium text-white/90">
                  {isAdmin ? session.role.replace(/_/g, " ") : session.userEmail ?? "Signed in"}
                </div>
                <div className="text-[11px] font-mono text-white/40">
                  {isAdmin ? "Platform" : `Org: ${session.organizationId.slice(0, 8)}`}
                </div>
              </div>
              <button
                onClick={handleLogout}
                title="Sign out"
                className="flex h-9 w-9 items-center justify-center rounded-xl bg-white/[0.04] border border-white/[0.08] text-white/60 hover:text-rose-400 hover:border-rose-500/30 hover:bg-rose-500/10 transition-all"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <button
              onClick={() => router.push("/login")}
              className="px-3.5 py-1.5 rounded-xl bg-teal-500/20 text-teal-300 border border-teal-500/40 text-xs font-medium hover:bg-teal-500/30 transition-all"
            >
              Sign In
            </button>
          )}
        </div>
      </header>

      <div className="flex-1 flex overflow-hidden">
        {/* Desktop Sidebar */}
        <aside className="hidden lg:flex flex-col w-64 border-r border-white/[0.08] bg-surface-base/60 backdrop-blur-md p-4 space-y-6 overflow-y-auto">
          {navigation.map((group) => (
            <div key={group.label} className="space-y-1">
              <h4 className="text-[11px] font-mono uppercase tracking-wider text-white/30 px-3 mb-2">
                {group.label}
              </h4>
              {group.items.map((item) => {
                const active = isActive(item.href);
                const Icon = item.icon;
                return (
                  <div
                    key={item.href}
                    onClick={() => router.push(item.href)}
                    className={`flex items-center justify-between px-3 py-2 rounded-xl text-xs font-medium cursor-pointer transition-all ${
                      active
                        ? "bg-gradient-to-r from-teal-500/20 to-indigo-500/10 text-teal-300 border border-teal-500/30 shadow-[0_0_20px_rgba(45,212,191,0.15)]"
                        : "text-white/60 hover:text-white hover:bg-white/[0.04]"
                    }`}
                  >
                    <div className="flex items-center gap-2.5">
                      <Icon className={`h-4 w-4 ${active ? "text-teal-400" : "text-white/40"}`} />
                      <span>{item.name}</span>
                    </div>
                    {item.badge && (
                      <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-white/[0.06] text-white/50">
                        {item.badge}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          ))}
        </aside>

        {/* Mobile Navigation Drawer */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 z-50 lg:hidden bg-black/80 backdrop-blur-md flex flex-col p-4">
            <div className="flex justify-between items-center pb-4 border-b border-white/[0.08]">
              <span className="font-bold text-base text-white">Navigation</span>
              <button onClick={() => setMobileMenuOpen(false)} className="rounded-lg p-2 text-white/60 hover:text-white">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto py-4 space-y-6">
              {navigation.map((group) => (
                <div key={group.label} className="space-y-1">
                  <h4 className="text-xs font-mono uppercase tracking-wider text-white/30 px-2 mb-2">{group.label}</h4>
                  {group.items.map((item) => {
                    const active = isActive(item.href);
                    const Icon = item.icon;
                    return (
                      <div
                        key={item.href}
                        onClick={() => {
                          router.push(item.href);
                          setMobileMenuOpen(false);
                        }}
                        className={`flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium ${
                          active ? "bg-teal-500/20 text-teal-300 border border-teal-500/30" : "text-white/70 hover:bg-white/[0.04]"
                        }`}
                      >
                        <div className="flex items-center gap-3">
                          <Icon className="h-4 w-4" />
                          <span>{item.name}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        )}

        <main className="flex-1 overflow-y-auto bg-surface-base p-4 lg:p-8">
          <div className="max-w-7xl mx-auto">
            {tabs && (
              <nav aria-label="Section" className="mb-5 flex gap-1 overflow-x-auto border-b border-white/[0.06]">
                {tabs.tabs.map((t) => (
                  <Link key={t.href} href={t.href} aria-current={t.href === tabs.active ? "page" : undefined} className={`whitespace-nowrap px-4 py-2 text-xs font-medium border-b-2 -mb-px ${t.href === tabs.active ? "border-teal-400 text-white" : "border-transparent text-white/50 hover:text-white"}`}>
                    {t.name}
                  </Link>
                ))}
              </nav>
            )}
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
