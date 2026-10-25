"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Package, Radar, Search, Sparkles, TrendingUp } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { acknowledgeDemandEvent, DemandEvent, DemandEventKind, getDemandEvents } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";

const EDITOR_ROLES = ["client_admin", "client_manager"];

export const KIND_LABEL: Record<DemandEventKind, string> = {
  sales_surge: "Selling faster",
  search_surge: "Searches rising",
  trend_surge: "Trend lifting demand",
  stockout_risk: "Running out",
  overstock_risk: "Too much stock",
};

const KIND_ICON: Record<DemandEventKind, React.ComponentType<{ className?: string }>> = {
  sales_surge: TrendingUp,
  search_surge: Search,
  trend_surge: Sparkles,
  stockout_risk: AlertTriangle,
  overstock_risk: Package,
};

/** Early signs, on the client's own products, that one needs attention before the next weekly review: it sold much more than
 *  usual, searches for it are climbing, a matched trend is lifting demand, it will run out before an order could arrive, or it
 *  has far more stock than the coming weeks need. Shows nothing at all when there are none. */
export function DemandEvents({ token, role, productId }: { token: string; role: string; productId?: string }) {
  const [events, setEvents] = useState<DemandEvent[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const canEdit = EDITOR_ROLES.includes(role);

  const load = useCallback(async () => {
    try {
      setEvents(await getDemandEvents(token, productId));
    } catch {
      setEvents([]); // a missing banner is better than an error on the page it sits on
    }
  }, [token, productId]);

  useEffect(() => {
    load();
  }, [load]);

  async function acknowledge(id: string) {
    setBusy(id);
    try {
      await acknowledgeDemandEvent(token, id);
      setEvents((prev) => prev.filter((e) => e.id !== id));
    } catch {
      /* it stays on the list; they can try again */
    } finally {
      setBusy(null);
    }
  }

  if (events.length === 0) return null;
  return (
    <GlassCard className="p-5 space-y-3 border-amber-500/20">
      <div className="flex items-center gap-2">
        <Radar className="h-4 w-4 text-amber-300" />
        <h3 className="text-sm font-semibold text-white">Demand signals</h3>
        <span className="text-[11px] text-white/40">early signs a product of yours needs attention</span>
      </div>
      <ul className="space-y-2">
        {events.map((e) => {
          const Icon = KIND_ICON[e.kind] ?? Radar;
          return (
            <li key={e.id} className="flex items-start gap-3 text-xs">
              <Icon className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-amber-300" />
              <div className="min-w-0 flex-1">
                <p className="text-white/85">
                  {!productId && (
                    <Link href={`/products/${e.product_id}`} className="font-semibold text-white hover:text-teal-300">
                      {e.product_name}
                    </Link>
                  )}
                  {!productId && ": "}
                  {e.headline}
                </p>
                <p className="text-[11px] text-white/40">
                  {KIND_LABEL[e.kind]} · {formatRelativeTime(e.created_at)}
                </p>
              </div>
              {canEdit && (
                <button
                  type="button"
                  disabled={busy === e.id}
                  onClick={() => acknowledge(e.id)}
                  className="rounded-lg border border-white/[0.1] px-2.5 py-1 text-[11px] text-white/60 hover:text-white disabled:opacity-50"
                >
                  Got it
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </GlassCard>
  );
}
