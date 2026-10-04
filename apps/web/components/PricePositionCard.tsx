"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ExternalLink, Loader2, Scale } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { StatusBadge, StatusVariant } from "./StatusBadge";
import { ApiError, PriceOffer, PricePosition, getPricePosition, startPriceTracking, stopPriceTracking } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";

const EDITOR_ROLES = ["client_admin", "client_manager"];

const POSITION: Record<string, { label: string; variant: StatusVariant }> = {
  low: { label: "Low end of the market", variant: "sky" },
  typical: { label: "Typical range", variant: "emerald" },
  high: { label: "High end of the market", variant: "amber" },
};
const CONFIDENCE: Record<string, { label: string; variant: StatusVariant }> = {
  high: { label: "High confidence", variant: "emerald" },
  medium: { label: "Medium confidence", variant: "amber" },
  low: { label: "Low confidence", variant: "neutral" },
};

function money(value: number | null | undefined, currency: string | null | undefined) {
  if (value === null || value === undefined) return "—";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "USD", maximumFractionDigits: value >= 1000 ? 0 : 2 }).format(value);
  } catch {
    return `${value} ${currency ?? ""}`;
  }
}

const pct = (value: number) => `${value >= 0 ? "+" : ""}${value.toFixed(1)}%`;

function safeUrl(url: string | null | undefined): string | undefined {
  return url && url.startsWith("https://") ? url : undefined;
}

/** The market band as a bar: the full range, the typical range (25th to 75th percentile)
 *  shaded, a tick at the median and a marker at the client's own price. */
function RangeBar({ data }: { data: PricePosition }) {
  const m = data.market!;
  const span = m.max - m.min || 1;
  const at = (value: number) => Math.min(100, Math.max(0, ((value - m.min) / span) * 100));
  const own = data.own?.price;
  return (
    <div className="space-y-1.5">
      <div className="relative h-3 rounded-full bg-white/[0.06]">
        <div className="absolute inset-y-0 rounded-full bg-teal-400/30" style={{ left: `${at(m.p25)}%`, width: `${Math.max(1, at(m.p75) - at(m.p25))}%` }} />
        <div className="absolute -inset-y-1 w-0.5 bg-white/60" style={{ left: `${at(m.median)}%` }} title={`Median ${money(m.median, m.currency)}`} />
        {own !== undefined && (
          <div
            className="absolute -top-1.5 h-6 w-1.5 rounded-full bg-amber-400 ring-2 ring-black/40"
            style={{ left: `calc(${at(own)}% - 3px)` }}
            title={`Your price ${money(own, m.currency)}`}
          />
        )}
      </div>
      <div className="flex justify-between text-[11px] font-mono text-white/40">
        <span>{money(m.min, m.currency)}</span>
        <span>typical range {money(m.p25, m.currency)} – {money(m.p75, m.currency)}</span>
        <span>{money(m.max, m.currency)}</span>
      </div>
    </div>
  );
}

