"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { DataTable, Column } from "@/components/DataTable";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  Package,
  Plus,
  Upload,
  LayoutGrid,
  List,
  Tag,
  X,
  FileSpreadsheet,
  Loader2,
  AlertCircle,
  CheckCircle2,
} from "lucide-react";
import {
  ApiError,
  CatalogUpload,
  Product,
  createProduct,
  getCatalogUpload,
  listProducts,
  uploadCatalog,
} from "@/lib/api";
import { useRequireSession } from "@/lib/session";

function statusVariant(status: string): "emerald" | "neutral" | "amber" | "rose" {
  const s = (status || "").toLowerCase();
  if (s === "active") return "emerald";
  if (s === "draft" || s === "pending") return "amber";
  if (s === "archived" || s === "inactive" || s === "failed") return "rose";
  return "neutral";
}

export default function CatalogPage() {
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [viewMode, setViewMode] = useState<"grid" | "list">("list");
  const [products, setProducts] = useState<Product[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // --- CSV import modal state ---------------------------------------------
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadResult, setUploadResult] = useState<CatalogUpload | null>(null);
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // --- create product modal state -----------------------------------------
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const fetchProducts = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listProducts(session.accessToken);
      setProducts(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load product catalog.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!ready || !session) return;
    fetchProducts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, session]);

  // Poll an in-flight catalog upload until it settles.
  useEffect(() => {
    if (!session || !uploadResult) return;
    if (uploadResult.status !== "pending" && uploadResult.status !== "processing") {
      if (uploadResult.status === "completed") {
        fetchProducts();
      }
      return;
    }
    pollTimer.current = setTimeout(async () => {
      try {
        const next = await getCatalogUpload(session.accessToken, uploadResult.id);
        setUploadResult(next);
      } catch (err) {
        setUploadError(err instanceof ApiError ? err.message : "Failed to check upload status.");
      }
    }, 1500);
    return () => {
      if (pollTimer.current) clearTimeout(pollTimer.current);
    };
  }, [session, uploadResult, fetchProducts]);

  const closeUploadModal = () => {
    if (pollTimer.current) clearTimeout(pollTimer.current);
    setUploadModalOpen(false);
    setSelectedFile(null);
    setUploadResult(null);
    setUploadError(null);
    setUploading(false);
    setDragOver(false);
  };

  const startUpload = async (file: File) => {
    if (!session) return;
    setUploading(true);
    setUploadError(null);
    try {
      const result = await uploadCatalog(session.accessToken, file);
      setUploadResult(result);
    } catch (err) {
      setUploadError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  };

  const handleCreateProduct = async () => {
    if (!session || !newName.trim()) return;
    setCreating(true);
    setCreateError(null);
    try {
      const created = await createProduct(session.accessToken, {
        name: newName.trim(),
        description: newDescription.trim() || undefined,
      });
      setProducts((prev) => (prev ? [created, ...prev] : [created]));
      setCreateModalOpen(false);
      setNewName("");
      setNewDescription("");
    } catch (err) {
      setCreateError(err instanceof ApiError ? err.message : "Failed to create product.");
    } finally {
      setCreating(false);
    }
  };

  const columns: Column<Product>[] = [
    {
      key: "name",
      header: "Product Name",
      sortable: true,
      render: (p) => (
        <div className="flex items-center gap-3">
          <div className="h-9 w-9 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center justify-center text-teal-400">
            <Package className="h-4 w-4" />
          </div>
          <div>
            <span className="font-semibold text-white group-hover:text-teal-300 transition-colors">
              {p.name}
            </span>
            {p.description && (
              <div className="text-[11px] text-white/40 line-clamp-1 max-w-xs">{p.description}</div>
            )}
          </div>
        </div>
      ),
    },
    {
      key: "category",
      header: "Category",
      sortable: true,
      render: (p) => <span className="text-xs text-white/70">{p.category || "Unassigned"}</span>,
    },
    {
      key: "source",
      header: "Source",
      sortable: true,
      render: (p) => <span className="text-xs font-mono text-white/50">{p.source}</span>,
    },
    {
      key: "status",
      header: "Status",
      sortable: true,
      render: (p) => <StatusBadge label={p.status} variant={statusVariant(p.status)} size="sm" />,
    },
    {
      key: "tags",
      header: "Tags",
      render: (p) => (
        <div className="flex flex-wrap gap-1">
          {(p.tags || []).slice(0, 3).map((t, idx) => (
            <span
              key={idx}
              className="text-[10px] font-mono px-2 py-0.5 rounded bg-white/[0.04] text-white/60"
            >
              {t}
            </span>
          ))}
          {(!p.tags || p.tags.length === 0) && <span className="text-xs text-white/30">—</span>}
        </div>
      ),
    },
  ];

  const products_ = products ?? [];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Package className="h-3.5 w-3.5" />
              <span>ORGANIZATION INVENTORY</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Product Catalog
            </h1>
            <p className="text-xs text-white/50">
              Manage your brand SKUs to correlate them against trending consumer search queries.
            </p>
          </div>

          <div className="flex items-center gap-3">
            {/* View Mode Switcher */}
            <div className="flex items-center rounded-xl bg-white/[0.04] border border-white/[0.08] p-1">
              <button
                onClick={() => setViewMode("list")}
                className={`p-1.5 rounded-lg transition-colors ${
                  viewMode === "list" ? "bg-white/[0.1] text-white" : "text-white/40 hover:text-white"
                }`}
              >
                <List className="h-4 w-4" />
              </button>
              <button
                onClick={() => setViewMode("grid")}
                className={`p-1.5 rounded-lg transition-colors ${
                  viewMode === "grid" ? "bg-white/[0.1] text-white" : "text-white/40 hover:text-white"
                }`}
              >
                <LayoutGrid className="h-4 w-4" />
              </button>
            </div>

            <button
              onClick={() => setCreateModalOpen(true)}
              className="flex items-center gap-2 px-3.5 py-2 rounded-xl bg-white/[0.04] border border-white/[0.1] text-white text-xs font-medium hover:bg-white/[0.08] transition-all cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5 text-teal-400" />
              <span>New Product</span>
            </button>

            <button
              onClick={() => setUploadModalOpen(true)}
              className="flex items-center gap-2 px-3.5 py-2 rounded-xl bg-white/[0.04] border border-white/[0.1] text-white text-xs font-medium hover:bg-white/[0.08] transition-all cursor-pointer"
            >
              <Upload className="h-3.5 w-3.5 text-teal-400" />
              <span>Import CSV</span>
            </button>
          </div>
        </div>

        {/* Error state */}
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

        {/* Loading skeleton */}
        {loading && (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {Array.from({ length: 6 }).map((_, i) => (
              <GlassCard key={i} className="p-6 h-36 animate-pulse">
                <div className="h-4 w-2/3 bg-white/[0.06] rounded mb-3" />
                <div className="h-3 w-1/2 bg-white/[0.04] rounded mb-6" />
                <div className="h-3 w-full bg-white/[0.03] rounded" />
              </GlassCard>
            ))}
          </div>
        )}

        {/* Content Views */}
        {!loading && !error && (
          <>
            {viewMode === "list" ? (
              <DataTable
                columns={columns}
                data={products_}
                searchPlaceholder="Search catalog by name, category, or tag..."
                searchKey={(p) =>
                  [p.name, p.category ?? "", ...(p.tags ?? [])].join(" ")
                }
                emptyMessage="No products yet. Add one or import a CSV to get started."
                onRowClick={(p) => router.push(`/products/${p.id}`)}
              />
            ) : products_.length === 0 ? (
              <GlassCard className="p-12 text-center text-white/40 text-sm">
                No products yet. Add one or import a CSV to get started.
              </GlassCard>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {products_.map((p) => (
                  <GlassCard
                    key={p.id}
                    hoverEffect
                    onClick={() => router.push(`/products/${p.id}`)}
                    className="p-6 flex flex-col justify-between space-y-4"
                  >
                    <div className="space-y-3">
                      <div className="flex items-start justify-between">
                        <div className="h-12 w-12 rounded-2xl bg-white/[0.04] border border-white/[0.08] flex items-center justify-center text-teal-400">
                          <Package className="h-6 w-6" />
                        </div>
                        <StatusBadge label={p.status} variant={statusVariant(p.status)} />
                      </div>
                      <div>
                        <h3 className="font-bold text-white text-base hover:text-teal-300 transition-colors">
                          {p.name}
                        </h3>
                        <p className="text-xs text-white/40 mt-0.5">{p.category || "Unassigned"}</p>
                      </div>
                    </div>

                    <div className="pt-3 border-t border-white/[0.06] flex items-center justify-between text-xs">
                      <div className="flex items-center gap-1.5 text-white/40">
                        <Tag className="h-3 w-3" />
                        <span>{(p.tags || []).length} tags</span>
                      </div>
                      <span className="font-mono text-white/40">{p.source}</span>
                    </div>
                  </GlassCard>
                ))}
              </div>
            )}
          </>
        )}

        {/* Create Product Modal */}
        {createModalOpen && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md">
            <div className="w-full max-w-md rounded-2xl bg-[#0d1117] border border-white/[0.12] p-6 space-y-5 shadow-2xl">
              <div className="flex items-center justify-between pb-3 border-b border-white/[0.08]">
                <div className="flex items-center gap-2.5">
                  <Plus className="h-5 w-5 text-teal-400" />
                  <h3 className="font-bold text-white text-base">New Product</h3>
                </div>
                <button
                  onClick={() => setCreateModalOpen(false)}
                  className="rounded-lg p-1 text-white/40 hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-white/60 mb-1 block">Name</label>
                  <input
                    type="text"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder="Product name"
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:border-teal-500/50 focus:outline-none focus:ring-1 focus:ring-teal-500/30"
                  />
                </div>
                <div>
                  <label className="text-xs font-medium text-white/60 mb-1 block">Description (optional)</label>
                  <textarea
                    value={newDescription}
                    onChange={(e) => setNewDescription(e.target.value)}
                    placeholder="Short description"
                    rows={3}
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:border-teal-500/50 focus:outline-none focus:ring-1 focus:ring-teal-500/30 resize-none"
                  />
                </div>
                {createError && (
                  <div className="flex items-center gap-2 text-rose-300 text-xs">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span>{createError}</span>
                  </div>
                )}
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  onClick={() => setCreateModalOpen(false)}
                  className="px-4 py-2 rounded-xl text-xs text-white/60 hover:text-white"
                >
                  Cancel
                </button>
                <button
                  onClick={handleCreateProduct}
                  disabled={!newName.trim() || creating}
                  className="flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  {creating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Create
                </button>
              </div>
            </div>
          </div>
        )}

        {/* CSV Upload Modal */}
        {uploadModalOpen && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md">
            <div className="w-full max-w-lg rounded-2xl bg-[#0d1117] border border-white/[0.12] p-6 space-y-6 shadow-2xl">
              <div className="flex items-center justify-between pb-3 border-b border-white/[0.08]">
                <div className="flex items-center gap-2.5">
                  <FileSpreadsheet className="h-5 w-5 text-teal-400" />
                  <h3 className="font-bold text-white text-base">Import Product Catalog CSV</h3>
                </div>
                <button onClick={closeUploadModal} className="rounded-lg p-1 text-white/40 hover:text-white">
                  <X className="h-4 w-4" />
                </button>
              </div>

              {!uploadResult ? (
                <>
                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragOver(true);
                    }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={(e) => {
                      e.preventDefault();
                      setDragOver(false);
                      const file = e.dataTransfer.files?.[0];
                      if (file) setSelectedFile(file);
                    }}
                    className={`border-2 border-dashed rounded-2xl p-8 text-center space-y-3 transition-colors ${
                      dragOver ? "border-teal-400 bg-teal-500/10" : "border-white/[0.15] bg-white/[0.02]"
                    }`}
                  >
                    <Upload className="h-8 w-8 mx-auto text-teal-400" />
                    <div>
                      <p className="text-sm font-medium text-white">
                        {selectedFile ? selectedFile.name : "Drag & drop your CSV file here"}
                      </p>
                      <p className="text-xs text-white/40 mt-1">Columns: name, description, category</p>
                    </div>
                    <input
                      type="file"
                      accept=".csv"
                      className="hidden"
                      id="csv-upload"
                      onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                    />
                    <label
                      htmlFor="csv-upload"
                      className="inline-block px-4 py-2 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] text-xs font-semibold text-white border border-white/[0.1] cursor-pointer"
                    >
                      Browse Files
                    </label>
                  </div>

                  {uploadError && (
                    <div className="flex items-center gap-2 text-rose-300 text-xs">
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      <span>{uploadError}</span>
                    </div>
                  )}

                  <div className="flex justify-end gap-2 pt-2">
                    <button
                      onClick={closeUploadModal}
                      className="px-4 py-2 rounded-xl text-xs text-white/60 hover:text-white"
                    >
                      Cancel
                    </button>
                    <button
                      onClick={() => selectedFile && startUpload(selectedFile)}
                      disabled={!selectedFile || uploading}
                      className="flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      {uploading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      Start Ingestion
                    </button>
                  </div>
                </>
              ) : (
                <div className="space-y-4">
                  <div className="flex items-center gap-3">
                    {uploadResult.status === "completed" && <CheckCircle2 className="h-5 w-5 text-emerald-400" />}
                    {uploadResult.status === "failed" && <AlertCircle className="h-5 w-5 text-rose-400" />}
                    {(uploadResult.status === "pending" || uploadResult.status === "processing") && (
                      <Loader2 className="h-5 w-5 text-teal-400 animate-spin" />
                    )}
                    <div>
                      <p className="text-sm font-semibold text-white">{uploadResult.filename}</p>
                      <p className="text-xs text-white/50 capitalize">{uploadResult.status}</p>
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-3 text-center">
                    <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-3">
                      <div className="text-lg font-bold text-white font-mono">
                        {uploadResult.total_rows ?? "—"}
                      </div>
                      <div className="text-[10px] text-white/40 uppercase mt-1">Total Rows</div>
                    </div>
                    <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-3">
                      <div className="text-lg font-bold text-emerald-400 font-mono">
                        {uploadResult.success_count}
                      </div>
                      <div className="text-[10px] text-white/40 uppercase mt-1">Succeeded</div>
                    </div>
                    <div className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-3">
                      <div className="text-lg font-bold text-rose-400 font-mono">{uploadResult.error_count}</div>
                      <div className="text-[10px] text-white/40 uppercase mt-1">Errors</div>
                    </div>
                  </div>

                  {uploadResult.errors && uploadResult.errors.length > 0 && (
                    <div className="max-h-48 overflow-y-auto rounded-xl border border-white/[0.06] divide-y divide-white/[0.05]">
                      {uploadResult.errors.map((e, idx) => (
                        <div key={idx} className="p-2.5 text-xs flex items-start gap-2">
                          <span
                            className={`shrink-0 font-mono px-1.5 py-0.5 rounded ${
                              e.severity === "error"
                                ? "bg-rose-500/15 text-rose-300"
                                : "bg-amber-500/15 text-amber-300"
                            }`}
                          >
                            row {e.row}
                          </span>
                          <span className="text-white/60">{e.message}</span>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="flex justify-end gap-2 pt-2">
                    <button
                      onClick={closeUploadModal}
                      className="px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300"
                    >
                      Done
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}
