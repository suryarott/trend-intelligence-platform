"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { AnalysisPanel } from "@/components/AnalysisPanel";
import { AppShell } from "@/components/AppShell";
import { DataTable, Column } from "@/components/DataTable";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ProductImage, categoryLabel } from "@/components/ProductImage";
import { ProductImport } from "@/components/ProductImport";
import { AlertCircle, ImagePlus, LayoutGrid, List, Loader2, Package, Plus, Search, Trash2, X } from "lucide-react";
import { ApiError, Product, deleteCatalog, deleteProduct, listProducts, startEnrichmentBatch } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { formatCurrency } from "@/lib/utils";

function statusVariant(status: string): "emerald" | "neutral" | "amber" | "rose" {
  const s = (status || "").toLowerCase();
  if (s === "active") return "emerald";
  if (s === "draft" || s === "pending") return "amber";
  if (s === "archived" || s === "inactive" || s === "failed") return "rose";
  return "neutral";
}

/** The attribute chips worth showing on a card: what attribute extraction
 * found (apps/api llm.extract_attributes) — use case, material, style. */
function attributeChips(p: Product): string[] {
  const a = (p.attributes ?? {}) as Record<string, unknown>;
  const pick = (k: string) => (Array.isArray(a[k]) ? (a[k] as unknown[]).map(String) : []);
  const chips = [...pick("use_case"), ...pick("material"), ...pick("style_tags")];
  return (chips.length ? chips : p.tags ?? []).slice(0, 4);
}

function clientCategory(p: Product): string | null {
  const value = (p.attributes as Record<string, unknown> | null)?.client_category;
  return typeof value === "string" ? value : null;
}

