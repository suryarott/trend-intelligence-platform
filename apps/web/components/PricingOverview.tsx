"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Download, Loader2, Radar, RotateCw } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import {
  ApiError, PriceEvent, PriceEventKind, PricePositionName, PricingOverview as Overview, PricingRow,
  acknowledgePriceEvent, downloadPricingCsv, getPricingOverview, listPriceEvents, startPriceTracking,
} from "@/lib/api";
import { formatCurrency, formatRelativeTime, plural } from "@/lib/utils";

const EDITOR_ROLES = ["client_admin", "client_manager"];

export const POSITION: Record<PricePositionName, { label: string; variant: StatusVariant }> = {
  low: { label: "Below the typical range", variant: "sky" },
  typical: { label: "Within the typical range", variant: "emerald" },
  high: { label: "Above the typical range", variant: "amber" },
};

export const EVENT_LABEL: Record<PriceEventKind, string> = {
  undercut: "Undercut",
  market_moved: "Typical price moved",
  cheapest_gone: "Cheapest competitor gone",
  market_lost: "Market lost",
  competitor_out_of_stock: "Competitor out of stock",
  competitor_discount: "Competitor discount",
  competitor_price_drop: "Competitor store price cut",
  competitor_back_in_stock: "Competitor back in stock",
  new_competitor_product: "New at a competitor store",
};

const CONFIDENCE: Record<string, string> = { high: "high confidence", medium: "medium confidence", low: "low confidence" };

type Sort = "gap" | "name" | "change";

/** "cheaper than 63% of the offers", and in words at the two ends, where 0% and 100% read badly. */
export function cheaperThan(pct: number): string {
  if (pct >= 100) return "cheaper than every offer";
  if (pct <= 0) return "dearer than every offer";
  return `cheaper than ${pct}% of the offers`;
}

