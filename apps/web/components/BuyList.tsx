"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertCircle, Loader2 } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { StatusBadge, StatusVariant } from "./StatusBadge";
import { BudgetPlanner } from "./BudgetPlanner";
import {
  ApiError,
  BuyList as BuyListData,
  BuyListItem,
  ForecastAccuracyReport,
  ForecastScorecard,
  OverrideEntry,
  PurchaseOrder,
  RecommendationScorecard,
  Scorecard,
  Urgency,
  getBuyList,
  getForecastAccuracy,
  getOverrides,
  downloadBuyListCsv,
  getScorecard,
  setOverride,
  cancelPurchaseOrder,
  createPurchaseOrder,
  downloadPurchaseOrders,
  getPurchaseOrders,
  receivePurchaseOrder,
} from "@/lib/api";
import { shortDate } from "./ForecastCard";
import { KIND_LABEL } from "./DemandEvents";
import { formatCurrency, plural, share } from "@/lib/utils";

const EDITOR_ROLES = ["client_admin", "client_manager"];
const num = (v: number | null | undefined) => (v === null || v === undefined ? "n/a" : Math.round(v).toLocaleString("en-US"));

const naShare = (v: number | null | undefined) => share(v, { empty: "n/a" });

export const URGENCY: Record<Urgency, { label: string; variant: StatusVariant }> = {
  now: { label: "Order now", variant: "rose" },
  this_week: { label: "This week", variant: "amber" },
  this_month: { label: "This month", variant: "sky" },
  later: { label: "Later", variant: "neutral" },
  none: { label: "No order needed", variant: "emerald" },
};

/** "Order by Oct 12" / "Order by today" / "Past its order date (3 days ago)". */
export function orderByText(item: Pick<BuyListItem, "order_by" | "days_until_order">): string {
  if (!item.order_by || item.days_until_order === null) return "n/a";
  if (item.days_until_order < 0) return `${shortDate(item.order_by)} (${-item.days_until_order} days ago)`;
  if (item.days_until_order === 0) return "Today";
  return shortDate(item.order_by);
}

const STOCK_SOURCE: Record<NonNullable<BuyListItem["stock_source"]>, string> = { shopify: "from Shopify", csv: "from your file", manual: "typed in" };

/** "Stock updated today, from Shopify" / "Stock updated 9 days ago, from your file": every quantity rests on this count. */
export function stockAgeText(item: Pick<BuyListItem, "on_hand" | "stock_age_days" | "stock_source">): string | null {
  if (item.on_hand === null) return null;
  const from = item.stock_source ? `, ${STOCK_SOURCE[item.stock_source]}` : "";
  if (item.stock_age_days === null) return "Stock date unknown";
  if (item.stock_age_days === 0) return `Stock updated today${from}`;
  if (item.stock_age_days === 1) return `Stock updated yesterday${from}`;
  return `Stock updated ${item.stock_age_days} days ago${from}`;
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
      <AlertCircle className="h-4 w-4 flex-shrink-0" />
      <span>{children}</span>
    </div>
  );
}

/** Change the quantity on one line. The reason is required: it is what makes the change something we can later check. */
export function OverrideDialog({ token, item, onClose, onSaved }: { token: string; item: BuyListItem; onClose: () => void; onSaved: () => void }) {
  const [qty, setQty] = useState(String(item.order_qty));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const parsed = Number(qty);
  const valid = qty.trim() !== "" && Number.isInteger(parsed) && parsed >= 0 && reason.trim().length >= 3;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      await setOverride(token, item.product_id, { qty: parsed, reason: reason.trim() });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save that change.");
      setBusy(false);
    }
  }

  return (
    <div role="dialog" aria-modal="true" aria-label={`Change the order for ${item.product_name}`} className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <GlassCard className="w-full max-w-md p-6 space-y-4">
        <div>
          <h3 className="text-base font-semibold text-white">Change the order for {item.product_name}</h3>
          <p className="mt-1 text-xs text-white/50">
            We suggest {num(item.recommended_qty)} units. Enter what you will really order and why. Once the weeks it has to cover have passed, we
            compare both numbers with what was actually needed, so you can see whose call was better.
          </p>
        </div>
        <form onSubmit={save} className="space-y-3">
          <label className="block text-xs text-white/60">
            Units you will order
            <input
              type="number"
              min={0}
              step={1}
              value={qty}
              onChange={(e) => setQty(e.target.value)}
              className="mt-1 block w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white"
            />
          </label>
          <label className="block text-xs text-white/60">
            Why (required)
            <textarea
              value={reason}
              maxLength={500}
              rows={3}
              placeholder="For example: a supplier discount at 600 units, or a big order is coming"
              onChange={(e) => setReason(e.target.value)}
              className="mt-1 block w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white placeholder:text-white/30"
            />
          </label>
          {error && <p className="text-xs text-rose-400">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className="rounded-lg border border-white/[0.1] px-4 py-2 text-xs text-white/70 hover:text-white">
              Cancel
            </button>
            <button type="submit" disabled={!valid || busy} className="rounded-lg bg-teal-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50">
              {busy ? "Saving…" : "Save change"}
            </button>
          </div>
        </form>
      </GlassCard>
    </div>
  );
}

