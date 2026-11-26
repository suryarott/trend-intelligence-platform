"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Area, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Activity, Trash2 } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { StatusBadge } from "./StatusBadge";
import {
  addStockout,
  ApiError,
  deleteStockout,
  dismissStockoutSuggestion,
  EarlyRead,
  getProductForecast,
  LaunchForecast,
  Lookalike,
  ProductForecast,
  StockoutSuggestion,
} from "@/lib/api";
import { plural, share } from "@/lib/utils";

const EDITOR_ROLES = ["client_admin", "client_manager"];

export const shortDate = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
const units = (value: number | null | undefined) => (value === null || value === undefined ? "n/a" : Math.round(value).toLocaleString("en-US"));

const naShare = (value: number | null | undefined) => share(value, { empty: "n/a" });

/** What the accuracy figures mean, in a sentence a buyer can use. */
export function accuracySentence(a: NonNullable<ProductForecast["accuracy"]>): string {
  if (a.wmape === null) return "Too little has sold to measure how close the forecast is.";
  const parts = [`On the last ${a.test_weeks} weeks, which it had not seen, it was typically off by ${naShare(a.wmape)}.`];
  if (a.bias_pct !== null && Math.abs(a.bias_pct) >= 3) parts.push(`It tends to forecast too ${a.bias_pct > 0 ? "high" : "low"} by about ${Math.abs(Math.round(a.bias_pct))}%.`);
  return parts.join(" ");
}

function Tile({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <div>
      <span className="text-white/30 block">{label}</span>
      <span className="text-white font-bold text-lg">{value}</span>
      {sub && <span className="block text-white/40">{sub}</span>}
    </div>
  );
}

