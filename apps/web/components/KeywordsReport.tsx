"use client";

import React, { useEffect, useState } from "react";
import { Copy, Loader2, PenLine, Search, TrendingUp } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, getKeywords, getListingGaps, KeywordRow, Keywords, ListingCopy, ListingGaps as Gaps, ListingRank, PhraseKeywords, writeListingCopy } from "@/lib/api";
import { ListingGaps } from "@/components/ListingGaps";
import { count, formatCurrency } from "@/lib/utils";

/** 22 → "+22%"; a percent value, not a share. */
export const change = (row: KeywordRow) => (row.change_pct == null ? "—" : `${row.change_pct > 0 ? "+" : ""}${Math.round(row.change_pct)}%`);

/** What a click figure means, in one line: "86 clicks · 2.9% of 2,990 ad views". */
export function clicksLine(row: KeywordRow): string {
  if (row.clicks == null) return "—";
  const clicks = `${count(row.clicks)} ${row.clicks === 1 ? "click" : "clicks"}`;
  return row.ctr_pct == null ? clicks : `${clicks} · ${row.ctr_pct}% of ${count(row.impressions)} ad views`;
}

/** The copy as plain text, ready to paste into a listing. */
export function copyText(copy: ListingCopy): string {
  return [
    `Title: ${copy.title}`, "", "Bullets:", ...copy.bullets.map((b) => `- ${b}`), "", "Description:", copy.description, "",
    "FAQs:", ...copy.faqs.flatMap((f) => [`Q: ${f.question}`, `A: ${f.answer}`]),
  ].join("\n");
}

const TH = "px-3 py-2 text-left text-[10px] font-medium uppercase tracking-wider text-white/40";
const TD = "px-3 py-2 text-xs text-white/75";

function Change({ row }: { row: KeywordRow }) {
  const tone = row.surging ? "text-emerald-300" : (row.change_pct ?? 0) < 0 ? "text-rose-300" : "text-white/70";
  return <span className={`font-mono ${tone}`} title={row.change_basis ?? undefined}>{change(row)}</span>;
}

function KeywordTable({ rows, google }: { rows: KeywordRow[]; google: boolean }) {
  if (!rows.length) return <p className="px-5 pb-4 text-xs text-white/40">No {google ? "Google" : "Amazon"} keywords for this phrase yet.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px]">
        <thead>
          <tr><th className={TH}>Keyword</th><th className={TH}>Searches / month</th><th className={TH}>{google ? "3-month change" : "Change"}</th>
            {google && <><th className={TH}>Intent</th><th className={TH}>Difficulty</th><th className={TH}>Cost per click</th></>}<th className={TH}>Clicks (Bing ads)</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.keyword} className="border-t border-white/[0.04]">
              <td className={`${TD} text-white/90`}>{row.keyword}{row.surging && <span className="ml-2 rounded-full bg-emerald-500/15 px-1.5 text-[10px] text-emerald-200">surging</span>}</td>
              <td className={`${TD} font-mono`}>{count(row.search_volume)}</td>
              <td className={TD}><Change row={row} /></td>
              {google && <><td className={TD}>{row.intent ?? "—"}</td><td className={`${TD} font-mono`}>{row.difficulty ?? "—"}</td><td className={`${TD} font-mono`}>{formatCurrency(row.cpc, "USD")}</td></>}
              <td className={`${TD} whitespace-nowrap`}>{clicksLine(row)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CopyPanel({ copy }: { copy: ListingCopy }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="mx-5 mb-5 space-y-3 rounded-xl border border-teal-400/20 bg-teal-400/[0.04] p-4 text-sm text-white/85">
      <div className="flex items-center justify-between gap-3">
        <span className="text-[11px] uppercase tracking-wider text-teal-300">Suggested listing copy</span>
        <button type="button" onClick={() => navigator.clipboard?.writeText(copyText(copy)).then(() => setCopied(true)).catch(() => undefined)}
          className="inline-flex items-center gap-1 text-xs text-teal-300 hover:text-teal-200"><Copy className="h-3.5 w-3.5" />{copied ? "Copied" : "Copy all"}</button>
      </div>
      <p className="font-semibold text-white">{copy.title}</p>
      <ul className="list-disc space-y-1 pl-5 text-xs">{copy.bullets.map((b) => <li key={b}>{b}</li>)}</ul>
      <p className="text-xs leading-5">{copy.description}</p>
      {copy.faqs.length > 0 && <div className="space-y-2 text-xs">{copy.faqs.map((f) => <div key={f.question}><p className="font-medium text-white">{f.question}</p><p className="text-white/70">{f.answer}</p></div>)}</div>}
      <p className="text-[10px] text-white/40">Written by AI around: {copy.keywords.slice(0, 8).join(", ")}{copy.keywords.length > 8 ? "…" : ""}. Check every claim before you publish it.</p>
    </div>
  );
}

