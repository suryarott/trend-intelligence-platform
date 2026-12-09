"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Download, LineChart, Loader2, Plus, X } from "lucide-react";
import { FlipkartVelocity } from "@/components/FlipkartVelocity";
import { googleCell, GoogleTopList, WebsiteSetting } from "@/components/GoogleRanks";
import { PAGE1, Page1Panel } from "@/components/Page1Panel";
import { SearchTermsBox, Suggestions } from "@/components/RankTips";
import { GlassCard } from "@/components/GlassCard";
import {
  addCompetitor, ApiError, CompetitorRank, downloadRankCsv, FlipkartRank, getListingChanges, getRankEvents, getRankHistory, getRankTracker, ListingChange,
  ProductRanks, RankEvent, RankPoint,
  RankTracker as Tracker, removeCompetitor, RisingPhrase, TrackedRank, trackPhrase, untrackPhrase,
} from "@/lib/api";
import { MARKET } from "@/lib/market";
import { count } from "@/lib/utils";

const TH = "px-3 py-2 text-left text-[10px] font-medium uppercase tracking-wider text-white/40";
const TD = "px-3 py-2 text-xs text-white/75";
const IN = MARKET.code === "IN"; // the Flipkart column: India only

/** What a tracked phrase's rank cell says. A listing missing from the results is "not in the top N", never rank 0. */
export function rankCell(r: TrackedRank): string {
  if (r.status === "no_asin") return "No ASIN";
  if (r.status === "not_read") return "Not read yet";
  if (r.rank === null) return `Not in top ${r.depth}`;
  return `#${r.rank}`;
}

/** A competitor's place next to mine: "Rival #1 ▲1", "Rival not in top 50", with its ad place when it had one. */
export function competitorLine(c: CompetitorRank, depth: number | null): string {
  const name = c.label || c.asin;
  const place = c.rank === null ? `not in top ${depth ?? 50}` : `#${c.rank}`;
  const move = c.change ? ` ${c.change > 0 ? "▲" : "▼"}${Math.abs(c.change)}` : "";
  return `${name} ${place}${move}${c.sponsored_rank ? ` · ad #${c.sponsored_rank}` : ""}`;
}

/** India: the Flipkart listing's page place under the same phrase. A place seen on one reading only is marked (Flipkart reshuffles page
 * one daily), and a move is only shown for a place held on two readings. */
export function flipkartCell(f: FlipkartRank | null | undefined, hasFsn: boolean): string {
  if (!hasFsn) return "Add FSN";
  if (!f) return "Not read yet";
  if (f.rank === null) return `Not in top ${f.depth}`;
  if (!f.held) return `#${f.rank} (1 read)`;
  const move = f.change ? ` ${f.change > 0 ? "▲" : "▼"}${Math.abs(f.change)}` : "";
  return `#${f.rank}${move}`;
}

/** "▲ 6", "▼ 3", "same", or "—" when there is nothing of the same kind to compare with. */
export function changeCell(r: TrackedRank): string {
  if (r.change === null) return "—";
  if (r.change === 0) return "same";
  return `${r.change > 0 ? "▲" : "▼"} ${Math.abs(r.change)}`;
}

/** Why a phrase has no rank yet, in one line. A phrase beyond the client's own products is only read while the paid option is on. */
export function noteFor(r: TrackedRank, newPhrasesOn: boolean): string | null {
  if (r.status === "no_asin") return "Add the product's ASIN as its external ID or SKU in the Product Catalog to track it.";
  if (r.status !== "not_read") return null;
  if (r.tracked_id === null) return "Waiting for its first Amazon read.";
  return newPhrasesOn
    ? "Waiting for its first Amazon read after you added it (new phrases are read daily or weekly, as set)."
    : "Not read yet: phrases beyond your own products are read once the paid “new phrases” option is switched on (ask your admin).";
}

/** "+80% · 5,000/mo" for a surging Google keyword, "Amazon suggests" for one of Amazon's related searches. */
export function risingLine(r: RisingPhrase): string {
  if (r.source === "amazon") return "Amazon suggests";
  const parts = [r.change_pct != null ? `${r.change_pct > 0 ? "+" : ""}${Math.round(r.change_pct)}%` : null, r.search_volume != null ? `${count(r.search_volume)}/mo` : null];
  return parts.filter(Boolean).join(" · ");
}

