/** The pictures on the Trends page: a product's search curve, ranked growth bars, Amazon listings selling faster, and the summary
 *  tiles. Plain SVG and CSS, no chart library: each is small, and a test can read it. */

import React from "react";
import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { ProductImage } from "./ProductImage";
import { BREAKOUT_PCT, EmergingItem } from "@/lib/emerging";
import { count } from "@/lib/utils";

export type Mood = "rising" | "falling" | "steady" | "low" | "none";

/** A 4-week change in words: up or down 5% or more moves; less is steady; too few searches is no trend at all. */
export function moodOf(change: number | null, low: boolean): Mood {
  if (low) return "low";
  if (change === null) return "none";
  return change >= 5 ? "rising" : change <= -5 ? "falling" : "steady";
}

const MOOD = {
  rising: { stroke: "#34d399", fill: "rgba(52,211,153,0.14)", text: "text-emerald-300", chip: "bg-emerald-400/10 text-emerald-300" },
  falling: { stroke: "#fb7185", fill: "rgba(251,113,133,0.12)", text: "text-rose-300", chip: "bg-rose-400/10 text-rose-300" },
  steady: { stroke: "#94a3b8", fill: "rgba(148,163,184,0.10)", text: "text-white/60", chip: "bg-white/[0.06] text-white/60" },
  low: { stroke: "#64748b", fill: "rgba(100,116,139,0.08)", text: "text-white/45", chip: "bg-white/[0.06] text-white/45" },
  none: { stroke: "#64748b", fill: "rgba(100,116,139,0.08)", text: "text-white/45", chip: "bg-white/[0.06] text-white/45" },
} as const;

/** "Searches up 12%", "Searches down 6%", "Searches holding steady", "Too few searches to call a trend". */
export function moodLine(mood: Mood, change: number | null): string {
  if (mood === "low") return "Too few searches to call a trend";
  if (mood === "none" || change === null) return "No search reading yet";
  if (mood === "steady") return "Searches holding steady";
  return `Searches ${mood === "rising" ? "up" : "down"} ${Math.abs(Math.round(change))}%`;
}

export function MoodChip({ mood, change }: { mood: Mood; change: number | null }) {
  const Icon = mood === "rising" ? ArrowUpRight : mood === "falling" ? ArrowDownRight : Minus;
  const label = mood === "low" ? "Low volume" : change === null ? "—" : `${change > 0 ? "+" : ""}${Math.round(change)}%`;
  return <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-xs font-semibold tabular-nums ${MOOD[mood].chip}`}><Icon className="h-3.5 w-3.5" />{label}</span>;
}

/** Google Trends interest over the last weeks as a small area chart; the last four weeks (what the change is measured on) drawn bolder. */
export function SearchCurve({ curve, mood, title }: { curve: number[]; mood: Mood; title?: string }) {
  if (curve.length < 2) return <div className="flex h-14 items-center text-[11px] text-white/35">No search curve yet</div>;
  const w = 240, h = 56, pad = 3;
  const max = Math.max(...curve, 1);
  const x = (i: number) => (i / (curve.length - 1)) * w;
  const y = (v: number) => h - pad - (v / max) * (h - 2 * pad);
  const points = curve.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`);
  const tail = Math.max(0, curve.length - 5); // the last 4 weeks are the 5 newest points (4 steps)
  const { stroke, fill } = MOOD[mood];
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-14 w-full" role="img" aria-label={title ?? `Search interest over the last ${curve.length} weeks`}>
      {title && <title>{title}</title>}
      <path d={`M0,${h} L${points.join(" L")} L${w},${h} Z`} fill={fill} />
      <polyline points={points.slice(0, tail + 1).join(" ")} fill="none" stroke={stroke} strokeOpacity={0.45} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      <polyline points={points.slice(tail).join(" ")} fill="none" stroke={stroke} strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
      <circle cx={x(curve.length - 1)} cy={y(curve[curve.length - 1])} r={3} fill={stroke} />
    </svg>
  );
}