function Move({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="text-white/30">not enough history yet</span>;
  return <span className={pct > 0 ? "text-amber-300" : pct < 0 ? "text-sky-300" : "text-white/60"}>{`${pct > 0 ? "+" : ""}${pct.toFixed(1)}%`}</span>;
}

function Row({ r }: { r: PricingRow }) {
  const money = (v: number | null) => formatCurrency(v, r.currency);
  return (
    <tr className="border-t border-white/[0.06] align-top">
      <td className="px-3 py-3">
        <Link href={`/products/${r.product_id}`} className="font-semibold text-white hover:text-teal-300">
          {r.name}
        </Link>
        {r.new_events > 0 && <span className="ml-2 rounded-lg bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-200">{r.new_events} new</span>}
        {r.sku && <div className="font-mono text-[11px] text-white/35">{r.sku}</div>}
      </td>
      <td className="px-3 py-3 font-mono">{r.own_price === null ? <span className="text-amber-200/80">Add a price</span> : money(r.own_price)}</td>
      {r.state !== "ready" ? (
        <td colSpan={5} className="px-3 py-3 text-xs text-white/50">
          <div className="flex items-center gap-2">
            {r.state === "waiting" && <Loader2 className="h-3.5 w-3.5 animate-spin text-teal-400 shrink-0" />}
            <span className={r.state === "waiting" ? "text-teal-200 font-medium" : ""}>{r.message}</span>
          </div>
        </td>
      ) : (
        <>
          <td className="px-3 py-3">
            {r.position ? (
              <>
                <StatusBadge label={POSITION[r.position].label} variant={POSITION[r.position].variant} size="sm" />
                {r.cheaper_than_pct !== null && <div className="mt-1 text-[11px] text-white/40">{cheaperThan(r.cheaper_than_pct)}</div>}
              </>
            ) : (
              <span className="text-xs text-white/40">{r.own_note === "currency_mismatch" ? "your price is in another currency" : "—"}</span>
            )}
          </td>
          <td className="px-3 py-3 font-mono">
            {money(r.median)}
            <div className="text-[11px] text-white/40">
              {money(r.p25)} to {money(r.p75)}
            </div>
          </td>
          <td className="px-3 py-3 font-mono text-xs">
            <Move pct={r.change_30d_pct} />
          </td>
          <td className="px-3 py-3 font-mono">
            {money(r.cheapest_price)}
            {r.cheapest_seller && <div className="max-w-[160px] truncate text-[11px] text-white/40">{r.cheapest_seller}</div>}
          </td>
          <td className="px-3 py-3 text-[11px] text-white/50">
            {plural(r.offers_used ?? 0, "offer")} from {plural(r.sellers ?? 0, "seller")}
            <div>{r.confidence ? CONFIDENCE[r.confidence] : ""}</div>
          </td>
        </>
      )}
      <td className="px-3 py-3 text-[11px] font-mono text-white/40">
        {r.state === "waiting" && !r.checked_at ? (
          <span className="text-teal-400 font-medium">In progress</span>
        ) : (
          formatRelativeTime(r.checked_at)
        )}
      </td>
    </tr>
  );
}

/** Every product the client follows against the market's typical price range, what changed lately, and the same as a spreadsheet. */
export function PricingOverview({ token, role }: { token: string; role: string }) {
  const [data, setData] = useState<Overview | null>(null);
  const [events, setEvents] = useState<PriceEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [position, setPosition] = useState<PricePositionName | "">("");
  const [sort, setSort] = useState<Sort>("gap");
  const [busy, setBusy] = useState<string | null>(null);
  const [bulkFollowBusy, setBulkFollowBusy] = useState(false);
  const [bulkFollowMessage, setBulkFollowMessage] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const canEdit = EDITOR_ROLES.includes(role);
  const followableProducts = data?.not_followed_products ?? [];
  const followCount = data ? Math.min(followableProducts.length, Math.max(0, data.tracked_limit - data.tracked)) : 0;

  const load = useCallback(async (isManual = false) => {
    if (isManual) setRefreshing(true);
    try {
      const [overview, changes] = await Promise.all([
        getPricingOverview(token, { position: position || undefined, sort }),
        listPriceEvents(token).catch(() => [] as PriceEvent[]), // the table is the point; the change list is a bonus
      ]);
      setData(overview);
      setEvents(changes);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the prices. Try again.");
    } finally {
      if (isManual) setRefreshing(false);
    }
  }, [token, position, sort]);

  useEffect(() => {
    void load();
  }, [load]);

  const waitingRowsCount = data?.rows.filter((r) => r.state === "waiting").length ?? 0;

  useEffect(() => {
    if (waitingRowsCount === 0) return;
    const interval = setInterval(() => {
      void load();
    }, 6000);
    return () => clearInterval(interval);
  }, [waitingRowsCount, load]);

  async function acknowledge(id: string) {
    setBusy(id);
    try {
      await acknowledgePriceEvent(token, id);
      await load();
    } catch {
      /* it stays on the list; they can try again */
    } finally {
      setBusy(null);
    }
  }

  async function followRemaining() {
    const products = followableProducts.slice(0, followCount);
    if (products.length === 0 || bulkFollowBusy) return;
    setBulkFollowBusy(true);
    setBulkFollowMessage(null);
    let followed = 0;
    let failed = 0;
    let stoppedReason: string | null = null;
    try {
      for (const product of products) {
        try {
          await startPriceTracking(token, product.product_id);
          followed += 1;
        } catch (err) {
          failed += 1;
          if (err instanceof ApiError && [401, 403, 409, 503].includes(err.status)) {
            stoppedReason = err.message;
            break;
          }
        }
      }
      await load();
      setBulkFollowMessage(
        stoppedReason
          ? `Started following ${followed} products. ${failed ? `${failed} could not be added. ` : ""}${stoppedReason}`
          : `Started following ${followed} products.${failed ? ` ${failed} could not be added; retry from its product page.` : " Initial market readings may wait for provider capacity."}`,
      );
    } finally {
      setBulkFollowBusy(false);
    }
  }

  async function download() {
    setDownloading(true);
    try {
      await downloadPricingCsv(token);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not download the spreadsheet. Try again.");
    } finally {
      setDownloading(false);
    }
  }

  if (error && !data) return <div className="text-sm text-rose-300">{error}</div>;
  if (!data) {
    return (
      <div className="flex items-center gap-2 text-sm text-white/50">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading the prices…
      </div>
    );
  }
  if (!data.available) {
    return (
      <GlassCard variant="subtle" className="p-6 text-sm text-white/60">
        {data.message}
      </GlassCard>
    );
  }
  if (data.tracked === 0) {
    return (
      <GlassCard variant="subtle" className="p-6 text-sm text-white/60 space-y-3">
        <p>You are not following prices for any product yet.</p>
        <p>
          We read Google Shopping offers weekly and compare them with your prices. You can follow up to {data.tracked_limit} products.
        </p>
        {bulkFollowMessage && <p className="text-teal-300">{bulkFollowMessage}</p>}
        {canEdit && followCount > 0 && (
          <button
            type="button"
            disabled={bulkFollowBusy}
            onClick={followRemaining}
            className="inline-flex items-center gap-2 rounded-xl bg-teal-500 px-4 py-2 font-medium text-[#071016] disabled:opacity-50"
          >
            {bulkFollowBusy && <Loader2 className="h-4 w-4 animate-spin" />}
            Follow all {followCount} products
          </button>
        )}
      </GlassCard>
    );
  }

  return (
    <div className="space-y-4">
      {error && <div className="text-sm text-rose-300">{error}</div>}
      {bulkFollowMessage && <div className="text-sm text-teal-300">{bulkFollowMessage}</div>}

      {waitingRowsCount > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl bg-teal-500/10 border border-teal-500/25 text-xs text-teal-200 animate-fade-in">
          <div className="flex items-center gap-2.5">
            <Loader2 className="h-4 w-4 animate-spin text-teal-400 shrink-0" />
            <div>
              <span className="font-semibold text-white">Reading Google Shopping market prices</span>
              <span className="text-teal-300/80 ml-1.5">
                for {waitingRowsCount} {plural(waitingRowsCount, "product")}. Provider checks take ~1 minute to compile ~50 merchant offers. Auto-refreshing…
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void load(true)}
            disabled={refreshing}
            className="flex items-center gap-1.5 rounded-lg bg-teal-500/20 hover:bg-teal-500/30 px-3 py-1.5 font-medium text-teal-200 border border-teal-500/30 transition-colors"
          >
            <RotateCw className={`h-3 w-3 ${refreshing ? "animate-spin" : ""}`} />
            <span>Refresh now</span>
          </button>
        </div>
      )}

      {events.length > 0 && (
        <GlassCard className="p-5 space-y-3 border-amber-500/20">
          <div className="flex items-center gap-2">
            <Radar className="h-4 w-4 text-amber-300" />
            <h2 className="text-sm font-semibold text-white">What changed</h2>
            <span className="text-[11px] text-white/40">since the market was last read; nothing here has changed a price</span>
          </div>
          <ul className="space-y-2">
            {events.map((e) => (
              <li key={e.id} className="flex items-start gap-3 text-xs">
                <div className="min-w-0 flex-1">
                  <p className="text-white/85">
                    <Link href={`/products/${e.product_id}`} className="font-semibold text-white hover:text-teal-300">
                      {e.product_name}
                    </Link>
                    : {e.headline}
                  </p>
                  <p className="text-[11px] text-white/40">
                    {EVENT_LABEL[e.kind]} · {formatRelativeTime(e.created_at)}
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
            ))}
          </ul>
        </GlassCard>
      )}

      <GlassCard className="p-0">
        <div className="flex flex-wrap items-end justify-between gap-3 p-5 pb-3">
          <div className="space-y-1">
            <p className="text-xs text-white/50">
              Following {data.tracked} of your products (up to {data.tracked_limit})
              {data.not_followed > 0 ? `; ${plural(data.not_followed, "product")} not followed` : ""}.
            </p>
            <p className="max-w-xl text-[11px] text-white/35">
              Following is separate from catalog upload. A product stays on the weekly monitor even when its first market reading must wait for provider capacity.
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-3 text-xs">
            {canEdit && followCount > 0 && (
              <button
                type="button"
                disabled={bulkFollowBusy}
                onClick={followRemaining}
                className="flex items-center gap-1.5 rounded-lg bg-teal-500 px-3 py-1.5 font-medium text-[#071016] disabled:opacity-50"
              >
                {bulkFollowBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                Follow {plural(followCount, "product")}
              </button>
            )}
            <label className="space-y-1">
              <span className="block text-white/40">Show</span>
              <select
                aria-label="Show"
                value={position}
                onChange={(e) => setPosition(e.target.value as PricePositionName | "")}
                className="rounded-lg bg-white/[0.04] border border-white/[0.1] px-2 py-1.5 text-white"
              >
                <option value="" className="bg-surface-raised">All products</option>
                <option value="high" className="bg-surface-raised">{POSITION.high.label}</option>
                <option value="typical" className="bg-surface-raised">{POSITION.typical.label}</option>
                <option value="low" className="bg-surface-raised">{POSITION.low.label}</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="block text-white/40">Sort by</span>
              <select
                aria-label="Sort by"
                value={sort}
                onChange={(e) => setSort(e.target.value as Sort)}
                className="rounded-lg bg-white/[0.04] border border-white/[0.1] px-2 py-1.5 text-white"
              >
                <option value="gap" className="bg-surface-raised">Furthest from the typical price</option>
                <option value="change" className="bg-surface-raised">Biggest 30-day move</option>
                <option value="name" className="bg-surface-raised">Name</option>
              </select>
            </label>
            <button
              type="button"
              onClick={() => void load(true)}
              disabled={refreshing}
              className="flex items-center gap-1.5 rounded-lg border border-white/[0.12] px-3 py-1.5 text-white/80 hover:text-white disabled:opacity-50"
            >
              <RotateCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
            <button
              type="button"
              onClick={download}
              disabled={downloading}
              className="flex items-center gap-1.5 rounded-lg border border-white/[0.12] px-3 py-1.5 text-white/80 hover:text-white disabled:opacity-50"
            >
              {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              Download spreadsheet
            </button>
          </div>
        </div>

        {data.rows.length === 0 ? (
          <p className="px-5 pb-5 text-sm text-white/50">No followed product is {position ? POSITION[position].label.toLowerCase() : "listed"}.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm text-white/80">
              <thead>
                <tr className="text-[11px] font-mono uppercase tracking-wider text-white/40">
                  <th className="px-3 py-2 font-medium">Product</th>
                  <th className="px-3 py-2 font-medium">Your price</th>
                  <th className="px-3 py-2 font-medium">Where you sit</th>
                  <th className="px-3 py-2 font-medium">Typical price</th>
                  <th className="px-3 py-2 font-medium">Last 30 days</th>
                  <th className="px-3 py-2 font-medium">Cheapest offer</th>
                  <th className="px-3 py-2 font-medium">Based on</th>
                  <th className="px-3 py-2 font-medium">Checked</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <Row key={r.product_id} r={r} />
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="px-5 py-4 text-[11px] text-white/40 border-t border-white/[0.06]">
          Offers are what Google Shopping lists for each product’s search phrase, in {data.currency}, without shipping or tax. The typical range is the middle half of the
          offers: a product can be far from the median and still be inside it, because a market mixes tiers. A figure rests on the offers counted beside it. This
          screen only advises; it never changes a price.
        </p>
      </GlassCard>
    </div>
  );
}
