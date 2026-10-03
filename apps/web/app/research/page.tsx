"use client";

import React, { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertCircle, ExternalLink, Loader2, Search, TrendingUp, X } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { ChartCard } from "@/components/ChartCard";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ApiError,
  ResearchRange,
  ResearchRelated,
  ResearchReport,
  ResearchReportSummary,
  ResearchLocation,
  createResearchReport,
  getResearchReport,
  listResearchReports,
} from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { formatRelativeTime } from "@/lib/utils";

const MAX_KEYWORDS = 5;
const COLORS = ["#2dd4bf", "#818cf8", "#fbbf24", "#fb7185", "#38bdf8"];
const LOCATIONS: [ResearchLocation, string][] = [
  ["US", "United States"], ["GB", "United Kingdom"], ["CA", "Canada"], ["AU", "Australia"],
  ["IN", "India"], ["DE", "Germany"], ["worldwide", "Worldwide"],
];
const RANGES: [ResearchRange, string][] = [
  ["past_90_days", "Past 90 days"], ["past_12_months", "Past 12 months"], ["past_5_years", "Past 5 years"],
];
const DIRECTION_VARIANT = { rising: "emerald", falling: "rose", steady: "neutral" } as const;

const inputClass =
  "rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50";

// Google reports rising searches as percent growth; huge values are its "Breakout".
const risingLabel = (value: number) => (value >= 5000 ? "Breakout" : `+${value.toLocaleString("en-US")}%`);

function RelatedList({ title, data }: { title: string; data: ResearchRelated | null }) {
  if (!data) return null;
  const column = (label: string, items: ResearchRelated["top"], rising: boolean) => (
    <div className="space-y-2">
      <div className="text-[11px] font-mono uppercase tracking-wider text-white/40">{label}</div>
      {items.length === 0 && <div className="text-xs text-white/30">Nothing reported.</div>}
      {rising && items.some((i) => i.value >= 5000) && (
        <div className="text-[11px] text-amber-300/80">
          “Breakout” means growth above 5,000%. For niche searches Google sometimes surfaces unrelated breakout terms,
          so check them before acting.
        </div>
      )}
      {items.map((item) => (
        <div key={item.name} className="flex items-center justify-between gap-3 text-sm">
          <span className="text-white/80 truncate">
            {item.name}
            {item.kind && <span className="ml-2 text-[10px] text-white/30">{item.kind}</span>}
          </span>
          <span className={rising ? "font-mono text-xs text-emerald-400" : "font-mono text-xs text-white/40"}>
            {rising ? risingLabel(item.value) : item.value}
          </span>
        </div>
      ))}
    </div>
  );
  return (
    <GlassCard className="p-6">
      <h3 className="text-base font-semibold text-white mb-4">{title}</h3>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
        {column("Top (index 0–100)", data.top, false)}
        {column("Rising (growth)", data.rising, true)}
      </div>
    </GlassCard>
  );
}

