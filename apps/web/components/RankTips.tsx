"use client";

import React, { useState } from "react";
import { Copy, Loader2 } from "lucide-react";
import { getSearchTerms, RankTip, SearchTerms } from "@/lib/api";

export const TIPS_SHOWN = 5;

/** A product's ranking suggestions, most useful first; the rest behind "Show all". */
export function Suggestions({ tips }: { tips: RankTip[] }) {
  const [all, setAll] = useState(false);
  if (tips.length === 0) return null;
  const shown = all ? tips : tips.slice(0, TIPS_SHOWN);
  return (
    <div className="px-5 pt-3 text-xs">
      <h4 className="font-semibold text-white">Suggestions</h4>
      <ul className="mt-1 space-y-1">
        {shown.map((t) => (
          <li key={`${t.kind}-${t.phrase}`} className="flex gap-2">
            <span className={`mt-0.5 shrink-0 rounded-full px-1.5 text-[10px] ${t.surface === "google" ? "bg-sky-300/10 text-sky-200" : "bg-amber-300/10 text-amber-200"}`}>
              {t.surface === "google" ? "Google" : "Amazon"}
            </span>
            <span className="text-white/75">{t.text}</span>
          </li>
        ))}
      </ul>
      {tips.length > TIPS_SHOWN && (
        <button type="button" onClick={() => setAll((a) => !a)} className="mt-1 text-[11px] text-teal-300 hover:underline">
          {all ? "Show fewer" : `Show all ${tips.length}`}
        </button>
      )}
      <p className="mt-1 text-[10px] text-white/35">What the search data shows, not a promise of a place. Mark what you change to see whether it worked.</p>
    </div>
  );
}

/** Amazon backend search terms for one product, read on demand, with a copy button. */
export function SearchTermsBox({ token, productId }: { token: string; productId: string }) {
  const [data, setData] = useState<SearchTerms | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "failed" | "copied">("idle");
  const load = () => {
    setState("loading");
    getSearchTerms(token, productId).then((d) => { setData(d); setState("idle"); }).catch(() => setState("failed"));
  };
  const copy = () => navigator.clipboard?.writeText(data?.terms ?? "").then(() => setState("copied")).catch(() => undefined);
  return (
    <div className="px-5 pt-3 text-xs text-white/60">
      {data === null ? (
        <button type="button" onClick={load} className="text-teal-300 hover:underline" disabled={state === "loading"}>
          {state === "loading" ? <Loader2 className="inline h-3 w-3 animate-spin" /> : "Amazon backend search terms"}
        </button>
      ) : data.words.length === 0 ? (
        <p>No search terms to add: the title already has the searched words we read for its phrases.</p>
      ) : (
        <div className="space-y-1">
          <p className="text-white/70">Amazon backend search terms ({data.bytes} of 250 bytes), from the searched words your title lacks:</p>
          <div className="flex items-start gap-2">
            <code className="flex-1 rounded border border-white/10 bg-white/[0.03] px-2 py-1 text-white/85">{data.terms}</code>
            <button type="button" onClick={copy} className="inline-flex items-center gap-1 text-teal-300 hover:underline">
              <Copy className="h-3 w-3" /> {state === "copied" ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="text-[10px] text-white/35">
            Paste into Seller Central → Edit listing → Keywords → Search terms. Remove any word that is another brand&apos;s name.
          </p>
        </div>
      )}
      {state === "failed" && <p className="text-rose-300">Could not load the search terms.</p>}
    </div>
  );
}