export default function CatalogPage() {
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [products, setProducts] = useState<Product[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<string | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchNote, setBatchNote] = useState<string | null>(null);
  // What the client asked to delete, waiting for them to confirm: one product, or the whole catalog.
  const [pending, setPending] = useState<{ kind: "one"; product: Product } | { kind: "all" } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const canEdit = EDITOR_ROLES.includes(session?.role ?? "");

  async function findPictures() {
    if (!session) return;
    setBatchBusy(true);
    setBatchNote(null);
    try {
      const started = await startEnrichmentBatch(session.accessToken, 10);
      setBatchNote(
        started.length
          ? `Looking up ${started.length} product${started.length === 1 ? "" : "s"} on Google Shopping. Open each one in a minute to confirm its match.`
          : "Every product without a picture already has a lookup. Open a product to see its matches.",
      );
    } catch (err) {
      setBatchNote(err instanceof ApiError ? err.message : "Couldn't start the lookups.");
    } finally {
      setBatchBusy(false);
    }
  }

  const fetchProducts = useCallback(async () => {
    if (!session) return;
    setError(null);
    try {
      setProducts(await listProducts(session.accessToken));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load product catalog.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (ready && session) fetchProducts();
  }, [ready, session, fetchProducts]);

  const all = useMemo(() => products ?? [], [products]);

  const askOne = useCallback((product: Product) => { setDeleteError(null); setPending({ kind: "one", product }); }, []);
  const confirmDelete = async () => {
    if (!session || !pending) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      if (pending.kind === "one") await deleteProduct(session.accessToken, pending.product.id);
      else await deleteCatalog(session.accessToken);
      setPending(null);
      await fetchProducts();
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Could not delete. Nothing was changed; try again.");
    } finally {
      setDeleting(false);
    }
  };
  const categories = useMemo(() => {
    const counts = new Map<string, number>();
    for (const p of all) counts.set(p.category ?? "", (counts.get(p.category ?? "") ?? 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [all]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return all.filter(
      (p) =>
        (category === null || (p.category ?? "") === category) &&
        (!q ||
          [p.name, p.sku ?? "", p.category ?? "", clientCategory(p) ?? "", ...(p.tags ?? [])]
            .join(" ")
            .toLowerCase()
            .includes(q)),
    );
  }, [all, query, category]);
  const emptyText = all.length ? "No products match." : "No products yet. Click Add products above.";

  const columns: Column<Product>[] = [
    {
      key: "name",
      header: "Product",
      sortable: true,
      render: (p) => (
        <div className="flex items-center gap-3">
          <ProductImage
            src={p.image_url}
            category={p.category}
            alt={p.name}
            className="h-10 w-10 rounded-lg shrink-0"
            iconClassName="h-5 w-5"
          />
          <div>
            <span className="font-semibold text-white">{p.name}</span>
            {p.description && <div className="text-[11px] text-white/40 line-clamp-1 max-w-xs">{p.description}</div>}
          </div>
        </div>
      ),
    },
    {
      key: "sku",
      header: "SKU",
      sortable: true,
      render: (p) => <span className="font-mono text-xs text-white/70">{p.sku || "—"}</span>,
    },
    {
      key: "price",
      header: "Price",
      sortable: true,
      render: (p) => <span className="font-mono text-xs text-white/70">{formatCurrency(p.price)}</span>,
    },
    {
      key: "category",
      header: "Category",
      sortable: true,
      render: (p) => (
        <span className="text-xs text-white/70">
          {categoryLabel(p.category)}
          {clientCategory(p) && <span className="text-white/40"> · {clientCategory(p)}</span>}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      sortable: true,
      render: (p) => <StatusBadge label={p.status} variant={statusVariant(p.status)} size="sm" />,
    },
    ...(canEdit ? [{ key: "actions", header: "", render: (p: Product) => <DeleteButton product={p} onAsk={askOne} /> }] : []),
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Package className="h-3.5 w-3.5" />
              <span>YOUR CATALOG</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Product Catalog</h1>
            <p className="text-xs text-white/50">
              {all.length} product{all.length === 1 ? "" : "s"} · trends are matched against these to find your
              opportunities.
            </p>
          </div>

          <div className="flex items-center gap-3">
            <div className="flex items-center rounded-xl bg-white/[0.04] border border-white/[0.08] p-1">
              <button
                aria-label="Card view"
                onClick={() => setViewMode("grid")}
                className={`p-1.5 rounded-lg ${viewMode === "grid" ? "bg-white/[0.1] text-white" : "text-white/40 hover:text-white"}`}
              >
                <LayoutGrid className="h-4 w-4" />
              </button>
              <button
                aria-label="List view"
                onClick={() => setViewMode("list")}
                className={`p-1.5 rounded-lg ${viewMode === "list" ? "bg-white/[0.1] text-white" : "text-white/40 hover:text-white"}`}
              >
                <List className="h-4 w-4" />
              </button>
            </div>
            {canEdit && all.length > 0 && (
              <button
                onClick={() => { setDeleteError(null); setPending({ kind: "all" }); }}
                className="flex items-center gap-2 px-4 py-2 rounded-xl border border-rose-400/30 text-rose-300 text-xs font-medium hover:bg-rose-500/10"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Delete catalog</span>
              </button>
            )}
            {all.some((p) => !p.image_url) && (
              <button
                onClick={findPictures}
                disabled={batchBusy}
                title="Search Google Shopping for products without a picture; you confirm each match"
                className="flex items-center gap-2 px-4 py-2 rounded-xl border border-amber-400/30 text-amber-300 text-xs font-medium hover:bg-amber-500/10 disabled:opacity-50"
              >
                {batchBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ImagePlus className="h-3.5 w-3.5" />}
                <span>Find pictures &amp; specs</span>
              </button>
            )}
            <button
              onClick={() => setAddOpen(true)}
              className="flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-400 text-slate-950 text-xs font-bold hover:bg-teal-300"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Add products</span>
            </button>
          </div>
        </div>

        {batchNote && (
          <div className="rounded-xl border border-amber-500/20 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">{batchNote}</div>
        )}

        {session && !loading && !error && all.length > 0 && (
          <AnalysisPanel token={session.accessToken} role={session.role} productCount={all.length} />
        )}

        {error && !loading && (
          <GlassCard className="p-6 flex items-center justify-between gap-4">
            <div className="flex items-center gap-3 text-rose-300 text-sm">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
            <button
              onClick={fetchProducts}
              className="px-3 py-1.5 rounded-lg bg-white/[0.06] hover:bg-white/[0.1] text-xs font-semibold text-white border border-white/[0.1]"
            >
              Retry
            </button>
          </GlassCard>
        )}

        {loading && (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="h-64 rounded-2xl bg-white/[0.04] animate-pulse" />
            ))}
          </div>
        )}

        {!loading && !error && all.length === 0 && (
          <GlassCard className="p-6 space-y-4">
            <div>
              <h3 className="text-base font-semibold text-white">Add your first products</h3>
              <p className="text-xs text-white/50">
                Nothing shows on your dashboard until trends can be matched to products you sell.
              </p>
            </div>
            {session && <ProductImport token={session.accessToken} onChange={fetchProducts} />}
          </GlassCard>
        )}

        {!loading && !error && all.length > 0 && (
          <>
            <div className="flex flex-col lg:flex-row lg:items-center gap-3">
              <div className="relative lg:w-72">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-white/30" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search name, SKU, category…"
                  className="w-full rounded-xl bg-white/[0.03] border border-white/[0.08] pl-9 pr-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50"
                />
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => setCategory(null)}
                  className={`rounded-full px-3 py-1 text-xs border ${
                    category === null ? "bg-teal-500/15 border-teal-500/40 text-teal-300" : "border-white/[0.08] text-white/60 hover:text-white"
                  }`}
                >
                  All · {all.length}
                </button>
                {categories.map(([cat, count]) => (
                  <button
                    key={cat || "none"}
                    onClick={() => setCategory(cat)}
                    className={`rounded-full px-3 py-1 text-xs border ${
                      category === cat ? "bg-teal-500/15 border-teal-500/40 text-teal-300" : "border-white/[0.08] text-white/60 hover:text-white"
                    }`}
                  >
                    {categoryLabel(cat || null)} · {count}
                  </button>
                ))}
              </div>
            </div>

            {viewMode === "list" ? (
              <DataTable
                columns={columns}
                data={visible}
                emptyMessage={emptyText}
                onRowClick={(p) => router.push(`/products/${p.id}`)}
              />
            ) : visible.length === 0 ? (
              <GlassCard className="p-12 text-center text-white/40 text-sm">{emptyText}</GlassCard>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">
                {visible.map((p) => (
                  <GlassCard
                    key={p.id}
                    hoverEffect
                    onClick={() => router.push(`/products/${p.id}`)}
                    className="overflow-hidden flex flex-col cursor-pointer"
                  >
                    <div className="relative">
                      <ProductImage src={p.image_url} category={p.category} alt={p.name} className="h-36 w-full" />
                      {canEdit && <div className="absolute right-2 top-2"><DeleteButton product={p} onAsk={askOne} /></div>}
                    </div>
                    <div className="p-4 space-y-2 flex-1 flex flex-col">
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="font-semibold text-white text-sm leading-snug line-clamp-2">{p.name}</h3>
                        {p.status !== "active" && <StatusBadge label={p.status} variant={statusVariant(p.status)} size="sm" />}
                      </div>
                      <p className="font-mono text-[11px] text-white/50">
                        {p.sku ? `SKU ${p.sku}` : "No SKU"}
                        {p.price != null && <span className="text-white/70"> · {formatCurrency(p.price)}</span>}
                      </p>
                      <p className="text-[11px] text-teal-300/80">
                        {categoryLabel(p.category)}
                        {clientCategory(p) && <span className="text-white/40"> · {clientCategory(p)}</span>}
                      </p>
                      <div className="flex flex-wrap gap-1 pt-1 mt-auto">
                        {attributeChips(p).map((chip) => (
                          <span key={chip} className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.05] text-white/60">
                            {chip}
                          </span>
                        ))}
                      </div>
                    </div>
                  </GlassCard>
                ))}
              </div>
            )}
          </>
        )}

        {addOpen && session && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md">
            <div className="w-full max-w-4xl rounded-2xl bg-surface-raised border border-white/[0.12] p-6 space-y-5 shadow-2xl">
              <div className="flex items-center justify-between pb-3 border-b border-white/[0.08]">
                <h3 className="font-bold text-white text-base">Add products</h3>
                <button onClick={() => setAddOpen(false)} aria-label="Close" className="rounded-lg p-1 text-white/40 hover:text-white">
                  <X className="h-4 w-4" />
                </button>
              </div>
              <ProductImport token={session.accessToken} onChange={fetchProducts} />
            </div>
          </div>
        )}
      </div>
      <ConfirmDialog
        open={pending !== null}
        busy={deleting}
        error={deleteError}
        title={pending?.kind === "all" ? (all.length === 1 ? "Delete the 1 product in your catalog?" : `Delete all ${all.length} products?`) : `Delete “${pending?.kind === "one" ? pending.product.name : ""}”?`}
        message={pending?.kind === "all"
          ? <>Every product in your catalog will be deleted and <strong>no longer tracked</strong>: no trends, prices, forecasts, buy-list lines or alerts for them. Your market ideas and uploaded sales rows are kept. This cannot be undone.</>
          : <>This product will be deleted and <strong>no longer tracked</strong>: its trend matches, price checks, forecast, buy-list line and alerts go with it. Uploaded sales rows are kept. This cannot be undone.</>}
        confirmLabel={pending?.kind === "all" ? "Delete catalog" : "Delete product"}
        typeToConfirm={pending?.kind === "all" ? "delete" : undefined}
        onConfirm={confirmDelete}
        onCancel={() => setPending(null)}
      />
    </AppShell>
  );
}

const EDITOR_ROLES = ["client_admin", "client_manager"];

function DeleteButton({ product, onAsk }: { product: Product; onAsk: (p: Product) => void }) {
  return (
    <button
      type="button"
      aria-label={`Delete ${product.name}`}
      title="Delete this product"
      onClick={(e) => { e.stopPropagation(); onAsk(product); }}
      className="rounded-lg bg-black/60 p-1.5 text-white/60 hover:bg-rose-500/20 hover:text-rose-200"
    >
      <Trash2 className="h-3.5 w-3.5" />
    </button>
  );
}
