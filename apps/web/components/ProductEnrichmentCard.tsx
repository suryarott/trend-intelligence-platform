"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, ExternalLink, Loader2, Search, ShoppingBag, X } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import {
  ApiError,
  ProductEnrichment,
  dismissProductEnrichment,
  getProductEnrichment,
  selectEnrichmentListing,
  startProductEnrichment,
} from "@/lib/api";

function money(value: number | null | undefined, currency: string | null | undefined) {
  if (value === null || value === undefined) return "—";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "USD" }).format(value);
  } catch {
    return `${value} ${currency ?? ""}`;
  }
}

function safeUrl(url: string | null | undefined): string | undefined {
  return url && url.startsWith("https://") ? url : undefined;
}

/** Find this product on Google Shopping (DataForSEO Merchant API), let the
 * client confirm which listing is theirs, then show its specifications,
 * pictures and prices across sellers. Nothing is written to the product
 * until a listing is confirmed. */
export function ProductEnrichmentCard({
  token,
  productId,
  productName,
  onApplied,
}: {
  token: string;
  productId: string;
  productName: string;
  onApplied?: () => void;
}) {
  const [data, setData] = useState<ProductEnrichment | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [keyword, setKeyword] = useState(productName);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Last status seen by THIS mounted card. onApplied (which reloads the
  // product, and can re-mount this card) fires only on a transition seen
  // here — fetching_details -> done — never merely because a finished
  // lookup was loaded, or the reload would loop.
  const lastStatus = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await getProductEnrichment(token, productId);
      if (lastStatus.current === "fetching_details" && next?.status === "done") onApplied?.();
      lastStatus.current = next?.status ?? null;
      setData(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load the Google Shopping match.");
    } finally {
      setLoaded(true);
    }
  }, [token, productId, onApplied]);

  useEffect(() => {
    load();
  }, [load]);

  // While DataForSEO is working, re-check every few seconds.
  useEffect(() => {
    if (data?.status !== "searching" && data?.status !== "fetching_details") return;
    const timer = setTimeout(load, 5000);
    return () => clearTimeout(timer);
  }, [data, load]);

  async function act(fn: () => Promise<ProductEnrichment>) {
    setBusy(true);
    setError(null);
    try {
      const next = await fn();
      lastStatus.current = next.status;
      setData(next);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  const status = data?.status;
  const working = status === "searching" || status === "fetching_details";
  const canSearch = !data || status === "dismissed" || status === "failed" || status === "done";

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex items-center justify-between gap-3 pb-3 border-b border-white/[0.08]">
        <div className="flex items-center gap-2.5">
          <ShoppingBag className="h-4 w-4 text-amber-400" />
          <h3 className="text-base font-semibold text-white">Google Shopping match</h3>
        </div>
        {status === "done" && (
          <span className="flex items-center gap-1 text-xs text-emerald-300">
            <CheckCircle2 className="h-3.5 w-3.5" /> Matched
          </span>
        )}
      </div>

      {!loaded ? (
        <div className="h-16 rounded-xl bg-white/[0.04] animate-pulse" />
      ) : (
        <>
          {working && (
            <p className="flex items-center gap-2 text-sm text-white/70">
              <Loader2 className="h-4 w-4 animate-spin text-amber-400" />
              {status === "searching"
                ? `Searching Google Shopping for "${data?.search_keyword}"… usually about a minute.`
                : "Fetching the listing's specifications and prices…"}
            </p>
          )}

          {status === "candidates_ready" && data?.candidates && (
            <div className="space-y-3">
              <p className="text-xs text-white/60">Which of these is your product? Nothing is saved until you choose.</p>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                {data.candidates.map((c) => (
                  <div key={c.listing_id} className="rounded-xl border border-white/[0.08] bg-white/[0.02] overflow-hidden flex flex-col">
                    {c.image_url ? (
                      // Google-hosted listing thumbnails; plain <img>, see ProductImage.
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={c.image_url} alt={c.title} referrerPolicy="no-referrer" className="h-28 w-full object-contain bg-white" />
                    ) : (
                      <div className="h-28 w-full bg-white/[0.04]" />
                    )}
                    <div className="p-3 space-y-1 flex-1 flex flex-col">
                      <p className="text-xs font-semibold text-white line-clamp-2">{c.title}</p>
                      <p className="text-[11px] text-white/50">
                        {money(c.price, c.currency)}
                        {c.seller ? ` · ${c.seller}` : ""}
                        {c.rating ? ` · ★ ${c.rating.value}` : ""}
                      </p>
                      <button
                        onClick={() => act(() => selectEnrichmentListing(token, productId, c.listing_id))}
                        disabled={busy}
                        className="mt-auto rounded-lg bg-amber-400 px-2 py-1.5 text-[11px] font-bold text-slate-950 hover:bg-amber-300 disabled:opacity-50"
                      >
                        This is my product
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <button
                onClick={() => act(() => dismissProductEnrichment(token, productId))}
                disabled={busy}
                className="flex items-center gap-1 text-xs text-white/50 hover:text-white"
              >
                <X className="h-3.5 w-3.5" /> None of these
              </button>
            </div>
          )}

          {status === "done" && data?.details && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
                <span className="text-white font-semibold">{data.details.title}</span>
                <span className="text-white/60">
                  Market price {money(data.details.price_min, data.details.currency)}
                  {data.details.price_max !== data.details.price_min && ` – ${money(data.details.price_max, data.details.currency)}`} ·{" "}
                  {data.details.sellers.length} seller{data.details.sellers.length === 1 ? "" : "s"}
                </span>
              </div>
              {data.details.images.length > 0 && (
                <div className="flex gap-2 overflow-x-auto pb-1">
                  {data.details.images.slice(0, 6).map((src) => (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img key={src} src={src} alt="" referrerPolicy="no-referrer" className="h-20 w-20 shrink-0 rounded-lg object-contain bg-white" />
                  ))}
                </div>
              )}
              {data.details.specifications.length > 0 && (
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
                  {data.details.specifications.slice(0, 20).map((s, i) => (
                    <React.Fragment key={i}>
                      <dt className="text-white/40">{s.name}</dt>
                      <dd className="text-white/80">{s.value}</dd>
                    </React.Fragment>
                  ))}
                </dl>
              )}
              {data.details.sellers.length > 0 && (
                <ul className="text-xs divide-y divide-white/[0.05]">
                  {data.details.sellers.map((s, i) => (
                    <li key={i} className="flex items-center justify-between py-1.5">
                      <span className="text-white/70">
                        {s.name}
                        {s.availability ? <span className="text-white/40"> · {s.availability.replace(/_/g, " ")}</span> : null}
                      </span>
                      <span className="flex items-center gap-2 text-white/80">
                        {money(s.price, s.currency)}
                        {safeUrl(s.url) && (
                          <a href={safeUrl(s.url)} target="_blank" rel="noopener noreferrer nofollow" className="text-teal-300">
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-[11px] text-white/35">
                From the Google Shopping listing you confirmed. The first picture is used as the product photo only if you
                hadn&apos;t added one.
              </p>
            </div>
          )}

          {status === "failed" && <p className="text-xs text-rose-300">{data?.error}</p>}
          {status === "dismissed" && <p className="text-xs text-white/50">No match chosen. Try a more specific search.</p>}

          {canSearch && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act(() => startProductEnrichment(token, productId, keyword.trim() || undefined));
              }}
              className="space-y-2"
            >
              {!data && (
                <p className="text-xs text-white/50">
                  Look this product up on Google Shopping to add pictures, specifications and current market prices. Include
                  the brand and model for the best match.
                </p>
              )}
              <div className="flex gap-2">
                <input
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  className="flex-1 rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2 text-sm text-white focus:outline-none focus:border-amber-500/50"
                />
                <button
                  type="submit"
                  disabled={busy || keyword.trim().length < 2}
                  className="flex items-center gap-2 rounded-xl bg-amber-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-amber-300 disabled:opacity-50"
                >
                  {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
                  {data ? "Search again" : "Find on Google Shopping"}
                </button>
              </div>
            </form>
          )}
        </>
      )}
      {error && <p className="text-xs text-rose-300">{error}</p>}
    </GlassCard>
  );
}
