"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { AdminOrganization, listAdminOrganizations, updateAdminOrganization } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { buttonSecondary, input } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const HEALTH_COLOR: Record<string, string> = { green: "bg-green-500", yellow: "bg-amber-500", red: "bg-red-500" };

/** §27.19 Admin Client Management — "Org | Plan | Products | Onboarded? |
 * Health | Actions", [View]/[Suspend]. No "Plan" column — see
 * app/routers/admin_organizations.py's module docstring on why. */
export default function AdminClientsPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [orgs, setOrgs] = useState<AdminOrganization[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  async function refresh(token: string) {
    setOrgs(await listAdminOrganizations(token));
  }

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load organizations"))
      .finally(() => setLoading(false));
  }, [router]);

  async function toggleSuspend(org: AdminOrganization) {
    if (!session) return;
    setError(null);
    try {
      await updateAdminOrganization(session.accessToken, org.id, org.status === "suspended" ? "active" : "suspended");
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update organization");
    }
  }

  if (!session) return null;

  const filtered = orgs.filter(
    (o) =>
      o.name.toLowerCase().includes(search.toLowerCase()) && (statusFilter === "" || o.status === statusFilter),
  );

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-5xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Client Management</h1>

        <div className="mt-6 flex flex-wrap gap-3">
          <input
            className={input}
            placeholder="Search clients"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select className={input} value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">Any status</option>
            <option value="active">Active</option>
            <option value="suspended">Suspended</option>
          </select>
        </div>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        <div className="mt-6 overflow-x-auto rounded-lg border border-neutral-200 bg-white">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="border-b border-neutral-200 bg-neutral-50 text-neutral-500">
              <tr>
                <th className="px-4 py-2 font-medium">Org</th>
                <th className="px-4 py-2 font-medium">Products</th>
                <th className="px-4 py-2 font-medium">Onboarded?</th>
                <th className="px-4 py-2 font-medium">Health</th>
                <th className="px-4 py-2 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-neutral-400">
                    Loading...
                  </td>
                </tr>
              ) : filtered.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-neutral-500">
                    No clients match your search.
                  </td>
                </tr>
              ) : (
                filtered.map((org) => (
                  <tr key={org.id} className="border-b border-neutral-100 last:border-0">
                    <td className="px-4 py-2 font-medium">{org.name}</td>
                    <td className="px-4 py-2 text-neutral-600">{org.product_count}</td>
                    <td className="px-4 py-2">{org.onboarded ? "Yes" : "No"}</td>
                    <td className="px-4 py-2">
                      <span className="inline-flex items-center gap-1.5">
                        <span className={`h-2 w-2 rounded-full ${HEALTH_COLOR[org.health] ?? "bg-neutral-300"}`} />
                        {org.health}
                      </span>
                    </td>
                    <td className="px-4 py-2">
                      <button className={buttonSecondary} onClick={() => toggleSuspend(org)}>
                        {org.status === "suspended" ? "Reactivate" : "Suspend"}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </main>
  );
}
