"use client";

import React, { useState } from "react";
import { Loader2, PenLine } from "lucide-react";
import { KeywordGap, ListingGaps as Gaps } from "@/lib/api";
import { count } from "@/lib/utils";

/** The evidence for one missing term, in one line: "in 7 of the top 10 listings · 12,400 searches a month · +35% · Amazon suggests it". */
export function evidenceLine(gap: KeywordGap, topListings: number): string {
  const parts: string[] = [];
  if (gap.in_top_listings !== null) parts.push(`in ${gap.in_top_listings} of the top ${topListings} listings`);
  if (gap.search_volume !== null) parts.push(`${count(gap.search_volume)} searches a month`);
  if (gap.change_pct !== null) parts.push(`${gap.change_pct > 0 ? "+" : ""}${Math.round(gap.change_pct)}%`);
  if (gap.sources.includes("related")) parts.push("Amazon suggests it");
  if (gap.in_description) parts.push("already in your description");
  return parts.join(" · ");
}

/** The missing keywords for one product, to pick from and draft a new title with. */
export function ListingGaps({ gaps, drafting, onDraft }: { gaps: Gaps; drafting: boolean; onDraft: (keywords: string[]) => void }) {
  const [picked, setPicked] = useState<string[]>([]);
  const toggle = (term: string) => setPicked((now) => (now.includes(term) ? now.filter((t) => t !== term) : [...now, term]));
  const any = gaps.phrases.some((p) => p.gaps.length > 0);
  return (
    <div className="mx-5 mt-3 space-y-3 rounded-xl border border-amber-400/20 bg-amber-400/[0.04] p-4 text-xs text-white/80">
      <div>
        <p className="text-[11px] uppercase tracking-wider text-amber-300">Missing keywords</p>
        <p className="mt-1 text-white/60">
          Compared with {gaps.title_source === "amazon" ? "your live Amazon title" : "your product name here (your listing was not in the Amazon results we read)"}: <span className="text-white/85">“{gaps.title}”</span>
        </p>
      </div>
      {gaps.phrases.map((p) => (
        <div key={p.phrase} className="space-y-1">
          <p className="font-medium text-white/70">“{p.phrase}”{p.tracked && <span className="ml-1 text-[10px] font-normal text-white/40">tracked</span>}{p.captured_on && <span className="ml-1 text-[10px] font-normal text-white/35">· top listings read {p.captured_on}</span>}</p>
          {p.gaps.length === 0 ? (
            <p className="text-white/45">{p.top_listings === 0 && p.captured_on === null ? "No Amazon read for this phrase yet." : "Nothing missing: your title already has the words that matter here."}</p>
          ) : (
            <ul className="space-y-1">
              {p.gaps.map((g) => (
                <li key={g.term}>
                  <label className="flex cursor-pointer items-start gap-2">
                    <input type="checkbox" className="mt-0.5" checked={picked.includes(g.term)} onChange={() => toggle(g.term)} />
                    <span><span className="text-white">{g.term}</span> <span className="text-white/45">· add “{g.missing.join(" ")}” · {evidenceLine(g, p.top_listings)}</span></span>
                  </label>
                </li>
              ))}
            </ul>
          )}
          {p.covered.length > 0 && <p className="text-[10px] text-white/35">Already in your title: {p.covered.slice(0, 6).join(", ")}</p>}
        </div>
      ))}
      {any && (
        <button type="button" onClick={() => onDraft(picked)} disabled={drafting || picked.length === 0}
          className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/30 px-3 py-1.5 text-xs text-amber-200 hover:bg-amber-400/10 disabled:opacity-50">
          {drafting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PenLine className="h-3.5 w-3.5" />} Draft title with selected ({picked.length})
        </button>
      )}
    </div>
  );
}
