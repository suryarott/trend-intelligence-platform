"use client";

import React, { useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Download, Loader2, Plus, Upload } from "lucide-react";
import { ApiError, CatalogUpload, createProduct, getCatalogUpload, Product, uploadCatalog } from "@/lib/api";
import { MARKET } from "@/lib/market";

// The onboarding sheet. Kept in step with apps/api/app/tasks/catalog.py:
// Only Product Name is required (a missing Description falls back to the name), the rest optional; headers are
// matched ignoring case and spacing. Lead Time is in days ("21" or "3 weeks").
const TEMPLATE_CSV =
  "SKU,Product Name,Category,Description,Price,Launch Date,Current Stock,Avg Wkly Sell-Through,Lead Time,MOQ,Unit Cost\n" +
  'TR2-BLK-10,"Trail Runner 2",footwear,"Lightweight trail running shoe with a grippy lug sole and breathable mesh upper",$89.00,2026-03-02,240,35,30 days,100,$31.50\n' +
  'RS-GRY-9,"Recovery Slide",footwear,"Cushioned orthotic-style slide for post-workout recovery",$45.00,,500,60,21 days,200,$12.80\n';

function downloadTemplate() {
  const url = URL.createObjectURL(new Blob([TEMPLATE_CSV], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "catalog-template.csv";
  a.click();
  URL.revokeObjectURL(url);
}

const EMPTY_FORM = {
  name: "", sku: "", description: "", image_url: "", launch_date: "",
  price: "", current_stock: "", avg_weekly_sell_through: "", lead_time_days: "", moq: "", unit_cost: "",
};

// "" -> undefined, otherwise the number (the API rejects negatives).
const num = (value: string) => (value.trim() === "" ? undefined : Number(value));

const inputClass =
  "w-full rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50";

/** CSV import (with a downloadable template) plus a quick manual-add form.
 * Calls onChange whenever products were added so the parent can refresh. */
export function ProductImport({ token, onChange }: { token: string; onChange?: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [upload, setUpload] = useState<CatalogUpload | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [form, setForm] = useState(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [added, setAdded] = useState<Product[]>([]);

  // Poll an in-flight upload until the worker finishes it.
  useEffect(() => {
    if (!upload || (upload.status !== "pending" && upload.status !== "processing")) return;
    const timer = setTimeout(async () => {
      try {
        const next = await getCatalogUpload(token, upload.id);
        setUpload(next);
        if (next.status === "completed") onChange?.();
      } catch (err) {
        setUploadError(err instanceof ApiError ? err.message : "Failed to check upload status.");
      }
    }, 1500);
    return () => clearTimeout(timer);
  }, [upload, token, onChange]);

  async function handleFile(file: File) {
    setUploading(true);
    setUploadError(null);
    setUpload(null);
    try {
      setUpload(await uploadCatalog(token, file));
    } catch (err) {
      setUploadError(err instanceof ApiError ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    if (!form.name.trim()) return;
    setSaving(true);
    setFormError(null);
    try {
      const product = await createProduct(token, {
        name: form.name.trim(),
        description: form.description.trim() || undefined,
        sku: form.sku.trim() || undefined,
        image_url: form.image_url.trim() || undefined,
        price: num(form.price),
        launch_date: form.launch_date || undefined,
        current_stock: num(form.current_stock),
        avg_weekly_sell_through: num(form.avg_weekly_sell_through),
        lead_time_days: num(form.lead_time_days),
        moq: num(form.moq),
        unit_cost: num(form.unit_cost),
      });
      setAdded((prev) => [product, ...prev]);
      setForm(EMPTY_FORM);
      onChange?.();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to add product.");
    } finally {
      setSaving(false);
    }
  }

  const inFlight = upload && (upload.status === "pending" || upload.status === "processing");
  const problems = (upload?.errors ?? []).filter((e) => e.severity !== "info");
  const notes = (upload?.errors ?? []).filter((e) => e.severity === "info");

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
      {/* CSV */}
      <div className="space-y-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
        <div>
          <h4 className="text-sm font-semibold text-white">Import a CSV</h4>
          <p className="text-xs text-white/50">
            Columns: <code>SKU</code>, <code>Product Name</code>*, <code>Category</code>, <code>Description</code>,{" "}
            <code>Price</code>, <code>Launch Date</code>, <code>Current Stock</code>, <code>Avg Wkly Sell-Through</code>, <code>Lead Time</code> (days) and{" "}
            <code>MOQ</code>, <code>Unit Cost</code> (* required). Only the product name is required; a description helps us place the
            product. Comma or semicolon separated files both work. Stock, sales, lead time and MOQ drive the restock quantity; Unit
            Cost (what you pay per unit, not your selling price) puts a value on each order and on your stock. Launch Date
            (YYYY-MM-DD is safest) is when the product went or goes on sale: it lets us forecast a new product from how your
            similar products sold after their own launch. Re-uploading a SKU updates that product.
            {MARKET.code === "IN" && (
              <> Selling on Flipkart? Add an <code>FSN</code> column (Seller Hub&apos;s 16-character product id) to track your Flipkart rank.</>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={uploading || !!inFlight}
            className="flex items-center gap-2 rounded-xl bg-teal-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50"
          >
            {uploading || inFlight ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
            <span>
              {uploading
                ? "Uploading…"
                : inFlight
                  ? upload?.total_rows
                    ? `Processing… ${upload.success_count} of ${upload.total_rows}`
                    : "Processing…"
                  : "Choose CSV"}
            </span>
          </button>
          <button
            type="button"
            onClick={downloadTemplate}
            className="flex items-center gap-2 rounded-xl border border-white/[0.1] px-4 py-2 text-xs text-white/70 hover:text-white"
          >
            <Download className="h-3.5 w-3.5" />
            <span>Template</span>
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".csv,text/csv"
            className="hidden"
            onChange={(e) => e.target.files?.[0] && handleFile(e.target.files[0])}
          />
        </div>
        {uploadError && (
          <p className="flex items-center gap-1.5 text-xs text-rose-300">
            <AlertCircle className="h-3.5 w-3.5" /> {uploadError}
          </p>
        )}
        {upload?.status === "completed" && (
          <p className="flex items-center gap-1.5 text-xs text-emerald-300">
            <CheckCircle2 className="h-3.5 w-3.5" /> {upload.success_count} of {upload.total_rows} rows imported
            {notes.length > 0 && ` · ${notes.map((n) => n.message).join("; ")}`}
          </p>
        )}
        {upload?.status === "failed" && <p className="text-xs text-rose-300">Import failed.</p>}
        {problems.length > 0 && (
          <ul className="max-h-28 overflow-y-auto space-y-0.5 text-[11px] text-amber-200/80">
            {problems.slice(0, 20).map((e, i) => (
              <li key={i}>{e.message}</li>
            ))}
          </ul>
        )}
      </div>

      {/* Manual */}
      <form onSubmit={handleAdd} className="space-y-2.5 rounded-xl border border-white/[0.08] bg-white/[0.02] p-4">
        <h4 className="text-sm font-semibold text-white">Or add one by hand</h4>
        <div className="grid grid-cols-2 gap-2">
          <input
            className={inputClass}
            placeholder="Product name *"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            required
          />
          <input
            className={inputClass}
            placeholder="SKU"
            value={form.sku}
            onChange={(e) => setForm({ ...form, sku: e.target.value })}
          />
        </div>
        <textarea
          className={inputClass}
          rows={2}
          placeholder="Description (used to work out category and attributes)"
          value={form.description}
          onChange={(e) => setForm({ ...form, description: e.target.value })}
        />
        <input
          className={inputClass}
          placeholder="Image URL (optional, https://…)"
          value={form.image_url}
          onChange={(e) => setForm({ ...form, image_url: e.target.value })}
        />
        <label className="flex items-center gap-2 text-xs text-white/50">
          <span className="shrink-0">Launch date</span>
          <input
            type="date"
            className={inputClass}
            aria-label="Launch date"
            value={form.launch_date}
            onChange={(e) => setForm({ ...form, launch_date: e.target.value })}
          />
        </label>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {(
            [
              ["price", "Price ($)", "0.01"],
              ["current_stock", "Current stock", "1"],
              ["avg_weekly_sell_through", "Avg weekly sales", "any"],
              ["lead_time_days", "Lead time (days)", "1"],
              ["moq", "MOQ", "1"],
              ["unit_cost", "Unit cost", "0.01"],
            ] as const
          ).map(([field, label, step]) => (
            <input
              key={field}
              type="number"
              min={field === "moq" ? 1 : 0}
              step={step}
              className={inputClass}
              placeholder={label}
              aria-label={label}
              value={form[field]}
              onChange={(e) => setForm({ ...form, [field]: e.target.value })}
            />
          ))}
        </div>
        {formError && <p className="text-xs text-rose-300">{formError}</p>}
        <button
          type="submit"
          disabled={saving || !form.name.trim()}
          className="flex items-center gap-2 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-400 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
          <span>Add product</span>
        </button>
        {added.length > 0 && (
          <ul className="space-y-0.5 pt-1 text-[11px] text-white/60">
            {added.map((p) => (
              <li key={p.id}>
                ✓ {p.name}
                {p.sku ? ` (${p.sku})` : ""}
                {p.category ? ` · ${p.category}` : ""}
              </li>
            ))}
          </ul>
        )}
      </form>
    </div>
  );
}