/** What sold each week (white), the look ahead (dashed) and its likely range (shaded). */
function ForecastChart({
  history,
  forecast,
}: {
  history: { week_start: string; clean: number }[];
  forecast: { week_start: string; units: number; low: number; high: number }[];
}) {
  const chart = useMemo(() => {
    const past = history.slice(-52).map((h) => ({ date: h.week_start, history: h.clean, forecast: null as number | null, range: null as [number, number] | null }));
    const last = past[past.length - 1];
    if (last) last.forecast = last.history; // join the two lines
    const ahead = forecast.map((f) => ({ date: f.week_start, history: null as number | null, forecast: f.units, range: [f.low, f.high] as [number, number] }));
    return [...past, ...ahead];
  }, [history, forecast]);
  return (
    <div className="h-52 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={chart}>
          <XAxis dataKey="date" tickFormatter={shortDate} tick={{ fontSize: 10, fill: "rgba(255,255,255,0.4)" }} minTickGap={32} />
          <YAxis tick={{ fontSize: 10, fill: "rgba(255,255,255,0.4)" }} width={36} />
          <Tooltip contentStyle={{ background: "#0d1117", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 12 }} labelFormatter={(label) => `Week of ${shortDate(String(label))}`} />
          <Area type="monotone" dataKey="range" name="Range" stroke="none" fill="#2dd4bf" fillOpacity={0.15} connectNulls={false} />
          <Line type="monotone" dataKey="history" name="Sold" stroke="#e2e8f0" strokeWidth={1.75} dot={false} connectNulls={false} />
          <Line type="monotone" dataKey="forecast" name="Forecast" stroke="#2dd4bf" strokeWidth={2} strokeDasharray="5 4" dot={false} connectNulls={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

/** For a product with a few weeks of sales but too few to forecast properly: a rough look ahead from its own recent weeks,
 *  and how the client's similar products are selling. Labelled rough; it never feeds a restock quantity. */
function EarlyReadPanel({ early, lookalikes }: { early: EarlyRead; lookalikes: Lookalike[] }) {
  const first = early.forecast[0];
  return (
    <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-white">Early read</span>
        <StatusBadge label="Rough: too few weeks to check" variant="amber" />
      </div>
      <p className="text-sm text-white/80">
        Going on its last {plural(early.weeks_used, "week")}, we would guess about <span className="font-semibold text-white">{units(first?.units)}</span> a week, most
        likely between {units(first?.low)} and {units(first?.high)}.
      </p>
      <ForecastChart history={early.history} forecast={early.forecast} />
      <p className="text-[11px] text-white/40">
        With this little to go on it cannot be checked against past weeks, so treat it as a rough guide. It does not change your restock quantity. We keep it and
        score it as the weeks pass.
      </p>
      {lookalikes.length > 0 && (
        <div className="space-y-1 border-t border-white/[0.06] pt-3">
          <p className="text-xs font-semibold text-white/70">Products like it in your catalog</p>
          <ul className="space-y-0.5 text-xs text-white/60">
            {lookalikes.map((l) => (
              <li key={l.product_id}>
                <Link href={`/products/${l.product_id}`} className="text-teal-300 hover:text-teal-200">
                  {l.name}
                </Link>{" "}
                sells about {units(l.weekly)} a week
              </li>
            ))}
          </ul>
          <p className="text-[11px] text-white/30">A sense check only: they are older products, so they may sell differently from a new one.</p>
        </div>
      )}
    </div>
  );
}

/** For a product with a launch date and too few weeks of its own: how the client's similar products sold in the same weeks
 *  after their own launch. Labelled rough; it never feeds a restock quantity. */
function LaunchPanel({ launch }: { launch: LaunchForecast }) {
  const first = launch.forecast[0];
  const last = launch.forecast[launch.forecast.length - 1];
  const launched = new Date(`${launch.launch_date}T00:00:00`) <= new Date();
  return (
    <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-white">Launch forecast</span>
        <StatusBadge label="Rough: from similar launches" variant="amber" />
      </div>
      <p className="text-sm text-white/80">
        {launched ? "Launched" : "Launches"} {shortDate(launch.launch_date)}. In weeks {first.week_of_launch} to {last.week_of_launch} after their own launch, products
        like it sold about <span className="font-semibold text-white">{units(launch.total.units)}</span> in all, between {units(launch.total.low)} and{" "}
        {units(launch.total.high)}.
      </p>
      <ForecastChart history={[]} forecast={launch.forecast} />
      <div className="space-y-1 border-t border-white/[0.06] pt-3">
        <p className="text-xs font-semibold text-white/70">Based on these launches in your catalog</p>
        <ul className="space-y-0.5 text-xs text-white/60">
          {launch.analogs.map((a) => (
            <li key={a.product_id}>
              <Link href={`/products/${a.product_id}`} className="text-teal-300 hover:text-teal-200">
                {a.name}
              </Link>{" "}
              {a.launch_source === "given" ? "launched" : "first sold"} {shortDate(a.launch_date)}
            </li>
          ))}
        </ul>
      </div>
      <p className="text-[11px] text-white/40">
        New products often sell very differently from their look-alikes, so treat this as a rough guide. It does not change your restock quantity. We keep it
        and score it as the weeks pass.
      </p>
    </div>
  );
}

function StockoutManager({ token, data, canEdit, onChange }: { token: string; data: ProductForecast; canEdit: boolean; onChange: () => void }) {
  const suggestions: StockoutSuggestion[] = data.stockout_suggestions ?? [];
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!start) return;
    setBusy(true);
    setError(null);
    try {
      await addStockout(token, data.product_id, { start_date: start, end_date: end || null, note: note || null });
      setStart("");
      setEnd("");
      setNote("");
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save that period.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    try {
      await deleteStockout(token, data.product_id, id);
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not remove that period.");
    } finally {
      setBusy(false);
    }
  }

  async function answer(s: StockoutSuggestion, wasOutOfStock: boolean) {
    setBusy(true);
    setError(null);
    try {
      if (wasOutOfStock) await addStockout(token, data.product_id, { start_date: s.start_date, end_date: s.end_date, note: "Confirmed from a suggestion" });
      else await dismissStockoutSuggestion(token, data.product_id, { start_date: s.start_date, end_date: s.end_date });
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save your answer.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2 border-t border-white/[0.06] pt-4">
      <h4 className="text-xs font-semibold uppercase tracking-wider text-white/50">Out-of-stock periods</h4>
      <p className="text-[11px] text-white/40">
        Days the product was out of stock sold little because there was nothing to sell, not because nobody wanted it. Tell us when, and the
        forecast will not read those weeks as low demand.
      </p>
      {suggestions.length > 0 && (
        <div className="space-y-2 rounded-xl border border-amber-500/20 bg-amber-500/[0.05] p-3">
          <p className="text-xs font-medium text-amber-200">Looks like it was out of stock</p>
          {suggestions.map((s) => (
            <div key={s.start_date} className="flex flex-wrap items-center justify-between gap-2 text-xs text-white/70">
              <span>
                {shortDate(s.start_date)} to {shortDate(s.end_date)}: {s.reason}
              </span>
              {canEdit && (
                <span className="flex gap-2">
                  <button type="button" disabled={busy} onClick={() => answer(s, true)} className="rounded-lg bg-teal-500/15 px-2.5 py-1 text-[11px] font-medium text-teal-300 hover:bg-teal-500/25 disabled:opacity-50">
                    Yes, it was out of stock
                  </button>
                  <button type="button" disabled={busy} onClick={() => answer(s, false)} className="rounded-lg border border-white/[0.1] px-2.5 py-1 text-[11px] text-white/60 hover:text-white disabled:opacity-50">
                    No
                  </button>
                </span>
              )}
            </div>
          ))}
        </div>
      )}
      {data.stockouts.length === 0 && <p className="text-xs text-white/30">None recorded.</p>}
      <ul className="space-y-1">
        {data.stockouts.map((s) => (
          <li key={s.id} className="flex items-center justify-between gap-2 text-xs text-white/70">
            <span>
              {shortDate(s.start_date)} to {s.end_date ? shortDate(s.end_date) : "now (still out of stock)"}
              {s.note ? <span className="text-white/40"> · {s.note}</span> : null}
            </span>
            {canEdit && (
              <button type="button" disabled={busy} onClick={() => remove(s.id)} aria-label="Remove this period" className="text-white/30 hover:text-rose-300 disabled:opacity-50">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
          </li>
        ))}
      </ul>
      {canEdit && (
        <form onSubmit={add} className="flex flex-wrap items-end gap-2">
          <label className="text-[11px] text-white/40">
            From
            <input type="date" required value={start} onChange={(e) => setStart(e.target.value)} className="mt-0.5 block rounded-lg bg-white/[0.04] border border-white/[0.1] px-2 py-1 text-xs text-white" />
          </label>
          <label className="text-[11px] text-white/40">
            To (blank = still out)
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} className="mt-0.5 block rounded-lg bg-white/[0.04] border border-white/[0.1] px-2 py-1 text-xs text-white" />
          </label>
          <input
            placeholder="Note (optional)"
            value={note}
            maxLength={200}
            onChange={(e) => setNote(e.target.value)}
            className="rounded-lg bg-white/[0.04] border border-white/[0.1] px-2 py-1 text-xs text-white placeholder:text-white/30"
          />
          <button type="submit" disabled={busy || !start} className="rounded-lg bg-teal-500/15 px-3 py-1.5 text-xs font-medium text-teal-300 hover:bg-teal-500/25 disabled:opacity-50">
            Add period
          </button>
        </form>
      )}
      {error && <p className="text-xs text-rose-400">{error}</p>}
    </div>
  );
}

/** A product's demand forecast from the client's own sales: what we expect each week with a range, how well the method
 *  has done on weeks it was not shown, how much of the restock rate comes from a trend, and what was cleaned out of the
 *  history (stockouts, promotions, returns). Advisory: nothing here places an order. */
export function ForecastCard({ token, productId, role }: { token: string; productId: string; role: string }) {
  const [data, setData] = useState<ProductForecast | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canEdit = EDITOR_ROLES.includes(role);

  const load = useCallback(async () => {
    try {
      setData(await getProductForecast(token, productId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load the forecast.");
    }
  }, [token, productId]);

  useEffect(() => {
    load();
  }, [load]);

  if (!data && !error) return null;

  const trend = data?.trend_adjustment;
  const pushed = trend && trend.multiplier > 1.005;
  const adjusted = data?.baseline_weekly !== null && data?.baseline_weekly !== undefined && trend ? data.baseline_weekly * trend.multiplier : null;
  const a = data?.accuracy;

  return (
    <GlassCard className="p-6 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <Activity className="h-4 w-4 text-teal-400" />
          <h3 className="text-base font-semibold text-white">Demand forecast from your sales</h3>
        </div>
        {data?.state === "ready" && data.method && <StatusBadge label={`Method: ${data.method}`} variant="neutral" />}
      </div>

      {error && <p className="text-sm text-rose-400">{error}</p>}

      {data?.state === "insufficient" && (
        <div className="space-y-2">
          <p className="text-sm text-white/60">
            Not enough sales yet to forecast this product: {data.weeks_of_history} of {data.min_weeks} weeks. {data.weeks_needed} more weeks of
            sales are needed so we can both forecast and check ourselves.
          </p>
          <div className="h-1.5 w-full rounded-full bg-white/[0.06]" role="progressbar" aria-valuenow={data.weeks_of_history} aria-valuemax={data.min_weeks}>
            <div className="h-1.5 rounded-full bg-teal-400/70" style={{ width: `${Math.min(100, (data.weeks_of_history / data.min_weeks) * 100)}%` }} />
          </div>
          <Link href="/sales" className="text-xs text-teal-400 hover:text-teal-300">
            Upload your sales history
          </Link>
          {data.early && <EarlyReadPanel early={data.early} lookalikes={data.lookalikes ?? []} />}
          {data.launch && <LaunchPanel launch={data.launch} />}
          {!data.early && !data.launch && (
            <p className="text-[11px] text-white/40">
              A new product? Give it a launch date, and your past products theirs, and we forecast it from how similar products sold after their launch.
            </p>
          )}
        </div>
      )}

      {data?.state === "stale" && (
        <p className="text-sm text-white/60">
          Your sales for this product end on {data.data_through ? shortDate(data.data_through) : "an earlier date"}, {data.age_days} days ago, so a
          forecast from them would not describe the coming weeks.{" "}
          <Link href="/sales" className="text-teal-400 hover:text-teal-300">
            Upload newer sales
          </Link>
          .
        </p>
      )}

      {data?.state === "ready" && data.baseline_weekly !== null && (
        <>
          <p className="text-sm text-white/80">
            We expect about <span className="font-semibold text-white">{units(data.forecast[0]?.units)}</span> a week for the next few weeks (range{" "}
            {units(data.forecast[0]?.low)} to {units(data.forecast[0]?.high)}), based on {data.weeks_of_history} weeks of your sales.
          </p>

          <ForecastChart history={data.history} forecast={data.forecast} />
          <p className="text-[11px] text-white/40">White: what sold each week (with stockout and promotion weeks put back to normal). Dashed: the forecast. Shaded: the likely range.</p>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs font-mono">
            <Tile label="Normal rate" value={`${units(data.baseline_weekly)} / wk`} sub="from your sales alone" />
            <Tile
              label="Trend push"
              value={pushed ? `×${trend!.multiplier.toFixed(2)}` : "none"}
              sub={pushed ? trend!.trend_name ?? "rising search interest" : "no trend is moving it"}
            />
            <Tile label="With trend" value={`${units(adjusted ?? data.baseline_weekly)} / wk`} sub="what the restock plans for" />
            <Tile
              label="Restock uses"
              value={data.restock?.weekly_rate !== null && data.restock?.weekly_rate !== undefined ? `${units(data.restock.weekly_rate)} / wk` : "n/a"}
              sub={data.restock ? (data.restock.rate_source === "sales" ? "from your sales" : `the rate you entered${data.typed_weekly_rate ? ` (${units(data.typed_weekly_rate)})` : ""}`) : "no recommendation yet"}
            />
          </div>

          {a && (
            <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-3 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold text-white">How well it has done</span>
                {a.wmape !== null && (
                  <StatusBadge
                    label={a.improvement_pct > 0 ? `${a.improvement_pct}% better than a plain average` : "As good as a plain average"}
                    variant={a.improvement_pct > 0 ? "emerald" : "neutral"}
                  />
                )}
              </div>
              <p className="text-xs text-white/60">{accuracySentence(a)}</p>
              {a.wmape !== null && a.naive_wmape !== null && (
                <p className="text-[11px] text-white/40">
                  A plain average of the last 4 weeks was off by {naShare(a.naive_wmape)} over the same weeks. We only use something fancier when it beats that.
                </p>
              )}
            </div>
          )}

          {data.quality && (data.quality.stockout_weeks_adjusted > 0 || data.quality.promo_weeks_adjusted > 0 || data.quality.returned_units > 0) && (
            <ul className="space-y-1 text-xs text-white/50">
              {data.quality.stockout_weeks_adjusted > 0 && (
                <li>
                  {plural(data.quality.stockout_weeks_adjusted, "week")} out of stock {data.quality.stockout_weeks_adjusted === 1 ? "was" : "were"} put back to what the
                  product normally sells.
                </li>
              )}
              {data.quality.promo_weeks_adjusted > 0 && (
                <li>
                  {plural(data.quality.promo_weeks_adjusted, "promotion week")} {data.quality.promo_weeks_adjusted === 1 ? "was" : "were"} set apart from the normal rate
                  {data.quality.promo_uplift_pct !== null ? `: a promotion week sold about ${Math.max(0, data.quality.promo_uplift_pct)}% more than normal` : ""}.
                </li>
              )}
              {data.quality.returned_units > 0 && <li>{plural(data.quality.returned_units, "returned unit")} taken off the demand.</li>}
            </ul>
          )}
          <p className="text-[11px] text-white/30">Sales through {data.data_through ? shortDate(data.data_through) : "n/a"}. Advisory only: nothing here places an order.</p>
        </>
      )}

      {data && <StockoutManager token={token} data={data} canEdit={canEdit} onChange={load} />}
    </GlassCard>
  );
}