/** The date `days` from today, in UTC as the server counts days (YYYY-MM-DD). */
function utcDatePlus(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

/** "Mark as ordered": the order counts as on the way, so the list stops asking for it until it arrives. */
export function MarkOrderedDialog({ token, item, onClose, onSaved }: { token: string; item: BuyListItem; onClose: () => void; onSaved: () => void }) {
  const [qty, setQty] = useState(String(item.order_qty));
  const [expected, setExpected] = useState(utcDatePlus(item.lead_time_days ?? 0));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const parsed = Number(qty);
  const valid = Number.isInteger(parsed) && parsed > 0 && expected >= utcDatePlus(0);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      await createPurchaseOrder(token, { product_id: item.product_id, qty: parsed, expected_on: expected });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the order.");
      setBusy(false);
    }
  }

  return (
    <div role="dialog" aria-modal="true" aria-label={`Mark the order for ${item.product_name} as placed`} className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <GlassCard className="w-full max-w-md p-6 space-y-4">
        <div>
          <h3 className="text-base font-semibold text-white">Mark {item.product_name} as ordered</h3>
          <p className="mt-1 text-xs text-white/50">
            Once you have placed the order{item.supplier ? ` with ${item.supplier}` : ""}, record it here. Its units count as on the way, so the list stops
            asking for them until the order arrives.
          </p>
        </div>
        <form onSubmit={save} className="space-y-3">
          <label className="block text-xs text-white/60">
            Units ordered
            <input type="number" min={1} step={1} value={qty} onChange={(e) => setQty(e.target.value)}
              className="mt-1 block w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white" />
          </label>
          <label className="block text-xs text-white/60">
            Expected to arrive
            <input type="date" min={utcDatePlus(0)} value={expected} onChange={(e) => setExpected(e.target.value)}
              className="mt-1 block w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white" />
          </label>
          {error && <p className="text-xs text-rose-400">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className="rounded-lg border border-white/[0.1] px-4 py-2 text-xs text-white/70 hover:text-white">Cancel</button>
            <button type="submit" disabled={!valid || busy} className="rounded-lg bg-teal-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50">
              {busy ? "Saving…" : "Save order"}
            </button>
          </div>
        </form>
      </GlassCard>
    </div>
  );
}

/** "Due Oct 30" / "Late: was due Oct 20" / "Due Oct 20: your latest stock count should include it". */
export function orderStateText(order: Pick<PurchaseOrder, "state" | "expected_on">): string {
  if (order.state === "late") return `Late: was due ${shortDate(order.expected_on)}`;
  if (order.state === "in_stock_count") return `Due ${shortDate(order.expected_on)}: your latest stock count should include it. Mark it received`;
  return `Due ${shortDate(order.expected_on)}`;
}