/** "#8 on Amazon, up 22 since Sep 23", or "Not in the top 54" — a listing missing from the results is never rank 0. */
export function rankLine(r: ListingRank): string {
  if (r.rank === null) return `Not in the top ${r.depth} on Amazon`;
  const move = r.change === null || r.before_on === null ? "" : r.change === 0 ? `, same as ${r.before_on}` : `, ${r.change > 0 ? "up" : "down"} ${Math.abs(r.change)} since ${r.before_on}`;
  return `#${r.rank} on Amazon${move}`;
}

function Ranks({ ranks }: { ranks: ListingRank[] }) {
  if (ranks.length === 0) return null;
  return (
    <div className="mx-5 mt-3 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
      <p className="text-[11px] font-medium text-white/55">Your listings in Amazon search <span className="font-normal text-white/35">· read {ranks[0].captured_on}</span></p>
      <ul className="mt-1 space-y-0.5 text-xs">
        {ranks.map((r) => (
          <li key={r.asin} className="flex flex-wrap justify-between gap-x-3">
            <span className="text-white/75">{r.product} <span className="font-mono text-[10px] text-white/30">{r.asin}</span></span>
            <span className={`tabular-nums ${r.rank === null ? "text-white/45" : r.change !== null && r.change > 0 ? "text-teal-300" : r.change !== null && r.change < 0 ? "text-rose-300" : "text-white/75"}`}>{rankLine(r)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function PhraseCard({ phrase, token }: { phrase: PhraseKeywords; token: string }) {
  const [copy, setCopy] = useState<ListingCopy | null>(null);
  const [writing, setWriting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [gaps, setGaps] = useState<Gaps | null>(null);
  const [finding, setFinding] = useState(false);
  const canWrite = phrase.kind === "product" && phrase.captured_on !== null && phrase.product_ids.length > 0;
  const canFind = phrase.kind === "product" && phrase.product_ids.length > 0;
  const write = (keywords: string[] = []) => {
    setWriting(true);
    setError(null);
    writeListingCopy(token, phrase.product_ids[0], keywords).then(setCopy)
      .catch((e) => setError(e instanceof ApiError && e.status < 500 ? e.message : "The listing writer is busy or unavailable right now; try again in a minute."))
      .finally(() => setWriting(false));
  };
  const find = () => {
    setFinding(true);
    setError(null);
    getListingGaps(token, phrase.product_ids[0]).then(setGaps)
      .catch((e) => setError(e instanceof ApiError && e.status < 500 ? e.message : "Could not check the listing right now; try again in a minute."))
      .finally(() => setFinding(false));
  };
  return (
    <GlassCard className="p-0">
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-4">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white">“{phrase.phrase}”{phrase.kind === "idea" && <span className="rounded-full border border-white/10 px-2 text-[10px] font-normal text-white/50">market idea</span>}</h3>
          <p className="mt-0.5 text-[11px] text-white/40">{phrase.products.join(", ")}{phrase.captured_on ? ` · read ${phrase.captured_on}` : ""}</p>
        </div>
        <div className="flex flex-wrap gap-2">
        {canFind && (
          <button type="button" onClick={find} disabled={finding} className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/30 px-3 py-1.5 text-xs text-amber-200 hover:bg-amber-400/10 disabled:opacity-50">
            {finding ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />} Find missing keywords
          </button>
        )}
        {canWrite && (
          <button type="button" onClick={() => write()} disabled={writing} className="inline-flex items-center gap-1.5 rounded-lg border border-teal-400/30 px-3 py-1.5 text-xs text-teal-200 hover:bg-teal-400/10 disabled:opacity-50">
            {writing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PenLine className="h-3.5 w-3.5" />} Write listing copy
          </button>
        )}
        </div>
      </div>
      <Ranks ranks={phrase.ranks ?? []} />
      {gaps && <ListingGaps gaps={gaps} drafting={writing} onDraft={write} />}
      {writing && <p className="mx-5 mt-3 text-xs text-white/50">Writing… this can take up to a minute.</p>}
      {error && <p className="mx-5 mt-3 text-xs text-rose-300">{error}</p>}
      {phrase.captured_on === null ? (
        <p className="px-5 py-4 text-xs text-white/45">No keyword data yet: it arrives with the weekly keyword refresh (Mondays).</p>
      ) : (
        <div className="mt-3 space-y-1">
          <p className="px-5 text-[11px] font-medium text-white/55">Google</p>
          <KeywordTable rows={phrase.google} google />
          <p className="px-5 pt-2 text-[11px] font-medium text-white/55">Amazon</p>
          <KeywordTable rows={phrase.amazon} google={false} />
        </div>
      )}
      <div className="h-4" />
      {copy && <CopyPanel copy={copy} />}
    </GlassCard>
  );
}

export function KeywordsReport({ token }: { token: string }) {
  const [data, setData] = useState<Keywords | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getKeywords(token).then(setData).catch((e) => setError(e instanceof ApiError ? e.message : "Could not load the keywords."));
  }, [token]);

  if (error) return <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>;
  if (!data) return <GlassCard className="h-40 animate-pulse p-6"><span /></GlassCard>;
  if (!data.tracked) return <GlassCard className="p-6 text-sm text-white/55">Add products to your catalog and their keywords appear here after the next weekly refresh.</GlassCard>;

  return (
    <div className="space-y-8">
      <section className="space-y-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-bold text-white"><TrendingUp className="h-4 w-4 text-emerald-300" />Surging keywords</h2>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            Keywords around your products and ideas that are up at least 20% with 100+ searches a month: on Google over the last 3 months, on Amazon since the
            previous weekly read. Use them in titles, bullets and FAQs while they rise. Checked {data.checked} of your {data.tracked} search phrases.
          </p>
        </div>
        {data.surging.length === 0 ? (
          <GlassCard className="p-5 text-sm text-white/55">No keyword is surging right now.</GlassCard>
        ) : (
          <GlassCard className="overflow-x-auto p-0">
            <table className="w-full min-w-[560px]">
              <thead><tr><th className={TH}>Keyword</th><th className={TH}>Around</th><th className={TH}>Source</th><th className={TH}>Searches / month</th><th className={TH}>Change</th><th className={TH}>Clicks (Bing ads)</th></tr></thead>
              <tbody>
                {data.surging.map((row) => (
                  <tr key={`${row.marketplace}-${row.phrase}-${row.keyword}`} className="border-t border-white/[0.04]">
                    <td className={`${TD} text-white/90`}>{row.keyword}</td><td className={TD}>{row.phrase}</td><td className={TD}>{row.marketplace === "google" ? "Google" : "Amazon"}</td>
                    <td className={`${TD} font-mono`}>{count(row.search_volume)}</td><td className={TD}><Change row={row} /> <span className="text-[10px] text-white/35">{row.change_basis}</span></td><td className={`${TD} whitespace-nowrap`}>{clicksLine(row)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </GlassCard>
        )}
      </section>
      <section className="space-y-4">
        <div>
          <h2 className="text-lg font-bold text-white">Keywords for each product</h2>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            The primary keyword and the secondary keywords shoppers type around it, on Google and on Amazon, with monthly searches (DataForSEO). Clicks are
            clicks on Bing search ads last month; no source publishes organic or Amazon product clicks.
          </p>
        </div>
        {data.phrases.map((phrase) => <PhraseCard key={phrase.phrase} phrase={phrase} token={token} />)}
      </section>
    </div>
  );
}
