"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { getProduct, getProductTrends, Product, ProductTrend } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { actionBadgeClass, card, formatAction } from "@/lib/styles";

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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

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
  }, [router, params.id]);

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
    </main>
  );
}
