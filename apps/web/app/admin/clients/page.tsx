"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { DataTable, Column } from "@/components/DataTable";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { GlassCard } from "@/components/GlassCard";
import { Building2 } from "lucide-react";
import { useRequireSession } from "@/lib/session";
import { ApiError, AdminOrganization, listAdminOrganizations, updateAdminOrganization, updateAdminOrganizationPlan } from "@/lib/api";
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

// Plans an admin can grant (apps/api app/plans.py). Paid subscriptions change plan in Stripe or Razorpay, not here.
const PLAN_LABEL: Record<string, string> = { pilot: "Pilot", starter: "Starter", growth: "Growth", scale: "Scale", enterprise: "Enterprise" };
const PAYING = new Set(["active", "past_due"]);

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

  const handlePlan = async (org: AdminOrganization, plan: string, trialEndsAt: string | null) => {
    if (!session) return;
    setPending(org.id, true);
    setError(null);
    try {
      const updated = await updateAdminOrganizationPlan(session.accessToken, org.id, plan, plan === "pilot" ? trialEndsAt : null);
      setOrgs((prev) => prev.map((o) => (o.id === org.id ? updated : o)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update the plan.");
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
      key: "plan",
      header: "Plan",
      sortable: true,
      render: (o) => {
        const paying = PAYING.has(o.billing_status);
        return (
          <div className="flex flex-col gap-1" onClick={(e) => e.stopPropagation()}>
            <select aria-label={`Plan of ${o.name}`} value={o.plan} disabled={paying || pendingIds.has(o.id)}
              title={paying ? "Pays by subscription: change the plan in the payment provider" : undefined}
              onChange={(e) => handlePlan(o, e.target.value, o.trial_ends_at)}
              className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-2 py-1 text-xs text-white disabled:opacity-60">
              {Object.entries(PLAN_LABEL).map(([value, label]) => <option key={value} value={value} className="bg-slate-900">{label}</option>)}
            </select>
            {paying && <span className="text-[11px] text-white/45">{o.billing_status === "past_due" ? "Payment retrying" : "Subscribed"}</span>}
            {o.billing_status === "canceled" && <span className="text-[11px] text-rose-300">Subscription ended</span>}
            {o.plan === "pilot" && !paying && (
              <label className="text-[11px] text-white/45">
                Pilot ends{" "}
                <input type="date" aria-label={`Pilot end of ${o.name}`} value={o.trial_ends_at?.slice(0, 10) ?? ""} disabled={pendingIds.has(o.id)}
                  onChange={(e) => handlePlan(o, "pilot", e.target.value ? `${e.target.value}T23:59:59Z` : null)}
                  className="rounded border border-white/[0.1] bg-white/[0.04] px-1 text-[11px] text-white" />
                {!o.trial_ends_at && " (no end)"}
              </label>
            )}
          </div>
        );
      },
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