/** Rank over time; a gap where the listing was not in that read's results. Lower is better, so #1 is at the top. */
export function HistoryChart({ points, changes = [] }: { points: RankPoint[]; changes?: ListingChange[] }) {
  if (points.length === 0) return <p className="text-xs text-white/45">No reads yet.</p>;
  const W = 520, H = 140, PAD = 28;
  const deepest = Math.max(...points.map((p) => p.depth), 10);
  const x = (i: number) => PAD + (points.length === 1 ? (W - 2 * PAD) / 2 : (i * (W - 2 * PAD)) / (points.length - 1));
  const y = (rank: number) => 12 + ((rank - 1) * (H - 32)) / Math.max(deepest - 1, 1);
  const segments: string[] = [];
  let current = "";
  points.forEach((p, i) => {
    if (p.rank === null) {
      if (current) segments.push(current);
      current = "";
    } else current += `${current ? "L" : "M"}${x(i).toFixed(1)},${y(p.rank).toFixed(1)}`;
  });
  if (current) segments.push(current);
  // a listing change sits on the first read on or after its day (between that read and the one before when it fell between them)
  const marks = changes.flatMap((c) => {
    const i = points.findIndex((p) => p.captured_on >= c.changed_on);
    if (i === -1) return [];
    const at = points[i].captured_on === c.changed_on || i === 0 ? x(i) : (x(i - 1) + x(i)) / 2;
    return [{ id: c.id, at, label: `${c.changed_on}: ${c.what} changed${c.note ? ` (${c.note})` : ""}` }];
  });
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full max-w-[520px]" role="img" aria-label="Rank history">
        {[1, 10, deepest].map((r) => (
          <g key={r}>
            <line x1={PAD} x2={W - PAD} y1={y(r)} y2={y(r)} stroke="currentColor" className="text-white/10" strokeDasharray={r === 1 ? undefined : "3 3"} />
            <text x={4} y={y(r) + 3} className="fill-white/40" fontSize="9">#{r}</text>
          </g>
        ))}
        {marks.map((m) => (
          <line key={m.id} x1={m.at} x2={m.at} y1={8} y2={H - 16} stroke="currentColor" className="text-amber-300/70" strokeDasharray="2 2" data-testid="change-mark">
            <title>{m.label}</title>
          </line>
        ))}
        {segments.map((d) => <path key={d} d={d} fill="none" stroke="currentColor" className="text-teal-300" strokeWidth="1.5" />)}
        {points.map((p, i) => p.rank !== null && (
          <circle key={p.captured_on} cx={x(i)} cy={y(p.rank)} r="2.5" className={p.organic ? "fill-teal-300" : "fill-transparent stroke-teal-300"}>
            <title>{`${p.captured_on}: #${p.rank}${p.organic ? "" : " (page place, ads included)"}`}</title>
          </circle>
        ))}
        {points.map((p, i) => p.rank === null && (
          <text key={p.captured_on} x={x(i) - 3} y={H - 6} className="fill-white/35" fontSize="9"><title>{`${p.captured_on}: not in the top ${p.depth}`}</title>×</text>
        ))}
      </svg>
      <p className="text-[10px] text-white/35">{points[0].captured_on} → {points[points.length - 1].captured_on} · × not in the results that day · hollow dot: page place with ads counted (reads before Nov 2026){marks.length > 0 ? " · amber line: a listing change you marked" : ""}</p>
    </div>
  );
}