/** Open orders: what is on the way, and the buttons to say it arrived or was called off. */
export function OnOrderPanel({ token, orders, canEdit, onChanged }: { token: string; orders: PurchaseOrder[]; canEdit: boolean; onChanged: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (orders.length === 0) return null;

  async function download(format: "csv" | "pdf") {
    setBusy(format);
    setError(null);
    try {
      await downloadPurchaseOrders(token, format);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not download the purchase orders.");
    } finally {
      setBusy(null);
    }
  }

  async function act(order: PurchaseOrder, action: "receive" | "cancel") {
    setBusy(order.id);
    setError(null);
    try {
      await (action === "receive" ? receivePurchaseOrder(token, order.id) : cancelPurchaseOrder(token, order.id));
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update the order.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <GlassCard className="p-4 space-y-3">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-white">On order ({orders.length})</h3>
          <div className="flex gap-2">
            {(["csv", "pdf"] as const).map((format) => (
              <button key={format} type="button" disabled={busy === format} onClick={() => download(format)} aria-label={`Download purchase orders as ${format.toUpperCase()}`}
                className="flex items-center gap-1.5 rounded-lg border border-teal-400/30 px-3 py-1.5 text-[11px] text-teal-200 hover:text-white disabled:opacity-50">
                {busy === format && <Loader2 className="h-3 w-3 animate-spin" />}
                Download {format.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
        <p className="text-[11px] text-white/40">
          Orders you marked as placed. Their units count toward your stock until they arrive. Marking one received adds its units to your stock figure,
          unless Shopify keeps your stock.
        </p>
      </div>
      {error && <p className="text-xs text-rose-400">{error}</p>}
      <ul className="divide-y divide-white/[0.05] text-xs">
        {orders.map((o) => (
          <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <div>
              <span className="font-medium text-white">{o.product_name}</span>
              <span className="text-white/60">: {num(o.qty)} units{o.supplier ? ` from ${o.supplier}` : ""}</span>
              <span className={`block text-[11px] ${o.state === "on_the_way" ? "text-white/40" : "text-amber-300"}`}>{orderStateText(o)}</span>
            </div>
            {canEdit && (
              <div className="flex gap-2">
                <button type="button" disabled={busy === o.id} onClick={() => act(o, "receive")} aria-label={`Received ${o.product_name}`}
                  className="rounded-lg border border-teal-400/30 px-3 py-1.5 text-[11px] text-teal-200 hover:text-white disabled:opacity-50">Received</button>
                <button type="button" disabled={busy === o.id} onClick={() => act(o, "cancel")} aria-label={`Cancel order for ${o.product_name}`}
                  className="rounded-lg border border-white/[0.1] px-3 py-1.5 text-[11px] text-white/60 hover:text-white disabled:opacity-50">Cancel order</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </GlassCard>
  );
}

export function BuyListPanel({ token, role }: { token: string; role: string }) {
  const [data, setData] = useState<BuyListData | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<BuyListItem | null>(null);
  const [ordering, setOrdering] = useState<BuyListItem | null>(null);
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  // null = every supplier, "" = the orders with no supplier set. A link from the Monday email opens on one supplier (?supplier=).
  const [supplier, setSupplier] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const canEdit = EDITOR_ROLES.includes(role);

  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get("supplier");
    if (asked !== null) setSupplier(asked);
  }, []);

  const load = useCallback(async () => {
    try {
      const [list, open] = await Promise.all([getBuyList(token, showAll), getPurchaseOrders(token)]);
      setData(list);
      setOrders(open);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load the buy list.");
    }
  }, [token, showAll]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) return <Notice>{error}</Notice>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;

  const groups = supplierGroups(data.items);
  const items = supplier === null ? data.items : data.items.filter((i) => sameSupplier(i, supplier));
  const chosen = supplier === null ? null : groups.find((g) => sameSupplier({ supplier: g.name }, supplier));

  async function downloadSupplier(name: string) {
    setDownloading(true);
    try {
      await downloadBuyListCsv(token, name);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not download this supplier's order.");
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2 text-xs">
          <StatusBadge label={`${data.counts.now} to order now`} variant={data.counts.now ? "rose" : "neutral"} />
          <StatusBadge label={`${data.counts.this_week} this week`} variant={data.counts.this_week ? "amber" : "neutral"} />
          <StatusBadge label={`${data.counts.this_month} this month`} variant="neutral" />
        </div>
        <label className="flex items-center gap-2 text-xs text-white/50">
          <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />
          Show products that need no order
        </label>
      </div>

      <ValuesSummary data={data} />
      {data.values.orders > 0 && <BudgetPlanner token={token} />}

      {groups.some((g) => g.name) && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-white/40">Supplier</span>
          <SupplierChip label="All" active={supplier === null} onClick={() => setSupplier(null)} />
          {groups.map((g) => (
            <SupplierChip key={g.name} label={`${g.name || "No supplier set"} (${g.orders})`} active={supplier !== null && sameSupplier({ supplier: g.name }, supplier)} onClick={() => setSupplier(g.name)} />
          ))}
          {chosen && chosen.orders > 0 && (
            <button type="button" onClick={() => downloadSupplier(chosen.name)} disabled={downloading} className="ml-auto flex items-center gap-2 rounded-lg border border-teal-400/30 px-3 py-1.5 text-teal-200 hover:text-white disabled:opacity-50">
              {downloading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              Download {chosen.name || "no-supplier"} order ({num(chosen.units)} units{chosen.value !== null ? `, ${formatCurrency(chosen.value, data.currency)}` : ""})
            </button>
          )}
        </div>
      )}

      {items.some((i) => i.stock_stale) && (
        <div className="flex items-center gap-2 rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-xs text-amber-200">
          <AlertCircle className="h-4 w-4 flex-shrink-0" />
          <span>
            {plural(items.filter((i) => i.stock_stale).length, "product's", "products'")} stock was last updated over a week ago, so those quantities may be off.
            Update stock in the <Link href="/catalog" className="underline hover:text-white">Product Catalog</Link>, or connect Shopify on the{" "}
            <Link href="/sales" className="underline hover:text-white">Sales Data</Link> page to update it every day.
          </span>
        </div>
      )}

      {items.length === 0 ? (
        <GlassCard className="p-6 text-sm text-white/60 space-y-2">
          <p>Nothing to order right now.</p>
          <p className="text-xs text-white/40">
            The list is built from your stock levels, lead times and sales. Add stock and lead time to products in the{" "}
            <Link href="/catalog" className="text-teal-300 hover:underline">Product Catalog</Link>, and{" "}
            <Link href="/sales" className="text-teal-300 hover:underline">upload sales</Link> so we can work out how fast each one sells.
          </p>
        </GlassCard>
      ) : (
        <GlassCard className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
                <th className="px-4 py-3 font-medium">When</th>
                <th className="px-4 py-3 font-medium">Product</th>
                <th className="px-4 py-3 font-medium text-right">On hand</th>
                <th className="px-4 py-3 font-medium text-right">Selling</th>
                <th className="px-4 py-3 font-medium text-right">Cover</th>
                <th className="px-4 py-3 font-medium text-right">Order</th>
                <th className="px-4 py-3 font-medium">Order by</th>
                <th className="px-4 py-3 font-medium">Why</th>
                {canEdit && <th className="px-4 py-3" />}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05]">
              {items.map((item) => (
                <tr key={item.product_id} className="align-top text-white/80">
                  <td className="px-4 py-3">
                    <StatusBadge label={URGENCY[item.urgency].label} variant={URGENCY[item.urgency].variant} />
                  </td>
                  <td className="px-4 py-3">
                    <Link href={`/products/${item.product_id}`} className="font-medium text-white hover:text-teal-300">
                      {item.product_name}
                    </Link>
                    {item.sku && <span className="block font-mono text-[11px] text-white/30">{item.sku}</span>}
                    {supplier === null && item.supplier && <span className="block text-[11px] text-white/40">from {item.supplier}</span>}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {num(item.on_hand)}
                    {item.on_order > 0 && <span className="block text-[11px] text-teal-300">+{num(item.on_order)} on order</span>}
                    {stockAgeText(item) && <span className={`block text-[11px] ${item.stock_stale ? "text-amber-300" : "text-white/30"}`}>{stockAgeText(item)}</span>}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {num(item.adjusted_weekly)}/wk
                    <span className="block text-[11px] text-white/30">{item.rate_source === "sales" ? "from your sales" : "rate you entered"}</span>
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{item.weeks_of_cover === null ? "n/a" : `${item.weeks_of_cover.toFixed(1)} wk`}</td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    <span className="font-bold text-white">{num(item.order_qty)}</span>
                    {item.override && <span className="block text-[11px] text-amber-300">changed from {num(item.override.was)}</span>}
                    {item.order_qty > 0 && item.order_value !== null && <span className="block text-[11px] text-white/40">{formatCurrency(item.order_value, data.currency)}</span>}
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">{orderByText(item)}</td>
                  <td className="px-4 py-3 text-white/60 max-w-xs">
                    {item.why}
                    {item.override && <span className="block text-[11px] text-white/40">Your reason: {item.override.reason}</span>}
                  </td>
                  {canEdit && (
                    <td className="px-4 py-3 text-right whitespace-nowrap space-x-2">
                      {item.order_qty > 0 && (
                        <button type="button" onClick={() => setOrdering(item)} aria-label={`Mark ${item.product_name} as ordered`}
                          className="rounded-lg bg-teal-400/90 px-3 py-1.5 text-[11px] font-semibold text-slate-950 hover:bg-teal-300">
                          Mark as ordered
                        </button>
                      )}
                      <button type="button" onClick={() => setEditing(item)} className="rounded-lg border border-white/[0.1] px-3 py-1.5 text-[11px] text-white/70 hover:text-white">
                        Change
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      )}
      <OnOrderPanel token={token} orders={orders} canEdit={canEdit} onChanged={load} />
      <p className="text-[11px] text-white/30">Suggestions only: nothing here places an order. Dates are the last day to order so stock arrives before it runs out.</p>

      {ordering && (
        <MarkOrderedDialog
          token={token}
          item={ordering}
          onClose={() => setOrdering(null)}
          onSaved={() => {
            setOrdering(null);
            load();
          }}
        />
      )}

      {editing && (
        <OverrideDialog
          token={token}
          item={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
    </div>
  );
}

export function AccuracyPanel({ token }: { token: string }) {
  const [data, setData] = useState<ForecastAccuracyReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getForecastAccuracy(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load the accuracy report."));
  }, [token]);

  if (error) return <Notice>{error}</Notice>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;

  const { portfolio: p, reconciliation: r } = data;
  const ready = data.products.filter((x) => x.state === "ready");
  const waiting = data.products.filter((x) => x.state !== "ready");

  return (
    <div className="space-y-4">
      <GlassCard variant="glow" className="p-5 space-y-2">
        <p className="text-sm font-semibold text-white">Backtest: how the method does on past weeks</p>
        {p.wmape === null ? (
          <p className="text-xs text-white/50">
            No product has enough sales to check yet ({p.insufficient} too new, {p.stale} with old data). A product needs 12 complete weeks of sales.
          </p>
        ) : (
          <>
            <p className="text-sm text-white/80">
              Across {plural(p.ready, "product")}, on weeks the forecast had not seen, it was typically off by <span className="font-bold text-white">{naShare(p.wmape)}</span>. A plain
              average of the last 4 weeks was off by {naShare(p.naive_wmape)}.
              {p.improvement_pct > 0 ? ` That is ${p.improvement_pct}% better.` : " So for now it is no better than the plain average, and we use the plain average."}
            </p>
            {p.bias_pct !== null && Math.abs(p.bias_pct) >= 3 && (
              <p className="text-xs text-white/50">On the whole it forecasts too {p.bias_pct > 0 ? "high" : "low"} by about {Math.abs(Math.round(p.bias_pct))}%.</p>
            )}
          </>
        )}
      </GlassCard>

      <GlassCard className="p-5 space-y-2">
        <p className="text-sm font-semibold text-white">Forecast against what really sold</p>
        {r.weeks.length === 0 ? (
          <p className="text-xs text-white/50">{r.note ?? "Forecasts are saved every Monday. Once a week has passed, it appears here next to what sold."}</p>
        ) : (
          <>
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
                  <th className="py-2 font-medium">Week of</th>
                  <th className="py-2 font-medium text-right">Forecast</th>
                  <th className="py-2 font-medium text-right">Sold</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-white/80">
                {r.weeks.map((w) => (
                  <tr key={w.week_start}>
                    <td className="py-2">{shortDate(w.week_start)}</td>
                    <td className="py-2 text-right tabular-nums">{num(w.forecast)}</td>
                    <td className="py-2 text-right tabular-nums">{num(w.actual)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {r.wmape !== null && <p className="text-[11px] text-white/40">Typically off by {naShare(r.wmape)} across {plural(r.products, "product")}.</p>}
          </>
        )}
      </GlassCard>

      {ready.length > 0 && (
        <GlassCard className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
                <th className="px-4 py-3 font-medium">Product</th>
                <th className="px-4 py-3 font-medium">Method</th>
                <th className="px-4 py-3 font-medium text-right">Typical miss</th>
                <th className="px-4 py-3 font-medium text-right">Plain average</th>
                <th className="px-4 py-3 font-medium text-right">Bias</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05] text-white/80">
              {ready.map((x) => (
                <tr key={x.product_id}>
                  <td className="px-4 py-3">
                    <Link href={`/products/${x.product_id}`} className="hover:text-teal-300">{x.product_name}</Link>
                  </td>
                  <td className="px-4 py-3">{x.method}</td>
                  <td className="px-4 py-3 text-right tabular-nums">{naShare(x.wmape)}</td>
                  <td className="px-4 py-3 text-right tabular-nums">{naShare(x.naive_wmape)}</td>
                  <td className="px-4 py-3 text-right tabular-nums">{x.bias_pct === null || x.bias_pct === undefined ? "n/a" : `${x.bias_pct > 0 ? "+" : ""}${Math.round(x.bias_pct)}%`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      )}

      {waiting.length > 0 && (
        <p className="text-xs text-white/40">
          Not forecast yet: {waiting.filter((x) => x.state === "insufficient").length} with too few weeks of sales,{" "}
          {waiting.filter((x) => x.state === "stale").length} with sales that stopped more than 6 weeks ago.
        </p>
      )}
    </div>
  );
}

const WINNER: Record<NonNullable<OverrideEntry["winner"]>, { label: string; variant: StatusVariant }> = {
  override: { label: "Your number was closer", variant: "emerald" },
  recommendation: { label: "The suggestion was closer", variant: "indigo" },
  same: { label: "Equally close", variant: "neutral" },
};

export function ChangesPanel({ token }: { token: string }) {
  const [data, setData] = useState<Awaited<ReturnType<typeof getOverrides>> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getOverrides(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load your changes."));
  }, [token]);

  if (error) return <Notice>{error}</Notice>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;

  const s = data.summary;
  if (data.items.length === 0) {
    return <GlassCard className="p-6 text-sm text-white/60">You have not changed any quantities. When you do, we keep your reason and later show whether your number or ours was closer to what was needed.</GlassCard>;
  }
  return (
    <div className="space-y-4">
      <GlassCard className="p-5 text-sm text-white/80">
        {s.evaluated === 0 ? (
          <>You have made {plural(s.total, "change")}. None has run its course yet, so it is too early to say whose number was closer.</>
        ) : (
          <>
            Of {plural(s.evaluated, "change")} that {s.evaluated === 1 ? "has" : "have"} run {s.evaluated === 1 ? "its" : "their"} course, your number was closer{" "}
            {plural(s.override_closer, "time")}, ours {plural(s.recommendation_closer, "time")}
            {s.same ? ` and ${s.same} ${s.same === 1 ? "was" : "were"} equal` : ""}.
          </>
        )}
      </GlassCard>
      <GlassCard className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
              <th className="px-4 py-3 font-medium">Date</th>
              <th className="px-4 py-3 font-medium">Product</th>
              <th className="px-4 py-3 font-medium text-right">We said</th>
              <th className="px-4 py-3 font-medium text-right">You ordered</th>
              <th className="px-4 py-3 font-medium">Your reason</th>
              <th className="px-4 py-3 font-medium">Result</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/[0.05] text-white/80">
            {data.items.map((o) => (
              <tr key={o.id} className="align-top">
                <td className="px-4 py-3 whitespace-nowrap">{shortDate(o.decided_on)}</td>
                <td className="px-4 py-3">{o.product_name}</td>
                <td className="px-4 py-3 text-right tabular-nums">{num(o.recommended_qty)}</td>
                <td className="px-4 py-3 text-right tabular-nums">{num(o.override_qty)}</td>
                <td className="px-4 py-3 text-white/60 max-w-xs">{o.reason}</td>
                <td className="px-4 py-3">
                  {o.status === "pending" || !o.winner ? (
                    <span className="text-white/40">Checked after {shortDate(o.evaluated_on)}</span>
                  ) : (
                    <>
                      <StatusBadge label={WINNER[o.winner].label} variant={WINNER[o.winner].variant} />
                      <span className="block text-[11px] text-white/40">{num(o.needed)} were needed</span>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </GlassCard>
    </div>
  );
}

/** "Typically off by 12% ... a plain average was off by 20%, so ours is 40% better." */
export function forecastSentence(f: ForecastScorecard): string {
  const base = `Typically off by ${naShare(f.wmape)} across ${plural(f.scored_weeks, "product-week")} (${plural(f.products, "product")}). A plain average of the last 4 weeks was off by ${naShare(f.naive_wmape)}`;
  return f.improvement_pct > 0 ? `${base}, so ours is ${f.improvement_pct}% better.` : `${base}; ours is no better so far.`;
}

/** Whether the "likely range" really holds the actual week as often as it claims. */
export function coverageSentence(f: ForecastScorecard): string {
  if (f.range_coverage === null) return "";
  const base = `The likely range held the real week ${naShare(f.range_coverage)} of the time; it should hold about ${naShare(f.range_target)}.`;
  if (f.range_coverage < f.range_target - 0.1) return `${base} It is too tight.`;
  if (f.range_coverage > f.range_target + 0.12) return `${base} It is wider than it needs to be.`;
  return base;
}

export function recommendationSentence(r: RecommendationScorecard): string {
  const judged = r.scored - r.unclear;
  const parts = [`Of ${plural(judged, "recommendation")} that could be judged, ${naShare(r.pct_right)} were about right (within 20% of what was needed).`];
  parts.push(`Too little: ${r.too_little}. Too much: ${r.too_much}.`);
  if (r.unclear > 0) parts.push(`${plural(r.unclear, "product")} ran out during the period, so ${r.unclear === 1 ? "it" : "they"} could not be judged.`);
  return parts.join(" ");
}

/** What we actually said, scored: every Monday each product's forecast and restock recommendation is kept exactly as given, and
 *  scored against what sold once the weeks have passed. Unlike the backtest below it, nothing here is revised afterwards. */
export function ScorecardPanel({ token }: { token: string }) {
  const [data, setData] = useState<Scorecard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getScorecard(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load the scorecard."));
  }, [token]);

  if (error) return <Notice>{error}</Notice>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;
  const { forecasts: f, recommendations: r, waiting: w } = data;

  return (
    <GlassCard variant="glow" className="p-5 space-y-3">
      <p className="text-sm font-semibold text-white">Scorecard: what we actually said</p>
      <p className="text-xs text-white/50">
        Every Monday we keep each product&apos;s forecast and restock recommendation exactly as we gave it. Once the weeks have passed we score them against what
        really sold. Nothing here is revised afterwards.
      </p>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2 rounded-xl bg-white/[0.03] border border-white/[0.06] p-4">
          <p className="text-xs font-semibold text-white">Forecasts</p>
          {f.scored_weeks === 0 ? (
            <p className="text-xs text-white/50">
              None scored yet. {plural(w.forecast_weeks, "forecast week")} saved and waiting
              {w.first_forecast_week_to_score ? `; the first can be scored from ${shortDate(w.first_forecast_week_to_score)}` : ""}.
            </p>
          ) : (
            <>
              <p className="text-sm text-white/80">{forecastSentence(f)}</p>
              <p className="text-xs text-white/50">{coverageSentence(f)}</p>
              {f.bias_pct !== null && Math.abs(f.bias_pct) >= 3 && (
                <p className="text-xs text-white/50">On the whole it forecast too {f.bias_pct > 0 ? "high" : "low"} by about {Math.abs(Math.round(f.bias_pct))}%.</p>
              )}
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
                    <th className="py-1.5 font-medium">Weeks ahead</th>
                    <th className="py-1.5 font-medium text-right">Scored</th>
                    <th className="py-1.5 font-medium text-right">Typical miss</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] text-white/80">
                  {f.by_weeks_ahead.map((g) => (
                    <tr key={g.weeks_ahead}>
                      <td className="py-1.5">{g.weeks_ahead}</td>
                      <td className="py-1.5 text-right tabular-nums">{g.scored}</td>
                      <td className="py-1.5 text-right tabular-nums">{naShare(g.wmape)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {f.by_method.length > 1 && (
                <p className="text-[11px] text-white/40">By method: {f.by_method.map((g) => `${g.method} ${naShare(g.wmape)} (${g.scored})`).join(", ")}.</p>
              )}
            </>
          )}
        </div>

        <div className="space-y-2 rounded-xl bg-white/[0.03] border border-white/[0.06] p-4">
          <p className="text-xs font-semibold text-white">Restock recommendations</p>
          {r.scored === 0 ? (
            <p className="text-xs text-white/50">
              None scored yet. {plural(w.recommendations, "recommendation")} saved
              {w.next_recommendation_verdict_on ? `; the first verdict comes on ${shortDate(w.next_recommendation_verdict_on)}, once the days its order had to cover are over` : ""}.
            </p>
          ) : (
            <>
              <p className="text-sm text-white/80">{recommendationSentence(r)}</p>
              <p className="text-xs text-white/50">
                Across them we were short by {plural(r.units_short, "unit")} and over by {plural(r.units_over, "unit")}.
              </p>
              {r.by_rate_source.length > 1 && (
                <p className="text-[11px] text-white/40">
                  {r.by_rate_source.map((g) => `${g.rate_source === "sales" ? "From your sales" : "From the rate you entered"}: ${naShare(g.pct_right)} right (${g.scored})`).join(" · ")}
                </p>
              )}
            </>
          )}
        </div>
      </div>
      <UpliftCheck rows={r.uplift_check ?? []} />
      <WarningOutcomes rows={data.warnings ?? []} />
    </GlassCard>
  );
}

const signedPct = (v: number) => `${v > 0 ? "+" : ""}${Math.round(v)}%`;

/** "Trend-driven orders (6): we expected +32%; sales came in +18% above the rate." and the routine yardstick beside it. */
export function upliftSentence(row: { trend_driven: boolean; orders: number; predicted_lift_pct: number | null; actual_lift_pct: number | null }): string | null {
  if (row.orders === 0 || row.actual_lift_pct === null) return null;
  if (!row.trend_driven) return `Routine orders (${row.orders}): sales came in ${signedPct(row.actual_lift_pct)} against the rate we used.`;
  return `Trend-driven orders (${row.orders}): we expected ${signedPct(row.predicted_lift_pct ?? 0)}; sales came in ${signedPct(row.actual_lift_pct)} against the rate.`;
}

/** Did the trend uplift come true? Shown once at least one scored order can be compared. */
export function UpliftCheck({ rows }: { rows: { trend_driven: boolean; orders: number; predicted_lift_pct: number | null; actual_lift_pct: number | null }[] }) {
  const lines = rows.map(upliftSentence).filter((s): s is string => s !== null);
  if (lines.length === 0) return null;
  return (
    <div className="space-y-2 rounded-xl bg-white/[0.03] border border-white/[0.06] p-4">
      <p className="text-xs font-semibold text-white">Did the trend uplift come true?</p>
      <ul className="space-y-1 text-xs text-white/70">{lines.map((l) => <li key={l}>{l}</li>)}</ul>
      <p className="text-[11px] text-white/40">Products that ran out are left out: their sales understate demand.</p>
    </div>
  );
}

/** Did the warnings come true? Only kinds that were raised; a kind not yet judgeable says how many are waiting. */
export function WarningOutcomes({ rows }: { rows: Scorecard["warnings"] }) {
  const raised = rows.filter((w) => w.raised > 0);
  if (raised.length === 0) return null;
  return (
    <div className="space-y-2 rounded-xl bg-white/[0.03] border border-white/[0.06] p-4">
      <p className="text-xs font-semibold text-white">Did the warnings come true?</p>
      <ul className="space-y-1 text-xs text-white/70">
        {raised.map((w) => (
          <li key={w.kind}>
            <span className="text-white">{KIND_LABEL[w.kind]}</span>:{" "}
            {w.judged === 0
              ? `${plural(w.raised, "warning")}, too recent to judge yet`
              : `${w.came_true} of ${w.judged} came true (${naShare(w.pct_true)})${w.raised > w.judged ? `, ${w.raised - w.judged} still too recent` : ""}`}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** `supplier` as chosen (case ignored); "" means the items with no supplier set. */
export function sameSupplier(item: Pick<BuyListItem, "supplier">, supplier: string): boolean {
  return (item.supplier ?? "").toLowerCase() === supplier.trim().toLowerCase();
}

/** Each supplier with its orders and units to order (orders with a quantity only), named suppliers A-Z and "no supplier" last. */
/** Orders per supplier; `value` adds up the orders that have a unit cost (null when none has one). */
export function supplierGroups(items: BuyListItem[]): { name: string; orders: number; units: number; value: number | null }[] {
  const by = new Map<string, { name: string; orders: number; units: number; value: number | null }>();
  for (const i of items) {
    const key = (i.supplier ?? "").toLowerCase();
    const g = by.get(key) ?? { name: i.supplier ?? "", orders: 0, units: 0, value: null };
    if (i.order_qty > 0) {
      g.orders += 1;
      g.units += i.order_qty;
      if (i.order_value !== null && i.order_value !== undefined) g.value = Math.round(((g.value ?? 0) + i.order_value) * 100) / 100;
    }
    by.set(key, g);
  }
  return [...by.values()].sort((a, b) => (a.name === "" ? 1 : 0) - (b.name === "" ? 1 : 0) || a.name.localeCompare(b.name));
}

/** "Orders on this list: $4,820.00 at cost (2 have no unit cost)" and "Stock on hand: $12,400.00 at cost, plus $3,100.00 on order". */
export function ValuesSummary({ data }: { data: Pick<BuyListData, "values" | "currency"> }) {
  const v = data.values;
  if (!v) return null;
  const anyOrderValue = v.orders > v.orders_without_cost;
  const anyStockValue = v.stock_value > 0 || v.on_order_value > 0;
  if (!anyOrderValue && !anyStockValue && !v.stock_without_cost) return null;
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-white/60">
      {anyOrderValue && (
        <span>
          Orders on this list: <strong className="text-white">{formatCurrency(v.order_value, data.currency)}</strong> at cost
          {v.orders_without_cost > 0 && <span className="text-white/40"> ({plural(v.orders_without_cost, "has", "have")} no unit cost)</span>}
        </span>
      )}
      {anyStockValue && (
        <span>
          Stock on hand: <strong className="text-white">{formatCurrency(v.stock_value, data.currency)}</strong> at cost
          {v.on_order_value > 0 && <>, plus {formatCurrency(v.on_order_value, data.currency)} on order</>}
        </span>
      )}
      {v.stock_without_cost > 0 && (
        <span className="text-white/40">
          {plural(v.stock_without_cost, "product")} with stock {v.stock_without_cost === 1 ? "has" : "have"} no unit cost yet: add it in the{" "}
          <Link href="/catalog" className="underline hover:text-white">Product Catalog</Link> to value it.
        </span>
      )}
    </div>
  );
}

function SupplierChip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={active} onClick={onClick} className={`rounded-full border px-3 py-1 ${active ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/10 text-white/55 hover:text-white"}`}>
      {label}
    </button>
  );
}

export function DownloadButton({ onClick, busy }: { onClick: () => void; busy: boolean }) {
  return (
    <button type="button" onClick={onClick} disabled={busy} className="flex items-center gap-2 rounded-xl border border-white/[0.1] px-4 py-2 text-xs text-white/70 hover:text-white disabled:opacity-50">
      {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      <span>Download as spreadsheet</span>
    </button>
  );
}
