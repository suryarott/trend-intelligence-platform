"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  { href: "/admin", label: "Dashboard" },
  { href: "/admin/clients", label: "Clients" },
  { href: "/admin/trends", label: "Trends" },
  { href: "/admin/sources", label: "Sources" },
  { href: "/admin/ingestion", label: "Ingestion" },
  { href: "/admin/scoring-rules", label: "Rules" },
  // Sprint 14 — data-sufficiency-by-org, the panel Sprint 13's
  // forecast_outcomes tracking feeds (docs/FORECASTING_ENGINE_PLAN.md).
  { href: "/admin/data-sufficiency", label: "Data Sufficiency" },
  { href: "/admin/monitoring", label: "Monitoring" },
];

/** §27.18-27.23's "Admin Header" + sidebar — separate from the client
 * app's NavBar (components/NavBar.tsx), same as the source document
 * describes two distinct sidebars for the two apps. */
export function AdminNav() {
  const pathname = usePathname();
  return (
    <div className="border-b border-neutral-200 bg-neutral-900">
      <div className="mx-auto flex max-w-5xl items-center gap-1 px-6 py-2 text-sm">
        <span className="mr-4 font-medium text-neutral-400">Admin</span>
        {LINKS.map((link) => (
          <Link
            key={link.href}
            href={link.href}
            className={`rounded px-3 py-1.5 ${
              pathname === link.href ? "bg-neutral-700 text-white" : "text-neutral-300 hover:text-white"
            }`}
          >
            {link.label}
          </Link>
        ))}
      </div>
    </div>
  );
}
