"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import {
  ApiError,
  getProduct,
  getProductDemandSignal,
  getProductInventory,
  getProductPurchaseRecommendations,
  getProductTrends,
  Product,
  ProductDemandSignal,
  ProductInventory,
  ProductTrend,
  PurchaseRecommendation,
  updateProductInventory,
} from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import {
  actionBadgeClass,
  button,
  card,
  errorText,
  formatAction,
  input,
  label,
  LOW_CONFIDENCE_THRESHOLD,
  riskBadgeClass,
  signalLevelBadgeClass,
  signalLevelLabel,
} from "@/lib/styles";

/** §27.12 Product Detail — attributes extracted by extract_attributes()
 * (§17 step 1) plus every trend currently mapped to this product, with
 * match score and (when a scoring cycle has run) its opportunity/action.
 */
export default function ProductDetailPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const [session, setSessionState] = useState<Session | null>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [trends, setTrends] = useState<ProductTrend[]>([]);
  const [inventory, setInventory] = useState<ProductInventory | null>(null);
  const [recommendations, setRecommendations] = useState<PurchaseRecommendation[]>([]);
  const [demandSignals, setDemandSignals] = useState<ProductDemandSignal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Addendum §42.1 — inventory form, editable independent of the read-only
  // panels above. Empty string, not 0, is the "field left blank" state.
  const [stockInput, setStockInput] = useState("");
  const [sellThroughInput, setSellThroughInput] = useState("");
  const [leadTimeInput, setLeadTimeInput] = useState("");
  const [safetyStockInput, setSafetyStockInput] = useState("14");
  const [moqInput, setMoqInput] = useState("1");
  const [savingInventory, setSavingInventory] = useState(false);
  const [inventoryError, setInventoryError] = useState<string | null>(null);

  function applyInventoryToForm(inv: ProductInventory | null) {
    setStockInput(inv?.current_stock?.toString() ?? "");
    setSellThroughInput(inv?.avg_weekly_sell_through?.toString() ?? "");
    setLeadTimeInput(inv?.lead_time_days?.toString() ?? "");
    setSafetyStockInput((inv?.safety_stock_days ?? 14).toString());
    setMoqInput((inv?.moq ?? 1).toString());
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    Promise.all([getProduct(s.accessToken, params.id), getProductTrends(s.accessToken, params.id)])
      .then(([p, t]) => {
        setProduct(p);
        setTrends(t);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load product"))
      .finally(() => setLoading(false));

    // §42.6 — no inventory row yet is a normal state (404), not a page error.
    getProductInventory(s.accessToken, params.id)
      .then((inv) => {
        setInventory(inv);
        applyInventoryToForm(inv);
      })
      .catch((err) => {
        if (!(err instanceof ApiError && err.status === 404)) {
          setInventoryError(err instanceof Error ? err.message : "Failed to load inventory");
        }
      });
    getProductPurchaseRecommendations(s.accessToken, params.id)
      .then(setRecommendations)
      .catch(() => {});
    // Sprint 12 — same "empty is a normal state, not an error" convention
    // as purchase recommendations above: the weekly job may not have run
    // for this product yet.
    getProductDemandSignal(s.accessToken, params.id)
      .then(setDemandSignals)
      .catch(() => {});
  }, [router, params.id]);

  async function handleSaveInventory(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setInventoryError(null);
    setSavingInventory(true);
    try {
      const updated = await updateProductInventory(session.accessToken, params.id, {
        current_stock: stockInput === "" ? null : Number(stockInput),
        avg_weekly_sell_through: sellThroughInput === "" ? null : Number(sellThroughInput),
        lead_time_days: leadTimeInput === "" ? null : Number(leadTimeInput),
        safety_stock_days: safetyStockInput === "" || Number.isNaN(Number(safetyStockInput)) ? 14 : Number(safetyStockInput),
        moq: moqInput === "" || Number.isNaN(Number(moqInput)) ? 1 : Number(moqInput),
      });
      setInventory(updated);
      const recs = await getProductPurchaseRecommendations(session.accessToken, params.id);
      setRecommendations(recs);
    } catch (err) {
      setInventoryError(err instanceof Error ? err.message : "Failed to save inventory");
    } finally {
      setSavingInventory(false);
    }
  }

  if (!session) return null;
  if (loading) return <main className="mx-auto max-w-2xl px-6 py-16 text-sm text-neutral-500">Loading...</main>;
  if (!product) return <main className="mx-auto max-w-2xl px-6 py-16 text-sm text-red-600">{error ?? "Product not found"}</main>;

  const attributeEntries = Object.entries(product.attributes ?? {}).filter(
    ([key, value]) => key !== "category" && Array.isArray(value) && value.length > 0,
  ) as [string, string[]][];

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <Link href="/catalog" className="text-sm text-neutral-500 hover:underline">
        &lt; Back
      </Link>
      <h1 className="mt-3 text-2xl font-semibold">{product.name}</h1>
      {product.description && <p className="mt-1 text-sm text-neutral-600">{product.description}</p>}

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      <section className={`${card} mt-6`}>
        <h2 className="text-sm font-medium text-neutral-700">Attributes</h2>
        {attributeEntries.length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">No attributes extracted yet.</p>
        ) : (
          <p className="mt-2 text-sm text-neutral-700">
            {attributeEntries.map(([key, value], i) => (
              <span key={key}>
                {i > 0 && ", "}
                {key}[{value.join(",")}]
              </span>
            ))}
          </p>
        )}
      </section>

      <section className={`${card} mt-4`}>
        <h2 className="text-sm font-medium text-neutral-700">Mapped Trends</h2>
        {trends.length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">No trends currently mapped to this product.</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {trends.map((t) => (
              <li key={t.trend_id} className="flex items-center justify-between text-sm">
                <Link href={`/trends/${t.trend_id}`} className="hover:underline">
                  {t.trend_name}
                </Link>
                <div className="flex items-center gap-3 text-neutral-500">
                  <span>Match {t.match_score.toFixed(2)}</span>
                  {t.opportunity !== null && <span>Opp {Math.round(t.opportunity)}</span>}
                  {t.action && <span className={actionBadgeClass(t.action)}>{formatAction(t.action)}</span>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={`${card} mt-4`}>
        <h2 className="text-sm font-medium text-neutral-700">Demand signal</h2>
        <p className="mt-1 text-xs text-neutral-500">
          Sprint 12 — a transparent, versioned score (not a trained forecast yet) blending this product&apos;s
          Opportunity score, category popularity, and market search-volume trends.
        </p>

        {demandSignals.length === 0 ? (
          <p className="mt-4 text-sm text-neutral-500">
            No demand signal computed yet — this runs on the same weekly cycle as the category-popularity rollup.
          </p>
        ) : (
          <ul className="mt-4 space-y-3">
            {demandSignals.map((signal) => (
              <li key={`${signal.product_id}-${signal.trend_id ?? "fallback"}`} className="border-t border-neutral-100 pt-3 first:border-t-0 first:pt-0">
                <div className="flex items-center justify-between text-sm">
                  <span>{signal.trend_name ?? "No active trend mapping"}</span>
                  <div className="flex items-center gap-2 text-neutral-500">
                    <span className="font-medium text-neutral-800">{Math.round(signal.demand_signal)}</span>
                    <span className={signalLevelBadgeClass(signal.signal_level)}>{signalLevelLabel(signal.signal_level)}</span>
                  </div>
                </div>
                {/* Evidence breakdown — never a bare number (BR-017). */}
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-500">
                  {signal.opportunity_contribution !== null && <span>Opportunity {Math.round(signal.opportunity_contribution)}</span>}
                  {signal.search_volume_contribution !== null && <span>Search volume {Math.round(signal.search_volume_contribution)}</span>}
                  {signal.category_contribution !== null && <span>Category {Math.round(signal.category_contribution)}</span>}
                  {signal.lifecycle_contribution !== null && <span>Lifecycle {Math.round(signal.lifecycle_contribution)}</span>}
                </div>
                {signal.confidence !== null && signal.confidence < LOW_CONFIDENCE_THRESHOLD && (
                  <p className="mt-1 text-xs font-medium text-amber-700">Low confidence — limited evidence</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={`${card} mt-4`}>
        <h2 className="text-sm font-medium text-neutral-700">Inventory &amp; purchase recommendation</h2>
        <p className="mt-1 text-xs text-neutral-500">
          Addendum §42 — add stock and sell-through data to get a recommended purchase quantity for this product.
        </p>

        <form onSubmit={handleSaveInventory} className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
          <div>
            <label className={label} htmlFor="current_stock">
              Current stock
            </label>
            <input id="current_stock" type="number" min="0" className={input} value={stockInput} onChange={(e) => setStockInput(e.target.value)} />
          </div>
          <div>
            <label className={label} htmlFor="avg_weekly_sell_through">
              Avg weekly sell-through
            </label>
            <input
              id="avg_weekly_sell_through"
              type="number"
              min="0"
              className={input}
              value={sellThroughInput}
              onChange={(e) => setSellThroughInput(e.target.value)}
            />
          </div>
          <div>
            <label className={label} htmlFor="lead_time_days">
              Supplier lead time (days)
            </label>
            <input id="lead_time_days" type="number" min="0" className={input} value={leadTimeInput} onChange={(e) => setLeadTimeInput(e.target.value)} />
          </div>
          <div>
            <label className={label} htmlFor="safety_stock_days">
              Safety stock (days)
            </label>
            <input
              id="safety_stock_days"
              type="number"
              min="0"
              className={input}
              value={safetyStockInput}
              onChange={(e) => setSafetyStockInput(e.target.value)}
            />
          </div>
          <div>
            <label className={label} htmlFor="moq">
              MOQ
            </label>
            <input id="moq" type="number" min="0" className={input} value={moqInput} onChange={(e) => setMoqInput(e.target.value)} />
          </div>
          <div className="flex items-end">
            <button type="submit" disabled={savingInventory} className={button}>
              {savingInventory ? "Saving..." : inventory ? "Save" : "Add inventory data"}
            </button>
          </div>
        </form>
        {inventoryError && <p className={`${errorText} mt-2`}>{inventoryError}</p>}

        {!inventory ? (
          <p className="mt-4 text-sm text-neutral-500">
            Add inventory data above to enable purchase recommendations for this product.
          </p>
        ) : recommendations.length === 0 ? (
          <p className="mt-4 text-sm text-neutral-500">
            No purchase recommendation computed yet — this runs on the same 2h cycle as trend scoring.
          </p>
        ) : (
          <ul className="mt-4 space-y-2">
            {recommendations.map((rec) => (
              <li key={`${rec.product_id}-${rec.trend_id ?? "routine"}`} className="flex items-center justify-between text-sm">
                <span>{rec.trend_id ? rec.trend_name ?? "Trend-driven" : "Routine reorder"}</span>
                <div className="flex items-center gap-3 text-neutral-500">
                  <span>Recommend {rec.recommended_qty} units</span>
                  <span className={riskBadgeClass(rec.risk_level)}>{rec.risk_level}</span>
                  {!rec.trend_driven && rec.trend_id === null && (
                    <span className="text-xs text-neutral-400">no trend attribution</span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