function OfferTable({ title, offers, showMatch, currency }: { title: string; offers: PriceOffer[]; showMatch?: boolean; currency: string }) {
  if (!offers.length) return null;
  return (
    <div className="space-y-2">
      <h4 className="text-xs font-semibold uppercase tracking-wider text-white/50">{title}</h4>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <tbody>
            {offers.map((o, i) => {
              const href = safeUrl(o.url);
              return (
                <tr key={`${o.seller}-${o.price}-${i}`} className="border-t border-white/5">
                  <td className="py-1.5 pr-3 text-white/80 max-w-[18rem] truncate" title={o.title}>{o.title}</td>
                  <td className="py-1.5 pr-3 text-white/50 whitespace-nowrap">{o.seller ?? "—"}</td>
                  {showMatch && <td className="py-1.5 pr-3 text-white/40 font-mono whitespace-nowrap">{Math.round((o.match ?? 0) * 100)}% match</td>}
                  <td className="py-1.5 pr-2 text-right font-mono text-white whitespace-nowrap">{money(o.price, o.currency ?? currency)}</td>
                  <td className="py-1.5 w-5">
                    {href && (
                      <a href={href} target="_blank" rel="noopener noreferrer" className="text-teal-400 hover:text-teal-300" aria-label="Open the offer">
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Where this product's price sits among similar offers on Google Shopping (DataForSEO,
 *  refreshed weekly, shared between clients tracking the same search). Advisory only: nothing
 *  here changes a price. */
export function PricePositionCard({ token, productId, role }: { token: string; productId: string; role: string }) {
  const [data, setData] = useState<PricePosition | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canEdit = EDITOR_ROLES.includes(role);

  const load = useCallback(async () => {
    try {
      setData(await getPricePosition(token, productId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load the price comparison.");
    }
  }, [token, productId]);

  useEffect(() => {
    load();
  }, [load]);

  // A search takes about a minute: check again until it lands.
  useEffect(() => {
    if (data?.state !== "waiting") return;
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [data?.state, load]);

  async function act(fn: () => Promise<PricePosition | void>) {
    setBusy(true);
    setError(null);
    try {
      const next = await fn();
      if (next) setData(next);
      else await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That didn't work. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (!data && !error) return null;

  const m = data?.market ?? null;
  const own = data?.own ?? null;
  const position = own ? POSITION[own.position] : null;
  const history = (data?.history ?? []).map((h) => ({ date: h.at.slice(0, 10), median: Math.round(h.median * 100) / 100 }));

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <Scale className="h-4 w-4 text-teal-400" />
          <h3 className="text-base font-semibold text-white">Market price position</h3>
        </div>
        <div className="flex flex-wrap gap-2">
          {position && <StatusBadge label={position.label} variant={position.variant} />}
          {m && <StatusBadge label={CONFIDENCE[m.confidence].label} variant={CONFIDENCE[m.confidence].variant} />}
        </div>
      </div>

      {error && <p className="text-sm text-rose-400">{error}</p>}

      {data?.state === "unavailable" && <p className="text-sm text-white/40">{data.message}</p>}

      {data?.state === "not_tracked" && (
        <div className="space-y-3">
          <p className="text-sm text-white/50">
            See where your price sits among similar products on Google Shopping: the typical range, the cheapest sellers
            and how it moves week to week. Advisory only. Nothing here changes your prices.
          </p>
          {canEdit ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => act(() => startPriceTracking(token, productId))}
              className="inline-flex items-center gap-2 rounded-xl bg-teal-500/15 px-4 py-2 text-sm font-medium text-teal-300 hover:bg-teal-500/25 disabled:opacity-50"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />} Follow market prices
            </button>
          ) : (
            <p className="text-xs text-white/40">Ask an admin or manager to follow this product&apos;s market prices.</p>
          )}
          <p className="text-[11px] text-white/30">
            {data.tracked_count} of {data.tracked_limit} products followed. Searches “{data.keyword}” in {data.country}.
          </p>
        </div>
      )}

      {data?.state === "waiting" && (
        <p className="flex items-center gap-2 text-sm text-white/50">
          <Loader2 className="h-4 w-4 animate-spin text-teal-400" /> {data.message ?? "Reading the market. This takes about a minute."}
        </p>
      )}

      {data?.state === "failed" && (
        <p className="text-sm text-white/50">
          {data.message} It is retried automatically a few hours later.
        </p>
      )}

      {data?.state === "insufficient" && <p className="text-sm text-white/50">{data.message}</p>}

      {data?.state === "ready" && m && (
        <>
          {own && (
            <p className="text-sm text-white/80">
              Your price <span className="font-semibold text-white">{money(own.price, m.currency)}</span> is{" "}
              {own.position === "typical" ? "inside the typical range" : own.position === "low" ? "below the typical range" : "above the typical range"}
              {" "}and cheaper than <span className="font-semibold text-white">{own.cheaper_than_pct}%</span> of the {m.offers_used} similar offers.
            </p>
          )}
          {data.own_note === "no_price" && (
            <p className="text-sm text-amber-300/80">Add a price to this product to see where it sits in the market.</p>
          )}
          {data.own_note === "currency_mismatch" && (
            <p className="text-sm text-amber-300/80">
              Market prices are in {m.currency} but your prices are in {data.currency}, so no comparison is shown. Prices are never converted.
            </p>
          )}

          <RangeBar data={data} />

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
            <div>
              <span className="text-white/30 block">Market middle (median)</span>
              <span className="text-white font-bold text-lg">{money(m.median, m.currency)}</span>
            </div>
            <div>
              <span className="text-white/30 block">Your price vs middle</span>
              <span className="text-white/80">{own ? `${own.index.toFixed(2)}× the median` : "n/a"}</span>
            </div>
            <div>
              <span className="text-white/30 block">Cheapest seller</span>
              <span className="text-white/80">{m.cheapest_seller ?? "—"} {money(m.min, m.currency)}</span>
            </div>
            <div>
              <span className="text-white/30 block">Median over 30 / 90 days</span>
              <span className="text-white/80">
                {data.change_30d ? pct(data.change_30d.pct) : "n/a"} / {data.change_90d ? pct(data.change_90d.pct) : "n/a"}
              </span>
            </div>
          </div>
          {!data.change_30d && !data.change_90d && <p className="text-[11px] text-white/30">Not enough history yet: the market is read weekly.</p>}

          {history.length >= 2 && (
            <div className="h-28 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={history}>
                  <XAxis dataKey="date" hide />
                  <YAxis domain={["auto", "auto"]} hide />
                  <Tooltip
                    contentStyle={{ background: "#0d1117", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 12 }}
                    formatter={(value) => [money(Number(value), m.currency), "Market median"]}
                  />
                  <Area type="monotone" dataKey="median" stroke="#2dd4bf" fill="#2dd4bf" fillOpacity={0.15} strokeWidth={2} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}

          <OfferTable title="Closest matches to your product" offers={data.closest_matches} showMatch currency={m.currency} />
          <OfferTable title="Cheapest offers" offers={data.cheapest_offers} currency={m.currency} />

          <p className="text-[11px] text-white/40">
            Based on {m.offers_used} similar offers from {m.sellers} sellers on Google Shopping ({data.country})
            {m.excluded_outliers > 0 ? `, ${m.excluded_outliers} extreme prices left out` : ""}. The typical range is the middle half of the
            offers. Prices exclude shipping and tax. Checked {formatRelativeTime(data.checked_at)}, refreshed weekly.
          </p>
        </>
      )}

      {data?.tracked && canEdit && (
        <button
          type="button"
          disabled={busy}
          onClick={() => act(async () => { await stopPriceTracking(token, productId); })}
          className="text-xs text-white/40 hover:text-white/70 disabled:opacity-50"
        >
          Stop following this product&apos;s market prices
        </button>
      )}
    </GlassCard>
  );
}
