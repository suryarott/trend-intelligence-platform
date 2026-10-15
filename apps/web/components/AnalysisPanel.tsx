"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowDownRight, ArrowRight, ArrowUpRight, Check, ChevronDown, Circle, Loader2, Minus, Play } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import {
  ApiError,
  PipelineRun,
  PipelineStep,
  ProductInsight,
  getLatestPipelineRun,
  getPipelineInsights,
  getPipelineState,
  startPipelineRun,
} from "@/lib/api";

const EDITOR_ROLES = ["client_admin", "client_manager"];
const POLL_MS = 3000;

const ACTION_LABEL: Record<string, string> = { ACT_NOW: "Act now", TEST: "Test", MARKET: "Market it", MONITOR: "Watch", IGNORE: "Ignore" };

function money(value: number, currency: string): string {
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(value);
  } catch {
    return `${value.toFixed(2)} ${currency}`;
  }
}

function StepIcon({ status }: { status: PipelineStep["status"] }) {
  if (status === "running") return <Loader2 className="h-4 w-4 animate-spin text-teal-300" aria-label="running" />;
  if (status === "done") return <Check className="h-4 w-4 text-emerald-400" aria-label="done" />;
  if (status === "failed") return <AlertCircle className="h-4 w-4 text-rose-400" aria-label="failed" />;
  if (status === "skipped") return <Minus className="h-4 w-4 text-white/30" aria-label="skipped" />;
  return <Circle className="h-3.5 w-3.5 text-white/20" aria-label="waiting" />;
}

