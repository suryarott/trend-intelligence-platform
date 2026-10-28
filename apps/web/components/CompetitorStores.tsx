"use client";

import React, { useEffect, useState } from "react";
import { ExternalLink, Store } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { getCompetitorStoreWeek, getStoreMatches, StoreMatch, StoreWeek } from "@/lib/api";
import { MARKET } from "@/lib/market";

// Competitor stores read through Firecrawl (apps/api app/competitor_stores.py): what the stores' own pages showed. A Shopify store's product
// list has no currency, so a missing one is shown in the market's currency.

function money(value: number | string | null | undefined, currency: string | null | undefined) {
  const n = typeof value === "string" ? Number(value) : value;
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency: currency || MARKET.currency }).format(n);
  } catch {
    return `${n} ${currency || MARKET.currency}`;
  }
}

function safeUrl(url: string | null | undefined): string | undefined {
  return url && url.startsWith("https://") ? url : undefined;
}

function Linked({ url, children }: { url: string | null | undefined; children: React.ReactNode }) {
  const href = safeUrl(url);
  return href ? <a href={href} target="_blank" rel="noopener noreferrer" className="text-white hover:text-teal-200">{children} <ExternalLink className="inline h-3 w-3" /></a> : <span className="text-white">{children}</span>;
}

const STOCK: Record<string, string> = { in_stock: "In stock", out_of_stock: "Out of stock", preorder: "Pre-order", unknown: "Stock unknown" };

/** The pricing overview card: this week at the competitor stores that matter to the client. Renders nothing when no store is set up. */
export function CompetitorStoresCard({ token }: { token: string }) {
  const [week, setWeek] = useState<StoreWeek | null>(null);

  useEffect(() => {
    getCompetitorStoreWeek(token).then(setWeek).catch(() => setWeek(null)); // a bonus beside the table: no error box
  }, [token]);

  if (!week || week.stores.length === 0) return null;
  const quiet = !week.new_products.length && !week.price_moves.length && !week.stockouts.length;
  return (
    <GlassCard className="p-5">
      <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Store className="h-3.5 w-3.5" /> COMPETITOR STORES</div>
      <p className="mb-4 text-xs text-white/50">This week on the stores&apos; own pages: {week.stores.join(", ")}. Read about once a week.</p>
      {quiet ? (
        <p className="text-sm text-white/60">No new products, price changes or stockouts at these stores this week.</p>
      ) : (
        <div className="grid gap-5 md:grid-cols-3">
          <section aria-label="New products">
            <h3 className="mb-2 text-xs uppercase tracking-wider text-white/40">New products</h3>
            {week.new_products.length === 0 ? <p className="text-xs text-white/40">None this week.</p> : (
              <ul className="space-y-2 text-sm">
                {week.new_products.map((p) => (
                  <li key={`${p.domain}${p.url}`}><Linked url={p.url}>{p.title}</Linked><div className="text-[11px] text-white/40">{p.domain} · {p.seen_on}</div></li>
                ))}
              </ul>
            )}
          </section>
          <section aria-label="Biggest price moves">
            <h3 className="mb-2 text-xs uppercase tracking-wider text-white/40">Biggest price moves</h3>
            {week.price_moves.length === 0 ? <p className="text-xs text-white/40">None this week.</p> : (
              <ul className="space-y-2 text-sm">
                {week.price_moves.map((m) => (
                  <li key={`${m.domain}${m.product_key}`}>
                    <Linked url={m.url}>{m.title ?? "A product"}</Linked>
                    <div className="text-[11px] text-white/40">
                      {m.domain} · {money(m.previous_price, m.currency)} → {money(m.price, m.currency)}{" "}
                      <span className={(m.change_pct ?? 0) < 0 ? "text-emerald-300" : "text-amber-300"}>{(m.change_pct ?? 0) > 0 ? "+" : ""}{m.change_pct}%</span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section aria-label="Stockouts">
            <h3 className="mb-2 text-xs uppercase tracking-wider text-white/40">Went out of stock</h3>
            {week.stockouts.length === 0 ? <p className="text-xs text-white/40">None this week.</p> : (
              <ul className="space-y-2 text-sm">
                {week.stockouts.map((m) => (
                  <li key={`${m.domain}${m.product_key}`}><Linked url={m.url}>{m.title ?? "A product"}</Linked><div className="text-[11px] text-white/40">{m.domain} · in stock on {m.previous_on}</div></li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </GlassCard>
  );
}

/** Product Detail: the competitor store products closest to this one, with the last two prices. Renders nothing when none match. */
export function StoreMatchesCard({ token, productId }: { token: string; productId: string }) {
  const [rows, setRows] = useState<StoreMatch[]>([]);

  useEffect(() => {
    getStoreMatches(token, productId).then(setRows).catch(() => setRows([]));
  }, [token, productId]);

  if (rows.length === 0) return null;
  return (
    <GlassCard className="overflow-x-auto p-5">
      <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Store className="h-3.5 w-3.5" /> AT COMPETITOR STORES</div>
      <p className="mb-3 text-xs text-white/50">Products on competitor stores&apos; own pages whose names share most words with this one. Matched by name, so check it is the same kind of product.</p>
      <table className="w-full text-left text-sm">
        <thead className="text-[11px] uppercase tracking-wider text-white/40">
          <tr><th className="py-2 pr-3">Product</th><th className="py-2 pr-3">Price</th><th className="py-2 pr-3">Before</th><th className="py-2 pr-3">Stock</th><th className="py-2">Read</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.domain}${r.url}`} className="border-t border-white/[0.06]">
              <td className="py-2 pr-3"><Linked url={r.url}>{r.title ?? "A product"}</Linked><div className="text-[11px] text-white/40">{r.domain} · {Math.round(r.match * 100)}% of the name&apos;s words</div></td>
              <td className="py-2 pr-3 font-mono text-white/80">{money(r.price, r.currency)}{r.compare_at_price ? <span className="ml-1 text-[11px] text-white/40 line-through">{money(r.compare_at_price, r.currency)}</span> : null}</td>
              <td className="py-2 pr-3 font-mono text-white/50">{r.previous_price == null ? "—" : money(r.previous_price, r.currency)}</td>
              <td className={`py-2 pr-3 text-xs ${r.availability === "out_of_stock" ? "text-rose-300" : "text-white/60"}`}>{STOCK[r.availability ?? "unknown"] ?? r.availability}</td>
              <td className="py-2 text-xs text-white/45">{r.captured_on}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </GlassCard>
  );
}
