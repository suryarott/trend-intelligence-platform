"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { clearSession, getSession } from "@/lib/session";

const LINKS = [
  { href: "/", label: "Dashboard" },
  { href: "/trends", label: "All Trends" },
  { href: "/trends/relevant", label: "Relevant" },
  { href: "/catalog", label: "Products" },
  { href: "/alerts", label: "Alerts" },
  { href: "/reports", label: "Reports" },
  { href: "/onboarding/org", label: "Org Setup" },
  { href: "/onboarding/profile", label: "Business Profile" },
  { href: "/catalog/upload", label: "Catalog Upload" },
];

// §34: super_admin/platform_admin sessions belong to the reserved platform
// pseudo-org (app/models.py's module docstring) — the client LINKS above
// (Dashboard/Trends/Catalog/...) would just 404 or load an empty, org-less
// view for them, so they get the admin app's own top-level links instead;
// per-section navigation within /admin/* is components/AdminNav.tsx.
const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const ADMIN_LINKS = [
  { href: "/admin", label: "Admin Dashboard" },
  { href: "/admin/clients", label: "Clients" },
  { href: "/admin/trends", label: "Trends" },
  { href: "/admin/sources", label: "Sources" },
  { href: "/admin/scoring-rules", label: "Rules" },
  { href: "/admin/monitoring", label: "Monitoring" },
];

export function NavBar() {
  const router = useRouter();
  const pathname = usePathname();
  // Session lives in localStorage (client-only) — read after mount so this
  // never mismatches between server and first client render (Next.js SSR
  // has no access to localStorage, so the initial render must assume signed
  // out, matching what the server produced).
  const [signedIn, setSignedIn] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);

  useEffect(() => {
    // Client-side navigation (router.push after login/signup) doesn't
    // remount this layout-level component, so re-check on every route
    // change too — otherwise the nav bar keeps showing "Login/Signup" right
    // after a successful sign-in until a full page reload.
    const session = getSession();
    setSignedIn(session !== null);
    setIsAdmin(session !== null && ADMIN_ROLES.has(session.role));
  }, [pathname]);

  const links = isAdmin ? ADMIN_LINKS : LINKS;

  // The Dashboard ("/") owns its own full chrome now — components/AppShell.tsx's
  // dark header + sidebar, restyled to match the reference design. Every other
  // route here is still unstyled/light-theme and keeps this bar until its own
  // turn comes.
  if (pathname === "/") return null;

  return (
    <nav className="border-b border-neutral-200 bg-white">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-3">
        <Link href={isAdmin ? "/admin" : "/"} className="font-semibold text-neutral-900">
          Trend Intelligence{isAdmin && <span className="ml-1 text-xs font-normal text-neutral-400">admin</span>}
        </Link>
        {signedIn ? (
          <div className="flex items-center gap-4 text-sm text-neutral-600">
            {links.map((link) => (
              <Link key={link.href} href={link.href} className="hover:text-neutral-900">
                {link.label}
              </Link>
            ))}
            <button
              onClick={() => {
                clearSession();
                router.push(isAdmin ? "/admin/login" : "/login");
              }}
              className="text-neutral-400 hover:text-neutral-900"
            >
              Sign out
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-4 text-sm">
            <Link href="/login" className="text-neutral-600 hover:text-neutral-900">
              Login
            </Link>
            <Link href="/signup" className="text-neutral-600 hover:text-neutral-900">
              Signup
            </Link>
          </div>
        )}
      </div>
    </nav>
  );
}