function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const points = values.map((v, i) => `${((i / (values.length - 1)) * 60).toFixed(1)},${(18 - ((v - lo) / span) * 16 - 1).toFixed(1)}`).join(" ");
  return (
    <svg viewBox="0 0 60 18" className="h-[18px] w-[60px] text-teal-300" aria-hidden="true">
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function Direction({ value }: { value: "rising" | "steady" | "falling" | null }) {
  if (value === "rising") return <ArrowUpRight className="h-3.5 w-3.5 text-emerald-400" aria-label="rising" />;
  if (value === "falling") return <ArrowDownRight className="h-3.5 w-3.5 text-rose-400" aria-label="falling" />;
  return <ArrowRight className="h-3.5 w-3.5 text-white/40" aria-label="steady" />;
}

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** How big the conversation is, from the newest hashtag counts: "1.8M TikTok views · 30K Instagram posts". */
function totalsText(reach: NonNullable<ProductInsight["social"]>["reach"]): string {
  const parts: string[] = [];
  if (reach.tiktok_views) parts.push(`${compact.format(reach.tiktok_views)} TikTok views`);
  else if (reach.tiktok_posts) parts.push(`${compact.format(reach.tiktok_posts)} TikTok posts`);
  if (reach.instagram_posts) parts.push(`${compact.format(reach.instagram_posts)} Instagram posts`);
  return parts.join(" · ");
}

const PLATFORM_NAME: Record<string, string> = { tiktok: "TikTok", instagram: "Instagram" };

/** The measured weekly change in a hashtag's posts, as a number: "+3.2% posts a week (TikTok)". No verdict is attached to it. */
function momentumText(momentum: { growth_pct: Record<string, number>; primary: string | null }): string {
  if (!momentum.primary) return "";
  const pct = momentum.growth_pct[momentum.primary];
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% posts a week (${PLATFORM_NAME[momentum.primary] ?? momentum.primary})`;
}

/** With one count there is no growth yet: say when the next count makes it measurable. */
function growthNote(nextCountOn: string): string {
  const day = new Date(`${nextCountOn}T00:00:00`);
  if (Number.isNaN(day.getTime())) return "";
  if (day.getTime() <= Date.now()) return "next count due: growth shows after it";
  return `growth shows from ${day.toLocaleDateString("en-US", { month: "short", day: "numeric" })}`;
}

function priceCell(p: ProductInsight["price"]): React.ReactNode {
  if (!p) return <span className="text-white/30">Not followed</span>;
  if (p.state !== "ready" || p.median == null) return <span className="text-white/40">{p.state === "failed" ? "Price check failed" : "Checking…"}</span>;
  const where = p.position === "low" ? "Below market" : p.position === "high" ? "Above market" : p.position === "typical" ? "In line" : null;
  return (
    <div>
      <div className="text-white/80">{where ?? "Market"}</div>
      <div className="text-[11px] text-white/40">median {money(p.median, p.currency)}</div>
      {p.checked_at && <div className="text-[10px] text-white/30">Checked {dateLabel(p.checked_at)}</div>}
    </div>
  );
}

function dateLabel(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

const AD_STYLE = {
  scale_up: { label: "Scale up", tone: "text-emerald-300" },
  hold: { label: "Hold", tone: "text-white/70" },
  pull_back: { label: "Pull back", tone: "text-rose-300" },
} as const;

/** Scale up / hold / pull back ad spend, with its reasons (from demand, stock and price, not ad results). */
export function AdCell({ ads }: { ads: ProductInsight["ads"] }) {
  if (!ads) return <span className="text-white/30">—</span>;
  const style = AD_STYLE[ads.action];
  return (
    <div className="max-w-[14rem]">
      <div className={`font-medium ${style.tone}`}>{style.label}</div>
      <ul className="mt-0.5 space-y-0.5 text-[11px] leading-4 text-white/45">{ads.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
    </div>
  );
}

function CoverageSummary({ rows }: { rows: ProductInsight[] }) {
  if (rows.length === 0) return null;
  const checks = [
    { label: "Search volume", target: 90, ready: (r: ProductInsight) => r.volume?.monthly != null },
    { label: "Social rank", target: 90, ready: (r: ProductInsight) => r.social?.reach.rank != null },
    { label: "Forecast", target: 90, ready: (r: ProductInsight) => r.forecast.weekly != null },
    { label: "Price comparison", target: 70, ready: (r: ProductInsight) => r.price?.state === "ready" && r.price.median != null },
  ];
  return (
    <GlassCard className="p-4">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="text-xs font-semibold text-white">Data coverage</h4>
        <p className="text-[11px] text-white/40">Across {rows.length} catalog {rows.length === 1 ? "product" : "products"} · pilot targets</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {checks.map((check) => {
          const count = rows.filter(check.ready).length;
          const percent = Math.round((count / rows.length) * 100);
          const meetsTarget = percent >= check.target;
          return (
            <div key={check.label}>
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="text-white/65">{check.label}</span>
                <span className={meetsTarget ? "text-emerald-300" : "text-amber-200"}>{count}/{rows.length}</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-white/10" role="progressbar" aria-label={`${check.label} coverage`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
                <div className={`h-full rounded-full ${meetsTarget ? "bg-emerald-400" : "bg-amber-300"}`} style={{ width: `${percent}%` }} />
              </div>
              <div className="mt-1 text-[10px] text-white/35">{percent}% · target {check.target}%</div>
            </div>
          );
        })}
      </div>
    </GlassCard>
  );
}

// What the seasonal line rests on, measured on months it had not seen (docs/SEARCH_DEMAND_MODEL_REPORT.md): about 2,700 phrases chosen
// without looking at growth, July 2025 to May 2026. A pattern in searches, never a forecast of this client's sales.
const SEASONAL_TIP = {
  ramp: "In our tests, when searches for a phrase rose 50% or more over the same three months in each of the last two years, they rose 20% or more again about 4 times in 5.",
  dip: "In our tests, when searches for a phrase fell by a third or more over the same three months in each of the last two years, they fell 20% or more again more than 9 times in 10.",
  none: "Searches did not rise or fall by a clear amount over this stretch in both of the last two years.",
};

function monthYear(isoMonth: string): string {
  return new Date(`${isoMonth}-01T00:00:00`).toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

/** "Seasonal ramp ahead: Sep–Nov vs Jun–Aug, up 54%+ in each of the last two years", or the dip, or "No strong seasonal pattern". */
function seasonalNote(s: NonNullable<ProductInsight["seasonal"]>): React.ReactNode {
  const tip = `${SEASONAL_TIP[s.signal]} A pattern in searches through ${monthYear(s.as_of)}, not a forecast of your sales.`;
  if (s.signal === "none") {
    return (
      <div className="mt-1 font-sans text-[11px] text-white/30" title={tip}>
        No strong seasonal pattern
      </div>
    );
  }
  const ramp = s.signal === "ramp";
  const size = Math.floor(Math.abs(s.both_years_pct ?? 0));
  return (
    <div className="mt-1 font-sans" title={tip}>
      <div className={`flex items-center gap-1 text-[11px] font-semibold ${ramp ? "text-emerald-300" : "text-amber-300"}`}>
        {ramp ? <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" /> : <ArrowDownRight className="h-3.5 w-3.5" aria-hidden="true" />}
        {ramp ? "Seasonal ramp ahead" : "Seasonal dip ahead"}
      </div>
      <div className="text-[11px] text-white/45">
        {s.stretch} vs {s.versus}: {ramp ? "up" : "down"} {size}%+ in each of the last two years
        {s.read_as && <> · for “{s.read_as}”</>}
      </div>
    </div>
  );
}

function forecastCell(f: ProductInsight["forecast"]): React.ReactNode {
  if (f.weekly == null) return <span className="text-white/40">Needs sales history</span>;
  return (
    <div>
      <div className="text-white/80">{f.basis === "early" ? "~" : ""}{Math.round(f.weekly)} units / week</div>
      <div className="text-[11px] text-white/40">{f.basis === "early" ? `early read, ${f.weeks_of_history} weeks of sales` : "from your sales"}</div>
    </div>
  );
}

function InsightsTable({ rows }: { rows: ProductInsight[] }) {
  return (
    <GlassCard className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-left text-[10px] uppercase tracking-wider text-white/40 border-b border-white/[0.06]">
            <th className="px-4 py-3 font-medium">Product</th>
            <th className="px-4 py-3 font-medium">Google demand</th>
            <th className="px-4 py-3 font-medium">Searches / month</th>
            <th
              className="px-4 py-3 font-medium"
              title="Rank by views a day on videos from the last 14 days among the products we track, and the weekly change in the hashtag's posts. A measurement, not a forecast: whether it predicts demand is still being measured."
            >
              Social attention
            </th>
            <th className="px-4 py-3 font-medium">Price vs market</th>
            <th className="px-4 py-3 font-medium">Forecast</th>
            <th className="px-4 py-3 font-medium">Trends</th>
            <th className="px-4 py-3 font-medium" title="From demand, stock and price. We have no ad data, so this is not a return on ad spend.">Ad spend</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.product_id} className="border-b border-white/[0.04] last:border-0 align-top">
              <td className="px-4 py-3">
                <div className="font-semibold text-white">{r.name}</div>
                <div className="text-[11px] text-white/40">{r.keyword ?? "no search phrase"}</div>
              </td>
              <td className="px-4 py-3">
                {r.market ? (
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-white">{Math.round(r.market.score)}</span>
                      <Direction value={r.market.direction} />
                      <Sparkline values={r.market.curve} />
                    </div>
                    {r.market.fetched_at && <div className="mt-1 text-[10px] text-white/30">Updated {dateLabel(r.market.fetched_at)}</div>}
                  </div>
                ) : (
                  <span className="text-white/30">—</span>
                )}
              </td>
              <td className="px-4 py-3 font-mono">
                {r.volume?.monthly != null ? (
                  <>
                    <span className="text-white/80">{r.volume.monthly.toLocaleString("en-US")}</span>
                    {r.volume.growth_pct != null && (
                      <span className={`ml-1.5 text-[11px] ${r.volume.growth_pct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                        {r.volume.growth_pct >= 0 ? "+" : ""}
                        {r.volume.growth_pct.toFixed(0)}%
                      </span>
                    )}
                    {r.volume.read_as && <div className="font-sans text-[11px] text-white/40">for “{r.volume.read_as}”</div>}
                  </>
                ) : (
                  <span className="text-white/30">—</span>
                )}
                {r.seasonal && seasonalNote(r.seasonal)}
              </td>
              <td className="px-4 py-3">
                {r.social ? (
                  <div className="space-y-0.5">
                    {r.social.reach.rank != null ? (
                      <>
                        <div className="text-white/85">
                          <span className="font-semibold">#{r.social.reach.rank}</span> of {r.social.reach.of} tracked
                        </div>
                        <div className="text-[11px] text-white/45">
                          {compact.format(r.social.reach.views_per_day ?? 0)} views a day on recent videos
                          {r.social.reach.measured_on && ` · ${new Date(`${r.social.reach.measured_on}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" })}`}
                        </div>
                      </>
                    ) : (
                      <div className="text-white/40">No recent videos</div>
                    )}
                    {r.social.reach.vs_size && (
                      <div className="text-[11px] text-white/70" title={`Views a day against monthly searches, fitted across ${r.social.reach.vs_size.phrases} tracked phrases. A measurement, not a forecast.`}>
                        {r.social.reach.vs_size.times}× what a topic of its size usually gets
                      </div>
                    )}
                    {totalsText(r.social.reach) && <div className="text-[11px] text-white/45">{totalsText(r.social.reach)}</div>}
                    {momentumText(r.social.momentum) ? (
                      <div className="text-[11px] text-white/70">{momentumText(r.social.momentum)}</div>
                    ) : (
                      r.social.momentum.next_count_on && <div className="text-[11px] text-white/35">{growthNote(r.social.momentum.next_count_on)}</div>
                    )}
                  </div>
                ) : (
                  <span className="text-white/30">—</span>
                )}
              </td>
              <td className="px-4 py-3">{priceCell(r.price)}</td>
              <td className="px-4 py-3">{forecastCell(r.forecast)}</td>
              <td className="px-4 py-3">
                {r.opportunity.matched_trends ? (
                  <div>
                    <div className="text-white/80">
                      {r.opportunity.matched_trends} matched
                      {r.opportunity.best_action && <span className="text-teal-300"> · {ACTION_LABEL[r.opportunity.best_action] ?? r.opportunity.best_action}</span>}
                    </div>
                    {r.opportunity.top_trend && <div className="text-[11px] text-white/40 line-clamp-1 max-w-[12rem]">{r.opportunity.top_trend}</div>}
                  </div>
                ) : (
                  <span className="text-white/30">None yet</span>
                )}
              </td>
              <td className="px-4 py-3"><AdCell ads={r.ads} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </GlassCard>
  );
}