function ReportView({ result }: { result: ResearchReport }) {
  const { report } = result;
  const colorOf = (kw: string) => COLORS[report.keywords.indexOf(kw) % COLORS.length];
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {report.summary.map((s) => (
          <GlassCard key={s.keyword} className="p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2 text-sm font-semibold text-white">
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: colorOf(s.keyword) }} />
                {s.keyword}
              </span>
              <StatusBadge label={s.direction} variant={DIRECTION_VARIANT[s.direction]} size="sm" />
            </div>
            <p className="text-xs text-white/60">{s.headline}</p>
            <div className="grid grid-cols-3 gap-2 text-xs font-mono">
              <div><span className="text-white/30 block">Now</span><span className="text-white">{s.latest}</span></div>
              <div><span className="text-white/30 block">Average</span><span className="text-white/70">{s.average}</span></div>
              <div><span className="text-white/30 block">Peak</span><span className="text-white/70">{s.peak_value}</span></div>
            </div>
          </GlassCard>
        ))}
      </div>

      <ChartCard
        title="Interest over time"
        subtitle="Google Trends index: 100 is the most popular point across everything you searched"
        height={320}
      >
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={report.series}>
            <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
            <XAxis dataKey="date" tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 11 }} minTickGap={48} />
            <YAxis domain={[0, 100]} tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 11 }} width={32} />
            <Tooltip contentStyle={{ background: "#0d1117", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 12 }} />
            {report.keywords.length > 1 && <Legend />}
            {report.keywords.map((kw) => (
              <Line
                key={kw}
                name={kw}
                dataKey={(row: ResearchReport["report"]["series"][number]) => row.values[kw]}
                stroke={colorOf(kw)}
                strokeWidth={2}
                dot={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </ChartCard>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <GlassCard className="p-6">
          <h3 className="text-base font-semibold text-white mb-1">Where interest is strongest</h3>
          <p className="text-xs text-white/40 mb-4">Top regions, index 0–100 relative to the strongest region</p>
          <div className="space-y-3">
            {report.regions.length === 0 && <div className="text-xs text-white/30">No regional data.</div>}
            {report.regions.map((r) => (
              <div key={r.region} className="space-y-1">
                <div className="text-sm text-white/80">{r.region}</div>
                {report.keywords.map((kw) => (
                  <div key={kw} className="flex items-center gap-2">
                    <div className="h-2 rounded-full" style={{ width: `${r.values[kw] ?? 0}%`, background: colorOf(kw), minWidth: 2 }} />
                    <span className="font-mono text-[11px] text-white/40">{r.values[kw] ?? 0}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </GlassCard>

        <div className="space-y-6">
          <RelatedList title="Related searches" data={report.related_queries} />
          <RelatedList title="Related topics" data={report.related_topics} />
          {report.keywords.length > 1 && (
            <GlassCard variant="subtle" className="p-5 text-xs text-white/50">
              Related searches and topics are shown when you research one keyword at a time.
            </GlassCard>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-white/40">
        <span>
          {result.cached ? "Saved report" : "Fresh report"} from {formatRelativeTime(result.created_at)}. Repeating the
          same search within a day re-opens it instead of fetching again.
        </span>
        {report.check_url && (
          <a href={report.check_url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1.5 text-teal-400 hover:text-teal-300">
            <ExternalLink className="h-3.5 w-3.5" /> Open in Google Trends
          </a>
        )}
      </div>
    </div>
  );
}

function ResearchScreen() {
  const { session, ready } = useRequireSession();
  const prefill = useSearchParams().get("q");

  const [keywords, setKeywords] = useState<string[]>(() => (prefill ? [prefill.slice(0, 100)] : []));
  const [draft, setDraft] = useState("");
  const [location, setLocation] = useState<ResearchLocation>("US");
  const [range, setRange] = useState<ResearchRange>("past_12_months");
  const [result, setResult] = useState<ResearchReport | null>(null);
  const [recent, setRecent] = useState<ResearchReportSummary[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const token = session?.accessToken;
  const refreshRecent = useCallback(async () => {
    if (token) setRecent(await listResearchReports(token).catch(() => []));
  }, [token]);

  useEffect(() => {
    if (ready) void refreshRecent();
  }, [ready, refreshRecent]);

  if (!ready) return null;

  // Comma or Enter adds a keyword; the API trims, de-duplicates and caps them too.
  const add = (text: string) => {
    const words = text.split(",").map((w) => w.trim()).filter(Boolean);
    setKeywords((prev) => [...new Set([...prev, ...words])].slice(0, MAX_KEYWORDS));
    setDraft("");
  };

  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    const all = [...new Set([...keywords, ...draft.split(",").map((w) => w.trim()).filter(Boolean)])].slice(0, MAX_KEYWORDS);
    if (all.length === 0) return;
    setKeywords(all);
    setDraft("");
    setRunning(true);
    setError(null);
    try {
      setResult(await createResearchReport(token, { keywords: all, location, time_range: range }));
      void refreshRecent();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not run the research. Try again.");
    } finally {
      setRunning(false);
    }
  };

  const open = async (item: ResearchReportSummary) => {
    if (!token) return;
    setError(null);
    try {
      const saved = await getResearchReport(token, item.id);
      setKeywords(saved.keywords);
      setLocation(saved.location);
      setRange(saved.time_range);
      setResult(saved);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not open that report.");
    }
  };

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <TrendingUp className="h-3.5 w-3.5" />
            <span>MARKET RESEARCH</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Research a product or market</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            See how search interest in a product has moved, whether it is seasonal, where it is strongest and what
            people search alongside it. Use it on something you sell or something you are thinking of investing in.
            Add up to {MAX_KEYWORDS} keywords to compare them.
          </p>
        </div>

        <GlassCard className="p-5">
          <form onSubmit={run} className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2">
              {keywords.map((kw) => (
                <span key={kw} className="flex items-center gap-1.5 rounded-lg bg-teal-500/15 px-2 py-1 text-xs text-teal-200">
                  {kw}
                  <button type="button" aria-label={`Remove ${kw}`} onClick={() => setKeywords(keywords.filter((k) => k !== kw))}>
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
              {keywords.length < MAX_KEYWORDS && (
                <input
                  className="min-w-[14rem] flex-1 bg-transparent text-sm text-white placeholder:text-white/30 focus:outline-none"
                  placeholder={keywords.length ? "Add another keyword…" : "e.g. orthopedic dog bed"}
                  value={draft}
                  maxLength={100}
                  onChange={(e) => (e.target.value.includes(",") ? add(e.target.value) : setDraft(e.target.value))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && draft.trim()) {
                      e.preventDefault();
                      add(draft);
                    }
                  }}
                />
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <select className={inputClass} value={location} onChange={(e) => setLocation(e.target.value as ResearchLocation)} aria-label="Country">
                {LOCATIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <select className={inputClass} value={range} onChange={(e) => setRange(e.target.value as ResearchRange)} aria-label="Time range">
                {RANGES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <button
                type="submit"
                disabled={running || (keywords.length === 0 && !draft.trim())}
                className="flex items-center gap-2 rounded-xl bg-teal-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50"
              >
                {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
                <span>Run research</span>
              </button>
              {running && <span className="text-xs text-white/40">Fetching from Google Trends, this can take up to a minute…</span>}
            </div>
          </form>
        </GlassCard>

        {error && (
          <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {result && <ReportView result={result} />}

        {recent.length > 0 && (
          <GlassCard className="p-5">
            <h3 className="text-sm font-semibold text-white mb-3">Recent research</h3>
            <div className="flex flex-wrap gap-2">
              {recent.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => void open(item)}
                  className="rounded-xl border border-white/[0.1] px-3 py-1.5 text-xs text-white/70 hover:text-white"
                >
                  {item.keywords.join(" vs ")}
                  <span className="ml-2 text-white/30">{formatRelativeTime(item.created_at)}</span>
                </button>
              ))}
            </div>
          </GlassCard>
        )}
      </div>
    </AppShell>
  );
}

export default function ResearchPage() {
  return (
    <Suspense fallback={null}>
      <ResearchScreen />
    </Suspense>
  );
}
