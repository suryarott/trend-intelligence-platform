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
  { href: "/onboarding/org", label: "Org Setup" },
  { href: "/onboarding/profile", label: "Business Profile" },
  { href: "/catalog/upload", label: "Catalog Upload" },
];

export function NavBar() {
  const router = useRouter();
  const pathname = usePathname();
  // Session lives in localStorage (client-only) — read after mount so this
  // never mismatches between server and first client render (Next.js SSR
  // has no access to localStorage, so the initial render must assume signed
  // out, matching what the server produced).
  const [signedIn, setSignedIn] = useState(false);

  useEffect(() => {
    // Client-side navigation (router.push after login/signup) doesn't
    // remount this layout-level component, so re-check on every route
    // change too — otherwise the nav bar keeps showing "Login/Signup" right
    // after a successful sign-in until a full page reload.
    setSignedIn(getSession() !== null);
  }, [pathname]);

  return (
    <nav className="border-b border-neutral-200 bg-white">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-3">
        <Link href="/" className="font-semibold text-neutral-900">
          Trend Intelligence
        </Link>
        {signedIn ? (
          <div className="flex items-center gap-4 text-sm text-neutral-600">
            {LINKS.map((link) => (
              <Link key={link.href} href={link.href} className="hover:text-neutral-900">
                {link.label}
              </Link>
            ))}
            <button
              onClick={() => {
                clearSession();
                router.push("/login");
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
