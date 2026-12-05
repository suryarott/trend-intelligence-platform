"use client";

import React, { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { CATEGORY_OPTIONS, ProductImage, categoryLabel } from "@/components/ProductImage";
import { ProductEnrichmentCard } from "@/components/ProductEnrichmentCard";
import { LiveMarketplaceCard } from "@/components/LiveMarketplaceCard";
import { MarketTrendCard } from "@/components/MarketTrendCard";
import { MarketplaceMomentumCard } from "@/components/MarketplaceMomentumCard";
import { PricePositionCard } from "@/components/PricePositionCard";
import { StoreMatchesCard } from "@/components/CompetitorStores";
import { ForecastCard } from "@/components/ForecastCard";
import { DemandEvents } from "@/components/DemandEvents";
import {
  ArrowLeft,
  Sparkles,
  Boxes,
  Gauge,
  ShoppingCart,
  Search,
  AlertCircle,
  Loader2,
} from "lucide-react";
import { formatCurrency, formatNumber, formatRelativeTime } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { MARKET } from "@/lib/market";
import {
  ApiError,
  Product,
  ProductTrend,
  ProductInventory,
  PurchaseRecommendation,
  ProductDemandSignal,
  getProduct,
  getProductTrends,
  getProductInventory,
  getProductPurchaseRecommendations,
  getProductDemandSignal,
  updateProduct,
  updateProductInventory,
} from "@/lib/api";

function statusVariant(status: string): StatusVariant {
  const s = (status || "").toLowerCase();
  if (s === "active") return "emerald";
  if (s === "draft" || s === "pending") return "amber";
  if (s === "archived" || s === "inactive" || s === "failed") return "rose";
  return "neutral";
}

const RISK_VARIANT: Record<PurchaseRecommendation["risk_level"], StatusVariant> = {
  CRITICAL: "rose",
  WARNING: "amber",
  OK: "emerald",
};

const SIGNAL_LEVEL_META: Record<
  ProductDemandSignal["signal_level"],
  { label: string; variant: StatusVariant }
> = {
  product: { label: "Product-level signal", variant: "emerald" },
  category: { label: "Category fallback", variant: "amber" },
  neutral_prior: { label: "Neutral prior (low confidence)", variant: "neutral" },
};

export default function ProductDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [product, setProduct] = useState<Product | null>(null);
  const [trends, setTrends] = useState<ProductTrend[]>([]);
  const [inventory, setInventory] = useState<ProductInventory | null>(null);
  const [purchaseRecs, setPurchaseRecs] = useState<PurchaseRecommendation[]>([]);
  const [demandSignals, setDemandSignals] = useState<ProductDemandSignal[]>([]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [inventoryEditing, setInventoryEditing] = useState(false);
  const [inventoryForm, setInventoryForm] = useState({
    current_stock: "",
    avg_weekly_sell_through: "",
    lead_time_days: "",
    safety_stock_days: "",
    moq: "",
    supplier: "",
    unit_cost: "",
  });
  const [savingInventory, setSavingInventory] = useState(false);
  const [inventoryError, setInventoryError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const [productRes, trendsRes, inventoryRes, purchaseRes, demandRes] = await Promise.allSettled([
        getProduct(session.accessToken, id),
        getProductTrends(session.accessToken, id),
        getProductInventory(session.accessToken, id),
        getProductPurchaseRecommendations(session.accessToken, id),
        getProductDemandSignal(session.accessToken, id),
      ]);

      if (productRes.status === "rejected") {
        throw productRes.reason;
      }
      setProduct(productRes.value);
      setTrends(trendsRes.status === "fulfilled" ? trendsRes.value : []);
      // Inventory legitimately 404s when nothing has been tracked yet —
      // treat any failure here as "not tracked" rather than a page error.
      setInventory(inventoryRes.status === "fulfilled" ? inventoryRes.value : null);
      setPurchaseRecs(purchaseRes.status === "fulfilled" ? purchaseRes.value : []);
      setDemandSignals(demandRes.status === "fulfilled" ? demandRes.value : []);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load product.");
    } finally {
      setLoading(false);
    }
  }, [session, id]);

  useEffect(() => {
    if (!ready || !session) return;
    load();
  }, [ready, session, load]);

  const openInventoryEditor = () => {
    setInventoryForm({
      current_stock: inventory?.current_stock?.toString() ?? "",
      avg_weekly_sell_through: inventory?.avg_weekly_sell_through?.toString() ?? "",
      lead_time_days: inventory?.lead_time_days?.toString() ?? "",
      safety_stock_days: inventory?.safety_stock_days?.toString() ?? "",
      moq: inventory?.moq?.toString() ?? "",
      supplier: inventory?.supplier ?? "",
      unit_cost: inventory?.unit_cost?.toString() ?? "",
    });
    setInventoryError(null);
    setInventoryEditing(true);
  };

  const saveInventory = async () => {
    if (!session) return;
    setSavingInventory(true);
    setInventoryError(null);
    try {
      const toNumOrUndefined = (v: string) => (v.trim() === "" ? undefined : Number(v));
      const updated = await updateProductInventory(session.accessToken, id, {
        current_stock: toNumOrUndefined(inventoryForm.current_stock) ?? null,
        avg_weekly_sell_through: toNumOrUndefined(inventoryForm.avg_weekly_sell_through) ?? null,
        lead_time_days: toNumOrUndefined(inventoryForm.lead_time_days) ?? null,
        safety_stock_days: toNumOrUndefined(inventoryForm.safety_stock_days) ?? 0,
        moq: toNumOrUndefined(inventoryForm.moq) ?? 0,
        supplier: inventoryForm.supplier.trim() || null,
        unit_cost: toNumOrUndefined(inventoryForm.unit_cost) ?? null,
      });
      setInventory(updated);
      setInventoryEditing(false);
    } catch (err) {
      setInventoryError(err instanceof ApiError ? err.message : "Failed to update inventory.");
    } finally {
      setSavingInventory(false);
    }
  };

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <button
          onClick={() => router.back()}
          className="flex items-center gap-1.5 text-xs text-white/50 hover:text-white transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Back to Product Catalog</span>
        </button>

        {loading && (
          <div className="space-y-6">
            <GlassCard className="p-8 h-40 animate-pulse"><span /></GlassCard>
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <GlassCard className="p-6 h-64 animate-pulse lg:col-span-2"><span /></GlassCard>
              <GlassCard className="p-6 h-64 animate-pulse"><span /></GlassCard>
            </div>
          </div>
        )}

        {!loading && error && (
          <GlassCard className="p-6 flex items-center justify-between gap-4">
            <div className="flex items-center gap-3 text-rose-300 text-sm">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
            <button
              onClick={load}
              className="px-3 py-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.1] text-xs font-semibold text-white border border-white/[0.1]"
            >
              Retry
            </button>
          </GlassCard>
        )}

        {!loading && !error && product && (
          <>
            {/* Header */}
            <GlassCard variant="glow" className="p-6 lg:p-8 space-y-6">
              <div className="flex flex-col lg:flex-row lg:items-start gap-6">
                <ProductImage
                  src={product.image_url}
                  category={product.category}
                  alt={product.name}
                  className="h-40 w-40 rounded-2xl shrink-0"
                  iconClassName="h-14 w-14"
                />
                <div className="space-y-2">
                  <div className="flex items-center gap-3">
                    {session && ["client_admin", "client_manager"].includes(session.role) ? (
                      <CategoryPicker token={session.accessToken} product={product} onSaved={setProduct} />
                    ) : (
                      <span className="text-xs font-mono text-teal-400 uppercase tracking-wider">
                        {categoryLabel(product.category)}
                      </span>
                    )}
                    {product.sku && <span className="text-xs font-mono text-white/60">SKU {product.sku}</span>}
                    <LaunchDateField
                      token={session && ["client_admin", "client_manager"].includes(session.role) ? session.accessToken : null}
                      product={product}
                      onSaved={setProduct}
                    />
                    {MARKET.code === "IN" && (
                      <FlipkartFsnField
                        token={session && ["client_admin", "client_manager"].includes(session.role) ? session.accessToken : null}
                        product={product}
                        onSaved={setProduct}
                      />
                    )}
                    <StatusBadge label={product.status} variant={statusVariant(product.status)} />
                  </div>
                  <h1 className="text-2xl lg:text-3xl font-extrabold text-white">{product.name}</h1>
                  <SearchPhraseField
                    token={session && ["client_admin", "client_manager"].includes(session.role) ? session.accessToken : null}
                    product={product}
                    onSaved={setProduct}
                  />
                  {product.description && (
                    <p className="text-sm text-white/50 max-w-2xl">{product.description}</p>
                  )}
                  <div className="flex items-center gap-4 text-xs font-mono text-white/40">
                    <span>Source: {product.source}</span>
                    {product.tags && product.tags.length > 0 && (
                      <>
                        <span>•</span>
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {product.tags.map((t, idx) => (
                            <span key={idx} className="px-2 py-0.5 rounded bg-white/[0.04] text-white/60">
                              {t}
                            </span>
                          ))}
                        </div>
                      </>
                    )}
                  </div>
                  <ProductAttributes attributes={product.attributes} />
                  <Link
                    href={`/research?q=${encodeURIComponent(product.name)}`}
                    className="inline-flex items-center gap-1.5 text-xs text-teal-400 hover:text-teal-300"
                  >
                    <Search className="h-3.5 w-3.5" /> Research this product&apos;s market
                  </Link>
                </div>
              </div>
            </GlassCard>

            {session && <LiveMarketplaceCard token={session.accessToken} productId={product.id} />}
            {session && <MarketTrendCard token={session.accessToken} productId={product.id} />}
            {session && <MarketplaceMomentumCard token={session.accessToken} productId={product.id} />}

            {session && <DemandEvents token={session.accessToken} role={session.role} productId={product.id} />}

            {session && <ForecastCard token={session.accessToken} productId={product.id} role={session.role} />}

            {session && <PricePositionCard token={session.accessToken} productId={product.id} role={session.role} />}
            {session && <StoreMatchesCard token={session.accessToken} productId={product.id} />}

            {session && (
              <ProductEnrichmentCard
                token={session.accessToken}
                productId={product.id}
                productName={product.name}
                onApplied={load}
              />
            )}

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              {/* Demand signal + purchase recommendations */}
              <div className="lg:col-span-2 space-y-6">
                <GlassCard className="p-6">
                  <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08] mb-4">
                    <Gauge className="h-4 w-4 text-teal-400" />
                    <h3 className="text-base font-semibold text-white">Demand Signal</h3>
                  </div>
                  {demandSignals.length === 0 ? (
                    <p className="text-sm text-white/40 py-6 text-center">
                      No demand signal has been computed for this product yet.
                    </p>
                  ) : (
                    <div className="space-y-3">
                      {demandSignals.map((sig, idx) => {
                        const meta = SIGNAL_LEVEL_META[sig.signal_level];
                        return (
                          <div
                            key={`${sig.trend_id ?? "none"}-${idx}`}
                            className="p-4 rounded-xl bg-white/[0.02] border border-white/[0.06] space-y-3"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2">
                                <span className="text-sm font-semibold text-white">
                                  {sig.trend_name || "General demand"}
                                </span>
                                <StatusBadge label={meta.label} variant={meta.variant} size="sm" />
                              </div>
                              <span className="text-lg font-mono font-bold text-white">
                                {formatNumber(sig.demand_signal, { maximumFractionDigits: 2 })}
                              </span>
                            </div>
                            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-mono text-white/50">
                              <div>
                                <span className="text-white/30 block">Opportunity</span>
                                {sig.opportunity_contribution ?? "—"}
                              </div>
                              <div>
                                <span className="text-white/30 block">Search Volume</span>
                                {sig.search_volume_contribution ?? "—"}
                              </div>
                              <div>
                                <span className="text-white/30 block">Category</span>
                                {sig.category_contribution ?? "—"}
                              </div>
                              <div>
                                <span className="text-white/30 block">Lifecycle</span>
                                {sig.lifecycle_contribution ?? "—"}
                              </div>
                            </div>
                            <div className="flex items-center justify-between text-[11px] text-white/30">
                              <span>
                                Confidence:{" "}
                                {sig.confidence !== null
                                  ? formatNumber(sig.confidence, { maximumFractionDigits: 2 })
                                  : "—"}{" "}
                                • rules {sig.forecast_rules_version}
                              </span>
                              <span>{formatRelativeTime(sig.computed_at)}</span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </GlassCard>

                <GlassCard className="p-6">
                  <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08] mb-4">
                    <ShoppingCart className="h-4 w-4 text-teal-400" />
                    <h3 className="text-base font-semibold text-white">Purchase Recommendations</h3>
                  </div>
                  {purchaseRecs.length === 0 ? (
                    <p className="text-sm text-white/40 py-6 text-center">
                      No purchase recommendation has been computed for this product yet.
                    </p>
                  ) : (
                    <div className="space-y-3">
                      {purchaseRecs.map((rec, idx) => (
                        <div
                          key={idx}
                          className="p-4 rounded-xl bg-white/[0.02] border border-white/[0.06] space-y-3"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-sm font-semibold text-white">
                              {rec.trend_name || (rec.trend_driven ? "Trend-driven" : "Baseline")}
                            </span>
                            <StatusBadge label={rec.risk_level} variant={RISK_VARIANT[rec.risk_level]} size="sm" />
                          </div>
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-mono">
                            <div>
                              <span className="text-white/30 block">Recommended Qty</span>
                              <span className="text-white font-bold">{formatNumber(rec.recommended_qty)}</span>
                            </div>
                            <div>
                              <span className="text-white/30 block">Projected Demand</span>
                              <span className="text-white/70">{formatNumber(rec.projected_demand_units)}</span>
                            </div>
                            <div>
                              <span className="text-white/30 block">Safety Stock</span>
                              <span className="text-white/70">{formatNumber(rec.safety_stock_units)}</span>
                            </div>
                            <div>
                              <span className="text-white/30 block">Uplift ×</span>
                              <span className="text-white/70">
                                {formatNumber(rec.demand_uplift_multiplier, { maximumFractionDigits: 2 })}
                              </span>
                            </div>
                          </div>
                          <div className="text-[11px] text-white/30">
                            Computed {formatRelativeTime(rec.computed_at)}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </GlassCard>
              </div>

              {/* Sidebar: mapped trends + inventory */}
              <div className="space-y-6">
                <GlassCard className="p-6">
                  <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08] mb-4">
                    <Sparkles className="h-4 w-4 text-teal-400" />
                    <h3 className="text-base font-semibold text-white">Mapped Market Trends</h3>
                  </div>

                  {trends.length === 0 ? (
                    <p className="text-sm text-white/40 py-6 text-center">No trends mapped to this product yet.</p>
                  ) : (
                    <div className="space-y-3">
                      {trends.map((t) => (
                        <div
                          key={t.trend_id}
                          onClick={() => router.push(`/trends/${t.trend_id}`)}
                          className="p-3.5 rounded-xl bg-white/[0.02] border border-white/[0.06] hover:bg-white/[0.04] cursor-pointer transition-all space-y-2"
                        >
                          <div className="flex justify-between items-start gap-2">
                            <span className="font-semibold text-xs text-white hover:text-teal-300">
                              {t.trend_name}
                            </span>
                            {t.action && (
                              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-teal-500/20 text-teal-300 shrink-0">
                                {t.action}
                              </span>
                            )}
                          </div>
                          <div className="flex justify-between text-xs text-white/50 font-mono">
                            <span>Match: {formatNumber(t.match_score, { maximumFractionDigits: 2 })}</span>
                            <span className="text-emerald-400">
                              {t.opportunity !== null
                                ? `Opportunity: ${formatNumber(t.opportunity, { maximumFractionDigits: 2 })}`
                                : "Opportunity: pending"}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </GlassCard>

                <GlassCard className="p-6">
                  <div className="flex items-center justify-between pb-4 border-b border-white/[0.08] mb-4">
                    <div className="flex items-center gap-2.5">
                      <Boxes className="h-4 w-4 text-teal-400" />
                      <h3 className="text-base font-semibold text-white">Inventory</h3>
                    </div>
                    {!inventoryEditing && (
                      <button
                        onClick={openInventoryEditor}
                        className="text-[11px] font-semibold text-teal-400 hover:text-teal-300"
                      >
                        {inventory ? "Edit" : "Set up"}
                      </button>
                    )}
                  </div>

                  {!inventoryEditing ? (
                    inventory ? (
                      <div className="grid grid-cols-2 gap-3 text-xs font-mono">
                        <div>
                          <span className="text-white/30 block">Current Stock</span>
                          <span className="text-white font-bold">
                            {inventory.current_stock ?? "—"}
                          </span>
                        </div>
                        <div>
                          <span className="text-white/30 block">Avg Weekly Sell-Through</span>
                          <span className="text-white/70">{inventory.avg_weekly_sell_through ?? "—"}</span>
                        </div>
                        <div>
                          <span className="text-white/30 block">Lead Time (days)</span>
                          <span className="text-white/70">{inventory.lead_time_days ?? "—"}</span>
                        </div>
                        <div>
                          <span className="text-white/30 block">Safety Stock (days)</span>
                          <span className="text-white/70">{inventory.safety_stock_days}</span>
                        </div>
                        <div>
                          <span className="text-white/30 block">MOQ</span>
                          <span className="text-white/70">{inventory.moq}</span>
                        </div>
                        <div>
                          <span className="text-white/30 block">Supplier</span>
                          <span className="text-white/70">{inventory.supplier ?? "—"}</span>
                        </div>
                        <div>
                          <span className="text-white/30 block">Unit Cost</span>
                          <span className="text-white/70">{inventory.unit_cost === null ? "—" : formatCurrency(inventory.unit_cost)}</span>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-white/40 py-6 text-center">
                        Inventory is not tracked for this product yet.
                      </p>
                    )
                  ) : (
                    <div className="space-y-3">
                      {(
                        [
                          { key: "current_stock", label: "Current Stock" },
                          { key: "avg_weekly_sell_through", label: "Avg Weekly Sell-Through" },
                          { key: "lead_time_days", label: "Lead Time (days)" },
                          { key: "safety_stock_days", label: "Safety Stock (days)" },
                          { key: "moq", label: "MOQ" },
                          { key: "unit_cost", label: "Unit Cost (what you pay per unit)" },
                        ] as const
                      ).map((field) => (
                        <div key={field.key}>
                          <label className="text-[11px] font-medium text-white/50 mb-1 block">
                            {field.label}
                          </label>
                          <input
                            type="number"
                            value={inventoryForm[field.key]}
                            onChange={(e) =>
                              setInventoryForm((prev) => ({ ...prev, [field.key]: e.target.value }))
                            }
                            className="w-full rounded-lg bg-white/[0.04] border border-white/[0.08] px-2.5 py-1.5 text-xs text-white focus:border-teal-500/50 focus:outline-none"
                          />
                        </div>
                      ))}
                      <div>
                        <label className="text-[11px] font-medium text-white/50 mb-1 block" htmlFor="inventory-supplier">
                          Supplier
                        </label>
                        <input
                          id="inventory-supplier"
                          type="text"
                          maxLength={120}
                          value={inventoryForm.supplier}
                          onChange={(e) => setInventoryForm((prev) => ({ ...prev, supplier: e.target.value }))}
                          placeholder="Who you order this from"
                          className="w-full rounded-lg bg-white/[0.04] border border-white/[0.08] px-2.5 py-1.5 text-xs text-white focus:border-teal-500/50 focus:outline-none"
                        />
                      </div>
                      {inventoryError && (
                        <div className="flex items-center gap-2 text-rose-300 text-xs">
                          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                          <span>{inventoryError}</span>
                        </div>
                      )}
                      <div className="flex justify-end gap-2 pt-1">
                        <button
                          onClick={() => setInventoryEditing(false)}
                          className="px-3 py-1.5 rounded-lg text-xs text-white/60 hover:text-white"
                        >
                          Cancel
                        </button>
                        <button
                          onClick={saveInventory}
                          disabled={savingInventory}
                          className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-40"
                        >
                          {savingInventory && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                          Save
                        </button>
                      </div>
                    </div>
                  )}
                </GlassCard>
              </div>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}

/** The product's category, which trend matching compares; the seller's own label stays under "Your category". */
function CategoryPicker({ token, product, onSaved }: { token: string; product: Product; onSaved: (p: Product) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async (category: string) => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await updateProduct(token, product.id, { category }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the category.");
    } finally {
      setSaving(false);
    }
  };
  return (
    <span className="flex items-center gap-2">
      <select
        aria-label="Category"
        value={product.category ?? ""}
        disabled={saving}
        onChange={(e) => save(e.target.value)}
        className="text-xs font-mono text-teal-400 uppercase tracking-wider bg-white/[0.04] border border-white/[0.1] rounded px-1.5 py-0.5 disabled:opacity-50"
      >
        {!product.category && <option value="">Uncategorized</option>}
        {CATEGORY_OPTIONS.map((c) => (
          <option key={c.value} value={c.value} className="bg-slate-900 normal-case">
            {c.label}
          </option>
        ))}
      </select>
      {saving && <Loader2 className="h-3.5 w-3.5 animate-spin text-white/50" />}
      {error && <span role="alert" className="text-xs text-rose-300">{error}</span>}
    </span>
  );
}

/** When the product went (or goes) on sale: a new product is forecast from how similar products sold after their own launch.
 * Editors change it in place (an empty value clears it); viewers only see it. */
function LaunchDateField({ token, product, onSaved }: { token: string | null; product: Product; onSaved: (p: Product) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!token) {
    return product.launch_date ? <span className="text-xs font-mono text-white/60">Launch {product.launch_date}</span> : null;
  }
  const save = async (value: string) => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await updateProduct(token, product.id, { launch_date: value || null }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the launch date.");
    } finally {
      setSaving(false);
    }
  };
  return (
    <span className="flex items-center gap-1.5 text-xs font-mono text-white/60">
      <span>Launch</span>
      <input
        type="date"
        aria-label="Launch date"
        defaultValue={product.launch_date ?? ""}
        disabled={saving}
        onBlur={(e) => e.target.value !== (product.launch_date ?? "") && save(e.target.value)}
        className="bg-white/[0.04] border border-white/[0.1] rounded px-1.5 py-0.5 text-white/70 disabled:opacity-50"
      />
      {saving && <Loader2 className="h-3.5 w-3.5 animate-spin text-white/50" />}
      {error && <span role="alert" className="text-rose-300">{error}</span>}
    </span>
  );
}

/** The client's own Flipkart listing (its FSN, from Seller Hub): the rank tracker, listing gaps and velocity find it in Flipkart's
 * search results by it. India only. Editors change it in place (an empty value clears it); viewers only see it. */
function FlipkartFsnField({ token, product, onSaved }: { token: string | null; product: Product; onSaved: (p: Product) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const current = product.flipkart_fsn ?? "";
  if (!token) {
    return current ? <span className="text-xs font-mono text-white/60">FSN {current}</span> : null;
  }
  const save = async (value: string) => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await updateProduct(token, product.id, { flipkart_fsn: value.trim() || null }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the Flipkart FSN.");
    } finally {
      setSaving(false);
    }
  };
  return (
    <span className="flex items-center gap-1.5 text-xs font-mono text-white/60">
      <span>FSN</span>
      <input
        type="text"
        aria-label="Flipkart FSN"
        placeholder="Flipkart FSN"
        maxLength={16}
        defaultValue={current}
        disabled={saving}
        onBlur={(e) => e.target.value.trim().toUpperCase() !== current && save(e.target.value)}
        className="w-40 uppercase bg-white/[0.04] border border-white/[0.1] rounded px-1.5 py-0.5 text-white/70 disabled:opacity-50"
      />
      {saving && <Loader2 className="h-3.5 w-3.5 animate-spin text-white/50" />}
      {error && <span role="alert" className="text-rose-300">{error}</span>}
    </span>
  );
}

/** The phrase every market reading searches for this product (Google search history, Amazon, Flipkart and the other sites).
 * Editors correct it in place; viewers only see it. */
function SearchPhraseField({ token, product, onSaved }: { token: string | null; product: Product; onSaved: (p: Product) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const current = product.search_phrase ?? "";
  if (!token) {
    return current ? <p className="text-xs font-mono text-white/60">Searched as &ldquo;{current}&rdquo;</p> : null;
  }
  const save = async (value: string) => {
    setSaving(true);
    setError(null);
    try {
      onSaved(await updateProduct(token, product.id, { search_phrase: value }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the search phrase.");
    } finally {
      setSaving(false);
    }
  };
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-xs font-mono text-white/60">
      <label htmlFor="search-phrase">Searched as</label>
      <input
        id="search-phrase"
        key={current}
        defaultValue={current}
        maxLength={80}
        disabled={saving}
        onBlur={(e) => e.target.value.trim() && e.target.value.trim() !== current && save(e.target.value)}
        className="w-56 bg-white/[0.04] border border-white/[0.1] rounded px-1.5 py-0.5 text-white/70 disabled:opacity-50"
      />
      <span className="text-white/40">how shoppers would search it, e.g. &ldquo;dog bowl&rdquo;</span>
      {saving && <Loader2 className="h-3.5 w-3.5 animate-spin text-white/50" />}
      {error && <span role="alert" className="text-rose-300">{error}</span>}
    </span>
  );
}

const ATTRIBUTE_LABELS: [string, string][] = [
  ["use_case", "Use case"],
  ["material", "Material"],
  ["occasion", "Occasion"],
  ["target_activity", "Activity"],
  ["style_tags", "Style"],
];

/** What attribute extraction worked out from the product's own name and
 * description. These are what trend matching compares against. */
function ProductAttributes({ attributes }: { attributes: Record<string, unknown> | null }) {
  const rows = ATTRIBUTE_LABELS.map(([key, label]) => {
    const value = attributes?.[key];
    return [label, Array.isArray(value) ? value.map(String) : []] as const;
  }).filter(([, values]) => values.length > 0);
  const clientCategory = typeof attributes?.client_category === "string" ? attributes.client_category : null;
  if (rows.length === 0 && !clientCategory) return null;
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 pt-2 text-xs">
      {clientCategory && (
        <>
          <dt className="text-white/40">Your category</dt>
          <dd className="text-white/70">{clientCategory}</dd>
        </>
      )}
      {rows.map(([label, values]) => (
        <React.Fragment key={label}>
          <dt className="text-white/40">{label}</dt>
          <dd className="flex flex-wrap gap-1">
            {values.map((v) => (
              <span key={v} className="px-1.5 py-0.5 rounded bg-white/[0.05] text-white/70">
                {v}
              </span>
            ))}
          </dd>
        </React.Fragment>
      ))}
    </dl>
  );
}