function PhraseRow({ r, productId, token, onRemove, onFollow, note, fsn, website }: {
  r: TrackedRank; productId: string; token: string; onRemove: () => void; onFollow: (asin: string) => void; note: string | null; fsn: string | null;
  website: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [points, setPoints] = useState<RankPoint[] | null>(null);
  const [changes, setChanges] = useState<ListingChange[]>([]);
  const loadChanges = () => getListingChanges(token, productId).then(setChanges).catch(() => setChanges([]));
  const toggle = () => {
    setOpen((o) => !o);
    if (points === null) {
      getRankHistory(token, productId, r.phrase).then(setPoints).catch(() => setPoints([]));
      loadChanges();
    }
  };
  const amazonRead = r.status === "ranked" || r.status === "not_found";
  const tone = r.change !== null && r.change > 0 ? "text-teal-300" : r.change !== null && r.change < 0 ? "text-rose-300" : "text-white/45";
  return (
    <>
      <tr className="border-t border-white/[0.05]">
        <td className={TD}>
          <span className="text-white/85">{r.phrase}</span>
          {r.tracked_id === null && <span className="ml-2 rounded-full border border-white/10 px-1.5 text-[10px] text-white/40">product phrase</span>}
          {r.tag && <span className="ml-2 rounded-full bg-white/[0.06] px-1.5 text-[10px] text-white/55">{r.tag}</span>}
          {note && <p className="mt-0.5 text-[10px] text-white/40">{note}</p>}
        </td>
        <td className={`${TD} tabular-nums ${r.rank === null ? "text-white/45" : "text-white"}`}>
          {rankCell(r)}
          {r.rank !== null && r.rank <= PAGE1 && <span className="ml-1 rounded-full bg-teal-300/10 px-1.5 text-[10px] text-teal-200">page 1</span>}
          {r.sponsored_rank ? <span className="block text-[10px] text-amber-200/70">ad #{r.sponsored_rank}</span> : null}
        </td>
        <td className={`${TD} tabular-nums ${tone}`}>{changeCell(r)}</td>
        {IN && <td className={`${TD} tabular-nums ${r.flipkart?.rank == null ? "text-white/45" : "text-white"}`}>{flipkartCell(r.flipkart, !!fsn)}</td>}
        {website && (
          <td className={`${TD} tabular-nums ${r.google?.rank == null ? "text-white/45" : "text-white"}`}>
            {googleCell(r.google)}
            {r.google?.rank != null && r.google.position != null && r.google.position !== r.google.rank && (
              <span className="block text-[10px] text-white/40">#{r.google.position} on the page</span>
            )}
          </td>
        )}
        <td className={`${TD} tabular-nums`}>{r.monthly_searches == null ? "—" : count(r.monthly_searches)}</td>
        <td className={`${TD} text-[11px] text-white/60`}>
          {(r.competitors ?? []).length === 0 ? "—" : (r.competitors ?? []).map((c) => <span key={c.asin} className="block tabular-nums">{competitorLine(c, r.depth)}</span>)}
        </td>
        <td className={`${TD} text-white/45`}>{r.captured_on ?? "—"}</td>
        <td className={`${TD} whitespace-nowrap text-right`}>
          {(amazonRead || (website && r.google)) && (
            <button type="button" onClick={toggle} className="inline-flex items-center gap-1 text-[11px] text-teal-300 hover:underline" aria-expanded={open}>
              <LineChart className="h-3 w-3" /> {!amazonRead ? "Google" : r.rank !== null && r.rank <= PAGE1 ? "History" : "Why not page 1?"}
            </button>
          )}
          {r.tracked_id !== null && (
            <button type="button" onClick={onRemove} className="ml-3 inline-flex items-center text-white/40 hover:text-rose-300" aria-label={`Stop tracking ${r.phrase}`}>
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={7 + (IN ? 1 : 0) + (website ? 1 : 0)} className="space-y-2 px-3 pb-3">
            {amazonRead && (points === null ? <Loader2 className="h-4 w-4 animate-spin text-white/40" /> : <HistoryChart points={points} changes={changes} />)}
            {website && r.google && <GoogleTopList token={token} phrase={r.phrase} />}
            {points !== null && amazonRead && <Page1Panel token={token} productId={productId} phrase={r.phrase} points={points} changes={changes} onChanged={loadChanges} />}
            {(r.above ?? []).length > 0 && (
              <div className="text-[11px] text-white/55">
                <p className="text-white/45">{r.rank === null ? "Top listings for this phrase" : "Ranking above you"}:</p>
                <ul className="mt-0.5 space-y-0.5">
                  {(r.above ?? []).map((x) => (
                    <li key={x.asin} className="flex flex-wrap items-center gap-2">
                      <span className="tabular-nums text-white/75">#{x.rank}</span>
                      <span className="min-w-0 truncate">{x.title ?? x.asin}</span>
                      <span className="font-mono text-[10px] text-white/30">{x.asin}</span>
                      <button type="button" onClick={() => onFollow(x.asin)} className="text-teal-300 hover:underline">Follow as competitor</button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

function AddPhrase({ product, available, token, onAdded }: { product: ProductRanks; available: string[]; token: string; onAdded: () => void }) {
  const [phrase, setPhrase] = useState("");
  const [tag, setTag] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const taken = new Set(product.phrases.map((r) => r.phrase));
  const listId = `phrases-${product.product_id}`;
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (!phrase.trim()) return;
    setBusy(true);
    setError(null);
    trackPhrase(token, product.product_id, phrase, tag).then(() => { setPhrase(""); setTag(""); onAdded(); })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not add the phrase; try again."))
      .finally(() => setBusy(false));
  };
  return (
    <form onSubmit={add} className="flex flex-wrap items-center gap-2 px-5 pb-4">
      <input list={listId} value={phrase} onChange={(e) => setPhrase(e.target.value)} placeholder="Track another phrase…" maxLength={100}
             aria-label={`Phrase to track for ${product.product}`} className="min-w-0 flex-1 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-xs text-white placeholder:text-white/30" />
      <datalist id={listId}>{available.filter((p) => !taken.has(p)).map((p) => <option key={p} value={p} />)}</datalist>
      <input value={tag} onChange={(e) => setTag(e.target.value)} placeholder="Tag (optional)" maxLength={40} aria-label="Tag"
             className="w-32 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-xs text-white placeholder:text-white/30" />
      <button type="submit" disabled={busy || !phrase.trim()} className="inline-flex items-center gap-1 rounded-lg border border-teal-400/30 px-3 py-1.5 text-xs text-teal-200 hover:bg-teal-400/10 disabled:opacity-50">
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />} Track
      </button>
      {error && <p className="w-full text-xs text-rose-300">{error}</p>}
    </form>
  );
}

function Competitors({ p, token, onChange }: { p: ProductRanks; token: string; onChange: () => void }) {
  const [asin, setAsin] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  if (!p.asin) return null;
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (!asin.trim()) return;
    setError(null);
    addCompetitor(token, p.product_id, asin.trim(), label).then(() => { setAsin(""); setLabel(""); onChange(); })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not add the competitor; try again."));
  };
  return (
    <div className="px-5 pt-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] uppercase tracking-wider text-white/40">Competitors</span>
        {(p.competitors ?? []).map((c) => (
          <span key={c.id} className="inline-flex items-center gap-1 rounded-full border border-white/10 px-2 py-0.5 text-white/70">
            {c.label || c.asin}
            <button type="button" aria-label={`Stop following ${c.label || c.asin}`} className="text-white/40 hover:text-rose-300"
                    onClick={() => removeCompetitor(token, c.id).then(onChange).catch(() => setError("Could not remove it; try again."))}>
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        <form onSubmit={add} className="flex flex-wrap items-center gap-1">
          <input value={asin} onChange={(e) => setAsin(e.target.value)} placeholder="Competitor ASIN" maxLength={10} aria-label={`Competitor ASIN for ${p.product}`}
                 className="w-32 rounded-lg border border-white/10 bg-white/[0.03] px-2 py-1 font-mono text-[11px] text-white placeholder:text-white/30" />
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Name (optional)" maxLength={80} aria-label="Competitor name"
                 className="w-32 rounded-lg border border-white/10 bg-white/[0.03] px-2 py-1 text-[11px] text-white placeholder:text-white/30" />
          <button type="submit" disabled={!asin.trim()} className="rounded-lg border border-teal-400/30 px-2 py-1 text-[11px] text-teal-200 hover:bg-teal-400/10 disabled:opacity-50">Follow</button>
        </form>
      </div>
      {error && <p className="mt-1 text-rose-300">{error}</p>}
    </div>
  );
}

function Rising({ items, onTrack }: { items: RisingPhrase[]; onTrack: (phrase: string) => void }) {
  if (items.length === 0) return null;
  return (
    <div className="px-5 pt-3 text-xs">
      <p className="text-[10px] uppercase tracking-wider text-white/40">Rising around this product</p>
      <ul className="mt-1 flex flex-wrap gap-2">
        {items.map((r) => (
          <li key={r.phrase} className="inline-flex items-center gap-2 rounded-lg border border-white/10 bg-white/[0.02] px-2 py-1">
            <span className="text-white/80">{r.phrase}</span>
            <span className={r.source === "google" ? "text-teal-300 tabular-nums" : "text-amber-200/70"}>{risingLine(r)}</span>
            <button type="button" onClick={() => onTrack(r.phrase)} className="text-teal-300 hover:underline" aria-label={`Track ${r.phrase}`}>Track</button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Changes({ events }: { events: RankEvent[] }) {
  if (events.length === 0) return null;
  return (
    <GlassCard className="p-4">
      <h3 className="text-xs font-semibold text-white">Rank changes in the last 30 days</h3>
      <ul className="mt-2 space-y-1 text-xs">
        {events.slice(0, 10).map((e) => (
          <li key={e.id} className={e.kind === "moved_up" || e.kind === "entered_top10" || e.kind === "entered_page1" || e.kind === "found" ? "text-teal-200" : "text-rose-200"}>
            <span className="text-white/35">{e.captured_on}</span> {e.headline}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[10px] text-white/35">Get these by email or webhook: Alert Rules → “My Amazon ranks move”.</p>
    </GlassCard>
  );
}

function Overview({ p }: { p: ProductRanks }) {
  const moved = p.top10 - p.top10_before;
  const items = [
    ["Top 10", `${p.top10}${moved ? ` (${moved > 0 ? "+" : ""}${moved} this week)` : ""}`],
    ["Top 50", String(p.top50)],
    ["Not found", String(p.not_found)],
    ["Not read yet", String(p.not_read)],
  ];
  return (
    <dl className="flex flex-wrap gap-2 px-5 pt-3">
      {items.map(([k, v]) => (
        <div key={k} className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-1.5">
          <dt className="text-[10px] uppercase tracking-wider text-white/40">{k}</dt>
          <dd className="text-sm font-semibold tabular-nums text-white">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function RankTracker({ token }: { token: string }) {
  const [data, setData] = useState<Tracker | null>(null);
  const [events, setEvents] = useState<RankEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    getRankTracker(token).then(setData).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load your ranks."));
    getRankEvents(token).then(setEvents).catch(() => setEvents([]));
  }, [token]);
  useEffect(load, [load]);

  const remove = (id: string) => untrackPhrase(token, id).then(load).catch(() => setError("Could not remove the phrase; try again."));
  const trackRising = (productId: string, phrase: string) => trackPhrase(token, productId, phrase).then(load)
    .catch((e) => setError(e instanceof ApiError ? e.message : "Could not track that phrase; try again."));
  const follow = (productId: string, asin: string) => addCompetitor(token, productId, asin).then(load)
    .catch((e) => setError(e instanceof ApiError ? e.message : "Could not follow that listing; try again."));

  if (error) return <p className="text-sm text-rose-300">{error}</p>;
  if (!data) return <Loader2 className="h-5 w-5 animate-spin text-white/40" />;
  if (data.products.length === 0) return <p className="text-sm text-white/50">Add products in the Product Catalog to track where they rank.</p>;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-3xl text-xs text-white/45">
          {MARKET.amazon} organic results (sponsored slots not counted), top 50; an ad place is shown apart. Each phrase is read about every{" "}
          {data.refresh_days} days{data.as_of ? `; newest read ${data.as_of}` : ""}. You track {data.tracked} of {data.cap} extra phrases.
        </p>
        <button type="button" onClick={() => downloadRankCsv(token).catch(() => setError("Could not download the export; try again."))}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 px-3 py-1.5 text-xs text-white/70 hover:text-white">
          <Download className="h-3.5 w-3.5" /> Export CSV
        </button>
      </div>
      <WebsiteSetting token={token} website={data.website ?? null} googleOn={data.google_on ?? false} onSaved={load} />
      <Changes events={events} />
      {data.products.map((p) => (
        <GlassCard key={p.product_id} className="p-0">
          <div className="px-5 pt-4">
            <h3 className="text-sm font-semibold text-white">{p.product}</h3>
            <p className="text-[11px] text-white/40">
              {p.asin ? <span className="font-mono">{p.asin}</span> : "No ASIN yet"}
              {IN && <> · {p.flipkart_fsn ? <span className="font-mono">FSN {p.flipkart_fsn}</span> : "No Flipkart FSN yet (add it on the product page)"}</>}
            </p>
          </div>
          <Overview p={p} />
          <Suggestions tips={p.tips ?? []} />
          {p.asin && <SearchTermsBox token={token} productId={p.product_id} />}
          {IN && <FlipkartVelocity token={token} productId={p.product_id} />}
          <Competitors p={p} token={token} onChange={load} />
          <Rising items={data.rising?.[p.product_id] ?? []} onTrack={(phrase) => trackRising(p.product_id, phrase)} />
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[760px]">
              <thead><tr><th className={TH}>Phrase</th><th className={TH}>Rank</th><th className={TH}>Week</th>{IN && <th className={TH}>Flipkart</th>}{data.website && <th className={TH}>Google</th>}<th className={TH}>Searches / month</th><th className={TH}>Competitors</th><th className={TH}>Read</th><th className={TH} /></tr></thead>
              <tbody>
                {p.phrases.map((r) => (
                  <PhraseRow key={r.phrase} r={r} productId={p.product_id} token={token} onRemove={() => r.tracked_id && remove(r.tracked_id)}
                             onFollow={(asin) => follow(p.product_id, asin)} note={noteFor(r, data.new_phrases_on ?? false)}
                             fsn={p.flipkart_fsn ?? null} website={data.website ?? null} />
                ))}
              </tbody>
            </table>
          </div>
          <div className="h-3" />
          <AddPhrase product={p} available={data.available_phrases} token={token} onAdded={load} />
        </GlassCard>
      ))}
    </div>
  );
}
