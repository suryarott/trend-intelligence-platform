"use client";

import React, { useState } from "react";
import { Gauge, Loader2 } from "lucide-react";
import { ApiError, FlipkartVelocity as Listing, getFlipkartVelocity, PhraseVelocity } from "@/lib/api";
import { count } from "@/lib/utils";

const TH = "px-2 py-1.5 text-left text-[10px] font-medium uppercase tracking-wider text-white/40";
const TD = "px-2 py-1.5 text-[11px] text-white/75 tabular-nums";

/** "▲ 3.5/wk", "▼ 2/wk", "new" (not in the comparison read), or "—" before there is a read a week older. */
export function paceCell(v: Listing, compared: boolean): string {
  if (!compared) return "—";
  if (v.rank_before === null) return "new";
  if (!v.places_per_week) return "same";
  return `${v.places_per_week > 0 ? "▲" : "▼"} ${Math.abs(v.places_per_week)}/wk`;
}

function PhraseTable({ p }: { p: PhraseVelocity }) {
  const compared = p.compared_on !== null;
  return (
    <div className="space-y-1">
      <p className="text-[11px] text-white/60">
        “{p.phrase}”
        <span className="ml-1 text-white/35">
          {p.captured_on ? `· read ${p.captured_on}${compared ? `, compared with ${p.compared_on}` : " (a read a week older is needed for a pace)"}` : "· no Flipkart read yet"}
        </span>
      </p>
      {p.listings.length > 0 && (
        <table className="w-full min-w-[640px]">
          <thead><tr><th className={TH}>#</th><th className={TH}>Listing</th><th className={TH}>Rank pace</th><th className={TH}>Ratings / day</th><th className={TH}>Ratings</th><th className={TH}>Price</th></tr></thead>
          <tbody>
            {p.listings.map((v) => (
              <tr key={`${v.rank}-${v.url}`} className={`border-t border-white/[0.05] ${v.yours ? "bg-teal-400/[0.06]" : ""}`}>
                <td className={TD}>{v.rank}</td>
                <td className={`${TD} max-w-[280px] truncate`}>
                  <a href={v.url} target="_blank" rel="noreferrer" className="hover:underline">{v.title}</a>
                  {v.yours && <span className="ml-1 text-teal-300">yours</span>}
                </td>
                <td className={TD}>{paceCell(v, compared)}</td>
                <td className={TD}>{v.ratings_per_day === null ? "—" : v.ratings_per_day}</td>
                <td className={TD}>{v.rating_count === null ? "—" : count(v.rating_count)}</td>
                <td className={TD}>₹{count(v.price)}{v.discount_pct ? <span className="ml-1 text-white/45">−{v.discount_pct}%</span> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** India: how fast the top Flipkart listings of a product's phrases gather ratings and climb. Flipkart shows no unit sales, so this is a
 * pace to compare listings by, never a sales estimate. Loaded on demand. */
export function FlipkartVelocity({ token, productId }: { token: string; productId: string }) {
  const [data, setData] = useState<PhraseVelocity[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = () => {
    setLoading(true);
    setError(null);
    getFlipkartVelocity(token, productId).then(setData)
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the Flipkart velocity; try again."))
      .finally(() => setLoading(false));
  };
  return (
    <div className="mx-5 mt-3 space-y-2">
      {data === null ? (
        <button type="button" onClick={load} disabled={loading} className="inline-flex items-center gap-1.5 text-[11px] text-teal-300 hover:underline disabled:opacity-50">
          {loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <Gauge className="h-3 w-3" />} Flipkart velocity
        </button>
      ) : (
        <div className="space-y-3 overflow-x-auto rounded-xl border border-white/[0.08] p-3">
          <p className="text-[10px] text-white/40">
            New ratings a day and places climbed a week on Flipkart&apos;s search page (ads included). Flipkart shows no sales: ratings lag sales,
            so read this as a pace to compare listings by, not units sold.
          </p>
          {data.map((p) => <PhraseTable key={p.phrase} p={p} />)}
        </div>
      )}
      {error && <p role="alert" className="text-[11px] text-rose-300">{error}</p>}
    </div>
  );
}
