"use client";

import React, { useEffect, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import {
  addListingChange, ApiError, getPage1, ListingChange, ListingChangeKind, Page1Report, RankPoint, removeListingChange,
} from "@/lib/api";

export const PAGE1 = 16; // apps/api app/rank_tracking.py PAGE1: the cautious end of Amazon's desktop page 1 (about 16-22 organic results)
const KINDS: { value: ListingChangeKind; label: string }[] = [
  { value: "title", label: "Title" }, { value: "price", label: "Price" }, { value: "images", label: "Images" },
  { value: "coupon", label: "Coupon or deal" }, { value: "other", label: "Other" },
];
export const MIN_READS_AFTER = 2;

const where = (rank: number | null, depth: number) => (rank === null ? `not in the top ${depth}` : `#${rank}`);

/** How the rank moved since a listing change: the last read before it against the newest read after it, once there are enough reads. */
export function changeEffect(points: RankPoint[], changedOn: string): string {
  const before = [...points].reverse().find((p) => p.captured_on < changedOn);
  const after = points.filter((p) => p.captured_on > changedOn);
  if (after.length < MIN_READS_AFTER) return `Waiting for ${MIN_READS_AFTER} reads after the change (${after.length} so far).`;
  const now = after[after.length - 1];
  if (!before) return `No read before the change; now ${where(now.rank, now.depth)}.`;
  const moved = before.rank !== null && now.rank !== null ? before.rank - now.rank : null;
  const verdict = moved === null ? "" : moved > 0 ? ` · up ${moved}` : moved < 0 ? ` · down ${-moved}` : " · no change";
  return `Before: ${where(before.rank, before.depth)} (${before.captured_on}) → now ${where(now.rank, now.depth)} (${now.captured_on})${verdict}.`;
}

function Figure({ c }: { c: Page1Report["checks"][number] }) {
  if (c.key === "title") return <>{c.met ? "uses the words page 1 shares" : `${c.page1} missing`}</>;
  const fmt = (v: number | null) => (v === null ? "—" : c.key === "price" ? v.toFixed(2) : c.key === "rating" ? v.toFixed(1) : String(Math.round(v)));
  const ref = c.key === "reviews" ? "page 1's lowest quarter" : "page 1's median";
  return <>yours {fmt(c.yours)} · {ref} {fmt(c.page1)}</>;
}

export function Page1Summary({ report }: { report: Page1Report }) {
  if (report.captured_on === null) return <p className="text-xs text-white/45">{report.note ?? "Not read yet."}</p>;
  return (
    <div className="space-y-2 text-xs">
      <p className="text-white/70">
        {report.on_page1 ? <span className="text-teal-300">On page 1 (#{report.rank}). </span>
          : <span>{report.rank === null ? `Not in the top ${report.depth ?? ""}` : `#${report.rank}`}: not on page 1. </span>}
        Compared with the {report.page1_listings} organic page-1 listings read on {report.captured_on}.
        {report.score !== null && <span className="ml-1 text-white">Page-1 readiness {report.score}/100.</span>}
      </p>
      {report.note && <p className="text-white/45">{report.note}</p>}
      {report.checks.length > 0 && (
        <ul className="space-y-1">
          {report.checks.map((c) => (
            <li key={c.key} className="flex gap-2">
              {c.met ? <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-teal-300" aria-label="met" /> : <X className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" aria-label="not met" />}
              <span>
                <span className="text-white/85">{c.label}</span> <span className="text-white/45">(<Figure c={c} />, weight {c.weight})</span>
                {c.action && <span className="block text-white/70">{c.action}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {report.context.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-white/55">{report.context.map((t) => <li key={t}>{t}</li>)}</ul>
      )}
      <p className="text-[10px] text-white/35">
        Amazon&apos;s ranking is not public: these are the traits the listings on page 1 share, not a promise of a place.
      </p>
    </div>
  );
}

/** "Why not page 1?" for one phrase, and the listing changes the client marked, with how the rank moved after each. */
export function Page1Panel({ token, productId, phrase, points, changes, onChanged }: {
  token: string; productId: string; phrase: string; points: RankPoint[]; changes: ListingChange[]; onChanged: () => void;
}) {
  const [report, setReport] = useState<Page1Report | null>(null);
  const [failed, setFailed] = useState(false);
  const [day, setDay] = useState(() => new Date().toISOString().slice(0, 10));
  const [what, setWhat] = useState<ListingChangeKind>("title");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getPage1(token, productId, phrase).then(setReport).catch(() => setFailed(true));
  }, [token, productId, phrase]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await addListingChange(token, productId, day, what, note.trim());
      setNote("");
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the change.");
    }
  };

  return (
    <div className="space-y-3 rounded-lg border border-white/[0.06] p-3">
      <h4 className="text-xs font-semibold text-white">Why not page 1?</h4>
      {failed ? <p className="text-xs text-rose-300">Could not load the page-1 comparison.</p>
        : report === null ? <Loader2 className="h-4 w-4 animate-spin text-white/40" /> : <Page1Summary report={report} />}
      <div className="space-y-1">
        <h4 className="text-xs font-semibold text-white">Listing changes</h4>
        {changes.length === 0 && <p className="text-[11px] text-white/45">Mark a change to see how the rank moves after it.</p>}
        <ul className="space-y-1 text-[11px]">
          {changes.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-2">
              <span className="text-white/45">{c.changed_on}</span>
              <span className="text-white/85">{KINDS.find((k) => k.value === c.what)?.label ?? c.what}</span>
              {c.note && <span className="text-white/55">{c.note}</span>}
              <span className="text-white/65">{changeEffect(points, c.changed_on)}</span>
              <button type="button" onClick={() => removeListingChange(token, c.id).then(onChanged).catch(() => setError("Could not remove the change."))}
                      className="text-white/40 hover:text-rose-300" aria-label={`Remove the ${c.what} change of ${c.changed_on}`}>
                <X className="h-3 w-3" />
              </button>
            </li>
          ))}
        </ul>
        <form onSubmit={save} className="flex flex-wrap items-center gap-2 text-[11px]">
          <input type="date" value={day} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setDay(e.target.value)} aria-label="Day of the change"
                 className="rounded border border-white/10 bg-transparent px-1.5 py-0.5 text-white/80" />
          <select value={what} onChange={(e) => setWhat(e.target.value as ListingChangeKind)} aria-label="What changed"
                  className="rounded border border-white/10 bg-surface-raised px-1.5 py-0.5 text-white/80">
            {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="What you changed (optional)" aria-label="Note"
                 className="min-w-[180px] flex-1 rounded border border-white/10 bg-transparent px-1.5 py-0.5 text-white/80" />
          <button type="submit" className="rounded border border-teal-300/40 px-2 py-0.5 text-teal-200 hover:bg-teal-300/10">Mark change</button>
        </form>
        {error && <p className="text-[11px] text-rose-300">{error}</p>}
      </div>
    </div>
  );
}
