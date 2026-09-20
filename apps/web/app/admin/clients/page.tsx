"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { DataTable, Column } from "@/components/DataTable";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { GlassCard } from "@/components/GlassCard";
import { Building2 } from "lucide-react";
import { useRequireSession } from "@/lib/session";
import { ApiError, AdminOrganization, listAdminOrganizations, updateAdminOrganization } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";

function statusVariant(status: string): StatusVariant {
  const s = status.toLowerCase();
  if (s === "active") return "emerald";
  if (s === "suspended") return "rose";
  return "neutral";
}

function healthVariant(health: string): StatusVariant {
  const h = health.toLowerCase();
  if (h === "healthy" || h === "ok" || h === "good") return "emerald";
  if (h === "degraded" || h === "warning") return "amber";
  if (h === "unhealthy" || h === "critical" || h === "bad") return "rose";
  return "neutral";
}

export default function AdminOrganizationsPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });

  const [orgs, setOrgs] = useState<AdminOrganization[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());

  const loadOrgs = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listAdminOrganizations(session.accessToken);
      setOrgs(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load organizations.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!ready || !session) return;
    loadOrgs();
  }, [ready, session, loadOrgs]);

  if (!ready) return null;

  const setPending = (id: string, isPending: boolean) => {
    setPendingIds((prev) => {
      const next = new Set(prev);
      if (isPending) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const handleToggleStatus = async (org: AdminOrganization) => {
    if (!session) return;
    const nextStatus = org.status.toLowerCase() === "active" ? "suspended" : "active";
    setPending(org.id, true);
    setError(null);
    try {
      const updated = await updateAdminOrganization(session.accessToken, org.id, nextStatus);
      setOrgs((prev) => prev.map((o) => (o.id === org.id ? updated : o)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update organization status.");
    } finally {
      setPending(org.id, false);
    }
  };

  const columns: Column<AdminOrganization>[] = [
    {
      key: "name",
      header: "Organization Name",
      sortable: true,
      render: (o) => (
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center justify-center text-teal-400">
            <Building2 className="h-4 w-4" />
          </div>
          <div>
            <span className="font-semibold text-white text-sm">{o.name}</span>
            <div className="text-[11px] font-mono text-white/40">ID: {o.id}</div>
          </div>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      sortable: true,
      render: (o) => <StatusBadge label={o.status} variant={statusVariant(o.status)} />,
    },
    {
      key: "product_count",
      header: "Products",
      sortable: true,
      render: (o) => <span className="text-xs font-mono text-white/80">{o.product_count}</span>,
    },
    {
      key: "onboarded",
      header: "Onboarded",
      render: (o) => (
        <StatusBadge label={o.onboarded ? "Yes" : "No"} variant={o.onboarded ? "emerald" : "neutral"} />
      ),
    },
    {
      key: "health",
      header: "Health",
      render: (o) => <StatusBadge label={o.health} variant={healthVariant(o.health)} />,
    },
    {
      key: "created_at",
      header: "Created",
      sortable: true,
      render: (o) => <span className="text-xs font-mono text-white/50">{formatRelativeTime(o.created_at)}</span>,
    },
    {
      key: "actions",
      header: "Actions",
      render: (o) => {
        const isActive = o.status.toLowerCase() === "active";
        const isPending = pendingIds.has(o.id);
        return (
          <button
            onClick={(e) => {
              e.stopPropagation();
              handleToggleStatus(o);
            }}
            disabled={isPending}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer ${
              isActive
                ? "bg-rose-500/10 text-rose-300 border-rose-500/25 hover:bg-rose-500/20"
                : "bg-emerald-500/10 text-emerald-300 border-emerald-500/25 hover:bg-emerald-500/20"
            }`}
          >
            {isPending ? "Updating..." : isActive ? "Suspend" : "Activate"}
          </button>
        );
      },
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Building2 className="h-3.5 w-3.5" />
              <span>TENANT ISOLATION</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Organizations
            </h1>
            <p className="text-xs text-white/50">
              Review client workspaces and toggle tenant access. Organizations are created only through client
              self-signup.
            </p>
          </div>
        </div>

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {loading ? (
          <GlassCard className="p-8 animate-pulse">
            <div className="space-y-3">
              {Array.from({ length: 5 }).map((_, idx) => (
                <div key={idx} className="h-10 rounded-lg bg-white/[0.04]" />
              ))}
            </div>
          </GlassCard>
        ) : (
          <DataTable
            columns={columns}
            data={orgs}
            searchPlaceholder="Search organizations..."
            searchKey="name"
            emptyMessage="No organizations found."
          />
        )}
      </div>
    </AppShell>
  );
}