/** Progress of the analysis that runs when products are uploaded, and what it found for each product. */
export function AnalysisPanel({ token, role, productCount }: { token: string; role: string; productCount: number }) {
  const [run, setRun] = useState<PipelineRun | null>(null);
  const [insights, setInsights] = useState<ProductInsight[] | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [paused, setPaused] = useState(false); // an admin has switched the analysis off: products are saved, nothing runs
  const [showSteps, setShowSteps] = useState(false);
  const wasRunning = useRef(false);
  const canEdit = EDITOR_ROLES.includes(role);

  const loadInsights = useCallback(async () => {
    try {
      setInsights((await getPipelineInsights(token)).products);
    } catch {
      /* the table is optional: the catalog still works without it */
    }
  }, [token]);

  const loadState = useCallback(async () => {
    try {
      setPaused((await getPipelineState(token)).paused);
    } catch {
      /* leave the banner as it was */
    }
  }, [token]);

  const loadRun = useCallback(async () => {
    try {
      const latest = await getLatestPipelineRun(token);
      setRun(latest);
      const running = latest?.status === "running";
      if (wasRunning.current && !running) loadInsights();
      wasRunning.current = running;
    } catch {
      /* keep the last known state; the next poll tries again */
    }
  }, [token, loadInsights]);

  // A new upload changes the product count: look for the run it started and refresh the table.
  useEffect(() => {
    loadRun();
    loadInsights();
    loadState();
  }, [loadRun, loadInsights, loadState, productCount]);

  const running = run?.status === "running";
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(loadRun, POLL_MS);
    return () => clearInterval(timer);
  }, [running, loadRun]);

  async function runAgain() {
    setStarting(true);
    setNote(null);
    try {
      const started = await startPipelineRun(token);
      wasRunning.current = true;
      setRun(started);
    } catch (err) {
      setNote(err instanceof ApiError ? err.message : "Couldn't start the analysis.");
    } finally {
      setStarting(false);
    }
  }

  if (productCount === 0 && !run) return null;

  const finishedAt = run?.finished_at ? new Date(run.finished_at).toLocaleString() : null;
  const problems = run?.steps.filter((s) => s.status === "failed").length ?? 0;
  const failedSteps = run?.steps.filter((s) => s.status === "failed") ?? [];
  const stepsOpen = running || showSteps;

  return (
    <div className="space-y-4">
      {paused && productCount > 0 && (
        <div role="status" className="rounded-xl border border-amber-500/25 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
          The market analysis is paused by the platform for now. Your products are saved, and the analysis will run when it is switched back on.
        </div>
      )}
      {run && (
        <GlassCard className="p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-white">
                {running ? "Analysing your products…" : run.status === "failed" ? "The last analysis didn't finish" : "Analysis complete"}
              </h3>
              <p className="text-[11px] text-white/50">
                {running
                  ? "Collecting Google history, search volume, social buzz and prices. This takes a few minutes."
                  : `${finishedAt ? `Finished ${finishedAt} · ` : ""}used $${run.spent_usd.toFixed(2)} of the $${run.budget_usd.toFixed(2)} budget${problems ? ` · ${problems} step${problems === 1 ? "" : "s"} had problems` : ""}`}
              </p>
            </div>
            <div className="flex items-center gap-2">
              {!running && (
                <button
                  onClick={() => setShowSteps((v) => !v)}
                  aria-expanded={showSteps}
                  className="flex items-center gap-1 rounded-lg border border-white/[0.1] px-3 py-1.5 text-xs text-white/70 hover:text-white"
                >
                  <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showSteps ? "rotate-180" : ""}`} />
                  Details
                </button>
              )}
              {canEdit && !running && (
                <button
                  onClick={runAgain}
                  disabled={starting || paused}
                  title={paused ? "The analysis is paused by the platform" : undefined}
                  className="flex items-center gap-1.5 rounded-lg bg-teal-400 px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50"
                >
                  {starting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  Analyse again
                </button>
              )}
            </div>
          </div>
          {note && <div className="rounded-lg border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">{note}</div>}
          {run.status === "failed" && run.error && <div role="alert" className="rounded-lg border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">{run.error}</div>}
          {failedSteps.length > 0 && (
            <div role="alert" className="space-y-1 rounded-lg border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-xs text-amber-100">
              {failedSteps.map((step) => <p key={step.key}><span className="font-semibold">{step.label}:</span> {step.detail || "This step did not return data."}</p>)}
            </div>
          )}
          {stepsOpen && (
            <ol className="space-y-2 pt-1">
              {run.steps.map((s) => (
                <li key={s.key} className="flex items-start gap-3 text-xs">
                  <span className="mt-0.5 shrink-0">
                    <StepIcon status={s.status} />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className={s.status === "pending" ? "text-white/40" : "text-white/90"}>{s.label}</div>
                    {s.detail && <div className={`text-[11px] ${s.status === "failed" ? "text-rose-300/80" : "text-white/45"}`}>{s.detail}</div>}
                  </div>
                  {s.cost_usd > 0 && <span className="shrink-0 font-mono text-[11px] text-white/40">${s.cost_usd.toFixed(3)}</span>}
                </li>
              ))}
            </ol>
          )}
        </GlassCard>
      )}
      {insights && insights.length > 0 && <CoverageSummary rows={insights} />}
      {insights && insights.length > 0 && <InsightsTable rows={insights} />}
    </div>
  );
}
