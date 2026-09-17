"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { createProduct, deleteProduct, getProductInventory, listProducts, Product, ProductInventory, updateProduct } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card, errorText, input, label } from "@/lib/styles";

/** §9/§10 Catalog Management — manual CRUD on top of whatever CSV
 * upload/Shopify sync populated. Category/tags come from
 * extract_attributes() when a description is present; a product added
 * without one just has no category/tags yet, not an error. */
export default function CatalogManagementPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [products, setProducts] = useState<Product[]>([]);
  // Addendum §42.5 — "Stock" / "Weeks of cover" per row. Keyed by product
  // id; a product with no inventory row simply has no entry (not an
  // error — §42.6 graceful degradation).
  const [inventoryByProduct, setInventoryByProduct] = useState<Record<string, ProductInventory>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [adding, setAdding] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");

  async function refresh(token: string) {
    const rows = await listProducts(token);
    setProducts(rows);
    const entries = await Promise.all(
      rows.map(async (p) => {
        try {
          return [p.id, await getProductInventory(token, p.id)] as const;
        } catch {
          return null;
        }
      }),
    );
    setInventoryByProduct(Object.fromEntries(entries.filter((e): e is readonly [string, ProductInventory] => e !== null)));
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load products"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setError(null);
    setAdding(true);
    try {
      await createProduct(session.accessToken, { name, description: description || undefined });
      setName("");
      setDescription("");
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add product");
    } finally {
      setAdding(false);
    }
  }

  function startEdit(product: Product) {
    setEditingId(product.id);
    setEditName(product.name);
    setEditDescription(product.description ?? "");
  }

  async function saveEdit(productId: string) {
    if (!session) return;
    setError(null);
    try {
      await updateProduct(session.accessToken, productId, { name: editName, description: editDescription });
      setEditingId(null);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save product");
    }
  }

  async function handleDelete(productId: string) {
    if (!session) return;
    setError(null);
    try {
      await deleteProduct(session.accessToken, productId);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete product");
    }
  }

  if (loading) {
    return <main className="mx-auto max-w-3xl px-6 py-16 text-sm text-neutral-500">Loading...</main>;
  }

  return (
    <main className="mx-auto max-w-3xl px-6 py-16">
      <h1 className="text-2xl font-semibold">Catalog management</h1>
      <p className="mt-1 text-sm text-neutral-500">
        {products.length} product{products.length === 1 ? "" : "s"} in this organization's catalog.
      </p>

      <form onSubmit={handleAdd} className={`${card} mt-6 space-y-3`}>
        <p className="text-sm font-medium">Add a product manually</p>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className={label} htmlFor="name">
              Name
            </label>
            <input
              id="name"
              type="text"
              required
              className={input}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div>
            <label className={label} htmlFor="description">
              Description
            </label>
            <input
              id="description"
              type="text"
              className={input}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
        </div>
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={adding} className={button}>
          {adding ? "Adding..." : "Add product"}
        </button>
      </form>

      <div className="mt-6 space-y-3">
        {products.map((product) => (
          <div key={product.id} className={card}>
            {editingId === product.id ? (
              <div className="space-y-3">
                <input
                  className={input}
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                />
                <input
                  className={input}
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                />
                <div className="flex gap-2">
                  <button className={button} onClick={() => saveEdit(product.id)}>
                    Save
                  </button>
                  <button className={buttonSecondary} onClick={() => setEditingId(null)}>
                    Cancel
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-medium">{product.name}</span>
                    {product.category && (
                      <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs text-neutral-600">
                        {product.category}
                      </span>
                    )}
                    <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs text-neutral-500">
                      {product.source}
                    </span>
                  </div>
                  {product.description && (
                    <p className="mt-1 text-sm text-neutral-600">{product.description}</p>
                  )}
                  {product.tags && product.tags.length > 0 && (
                    <p className="mt-1 text-xs text-neutral-400">tags: {product.tags.join(", ")}</p>
                  )}
                  {(() => {
                    const inv = inventoryByProduct[product.id];
                    if (!inv || inv.current_stock === null || inv.avg_weekly_sell_through === null) return null;
                    const weeksOfCover = inv.avg_weekly_sell_through > 0 ? inv.current_stock / inv.avg_weekly_sell_through : null;
                    return (
                      <p className="mt-1 text-xs text-neutral-500">
                        Stock: {inv.current_stock}
                        {weeksOfCover !== null && <> · Weeks of cover: {weeksOfCover.toFixed(1)}</>}
                      </p>
                    );
                  })()}
                </div>
                <div className="flex shrink-0 gap-2">
                  <Link href={`/products/${product.id}`} className={buttonSecondary}>
                    View
                  </Link>
                  <button className={buttonSecondary} onClick={() => startEdit(product)}>
                    Edit
                  </button>
                  <button
                    className={`${buttonSecondary} text-red-600`}
                    onClick={() => handleDelete(product.id)}
                  >
                    Delete
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
        {products.length === 0 && (
          <p className="text-sm text-neutral-500">
            No products yet — add one above or upload a CSV from Catalog Upload.
          </p>
        )}
      </div>
    </main>
  );
}