/** How many products are rising, steady and falling, as three tiles. */
export function SummaryTiles({ rising, steady, falling }: { rising: number; steady: number; falling: number }) {
  const tiles = [
    { label: "Rising", value: rising, mood: "rising" as const, note: "searches up 5%+" },
    { label: "Steady", value: steady, mood: "steady" as const, note: "within ±5%" },
    { label: "Falling", value: falling, mood: "falling" as const, note: "searches down 5%+" },
  ];
  return (
    <div className="grid grid-cols-3 gap-2 sm:gap-3">
      {tiles.map((t) => (
        <div key={t.label} className="rounded-2xl border border-white/[0.07] bg-black/20 px-3 py-3 sm:px-4">
          <div className={`text-2xl font-bold tabular-nums sm:text-3xl ${MOOD[t.mood].text}`}>{t.value}</div>
          <div className="text-xs font-medium text-white/75">{t.label}</div>
          <div className="text-[10px] text-white/35">{t.note}</div>
        </div>
      ))}
    </div>
  );
}

/** The width of a growth bar, in proportion to the biggest in the list; a small riser keeps a sliver so it still shows. */
export function barWidth(growth: number, max: number): number {
  if (growth <= 0 || max <= 0) return 0;
  return Math.max(4, Math.round((growth / max) * 100));
}

/** The exact rise when Google gives one; "Breakout" only where it gives none (it says "over 5,000%"). */
export const growthLabel = (growth: number): string => (growth === BREAKOUT_PCT ? "Breakout" : `+${count(Math.round(growth))}%`);

/** Rising searches (or hashtags) as ranked horizontal bars, each with what it sits next to. */
export function GrowthBars({ items, color }: { items: EmergingItem[]; color: string }) {
  const max = Math.max(...items.map((i) => i.growth ?? 0), 1);
  return (
    <ol className="space-y-2.5">
      {items.map((item) => (
        <li key={item.key} title={item.evidence}>
          <div className="flex items-baseline justify-between gap-3 text-xs">
            <span className="min-w-0 truncate font-medium text-white/90">{item.title}</span>
            <span className="shrink-0 font-mono tabular-nums text-white/70">{growthLabel(item.growth ?? 0)}</span>
          </div>
          <div className="mt-1 h-2 rounded-full bg-white/[0.05]">
            <div className="h-2 rounded-full" style={{ width: `${barWidth(item.growth ?? 0, max)}%`, background: color }} />
          </div>
          <div className="mt-0.5 truncate text-[10px] text-white/35">next to {item.related}</div>
        </li>
      ))}
    </ol>
  );
}

/** An Amazon listing selling faster: its picture and units bought a month, earlier against now. */
export function SellerCard({ item }: { item: EmergingItem }) {
  const before = item.before ?? 0, after = item.after ?? 0;
  const top = Math.max(before, after, 1);
  const up = before > 0 ? Math.round((after / before - 1) * 100) : null;
  return (
    <a href={item.url} target="_blank" rel="noopener noreferrer" className="flex gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3 transition hover:border-amber-300/25">
      <ProductImage src={item.image} category={null} alt="" contain className="h-16 w-16 shrink-0 rounded-lg" iconClassName="h-6 w-6" />
      <div className="min-w-0 flex-1">
        <div className="line-clamp-2 text-xs font-medium leading-4 text-white/90" title={item.title}>{item.title}</div>
        <div className="mt-2 space-y-1 text-[10px] text-white/45">
          {[["Earlier", before, "bg-white/20"], ["Now", after, "bg-amber-300/80"]].map(([label, value, bar]) => (
            <div key={label as string} className="flex items-center gap-2">
              <span className="w-9 shrink-0">{label}</span>
              <div className="h-1.5 flex-1 rounded-full bg-white/[0.05]"><div className={`h-1.5 rounded-full ${bar}`} style={{ width: `${Math.round(((value as number) / top) * 100)}%` }} /></div>
              <span className="w-12 shrink-0 text-right tabular-nums text-white/65">{count(value as number)}</span>
            </div>
          ))}
        </div>
        <div className="mt-1 text-[10px] text-amber-200/90">{up !== null ? `+${up}% bought a month` : "bought a month"} · next to {item.related}</div>
      </div>
    </a>
  );
}
