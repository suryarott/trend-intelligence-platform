"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { CatalogUpload, getCatalogUpload, uploadCatalog } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card, errorText } from "@/lib/styles";

const POLL_INTERVAL_MS = 1000;
const POLL_ATTEMPTS = 30;

/** §9/§10 Catalog Upload — CSV bulk import via the Celery worker
 * (apps/api/app/tasks/catalog.py). Row-level errors ("Row 12: missing
 * description") surface once processing completes; extraction warnings
 * (LLM call failed but the product was still created) are shown
 * separately so a merchant can tell "fix your CSV" from "this is fine,
 * just missing category/tags". */
export default function CatalogUploadPage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [session, setSessionState] = useState<Session | null>(null);
  const [uploading, setUploading] = useState(false);
  const [upload, setUpload] = useState<CatalogUpload | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
  }, [router]);

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    const file = fileInputRef.current?.files?.[0];
    if (!file) {
      setError("Choose a .csv file first.");
      return;
    }
    setError(null);
    setUploading(true);
    setUpload(null);
    try {
      const initial = await uploadCatalog(session.accessToken, file);
      setUpload(initial);
      for (let attempt = 0; attempt < POLL_ATTEMPTS; attempt++) {
        await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
        const latest = await getCatalogUpload(session.accessToken, initial.id);
        setUpload(latest);
        if (latest.status === "completed" || latest.status === "failed") break;
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  const rowErrors = upload?.errors?.filter((e) => e.severity === "error") ?? [];
  const rowWarnings = upload?.errors?.filter((e) => e.severity === "warning") ?? [];

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <h1 className="text-2xl font-semibold">Catalog upload</h1>
      <p className="mt-1 text-sm text-neutral-500">
        Step 4 of onboarding (§9/§10) — CSV needs <code>name</code> and <code>description</code> columns.
      </p>
      <form onSubmit={handleUpload} className={`${card} mt-6 space-y-4`}>
        <input
          ref={fileInputRef}
          type="file"
          accept=".csv"
          className="block w-full text-sm text-neutral-700 file:mr-4 file:rounded-md file:border-0 file:bg-neutral-900 file:px-4 file:py-2 file:text-sm file:font-medium file:text-white hover:file:bg-neutral-700"
        />
        {error && <p className={errorText}>{error}</p>}
        <button type="submit" disabled={uploading} className={button}>
          {uploading ? "Uploading..." : "Upload CSV"}
        </button>
      </form>

      {upload && (
        <div className={`${card} mt-6 space-y-3`}>
          <div className="flex items-center justify-between">
            <span className="font-medium">{upload.filename}</span>
            <StatusBadge status={upload.status} />
          </div>
          {(upload.status === "completed" || upload.status === "failed") && (
            <div className="grid grid-cols-3 gap-4 text-sm">
              <Stat label="Total rows" value={upload.total_rows ?? "-"} />
              <Stat label="Succeeded" value={upload.success_count} />
              <Stat label="Rejected" value={upload.error_count} />
            </div>
          )}
          {rowErrors.length > 0 && (
            <div>
              <p className="text-sm font-medium text-red-700">Row errors</p>
              <ul className="mt-1 list-disc pl-5 text-sm text-red-600">
                {rowErrors.map((e, i) => (
                  <li key={i}>{e.message}</li>
                ))}
              </ul>
            </div>
          )}
          {rowWarnings.length > 0 && (
            <div>
              <p className="text-sm font-medium text-amber-700">Warnings (product still created)</p>
              <ul className="mt-1 list-disc pl-5 text-sm text-amber-600">
                {rowWarnings.map((e, i) => (
                  <li key={i}>{e.message}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <div className="mt-6 flex gap-3">
        <Link href="/catalog" className={buttonSecondary}>
          Go to Catalog Management
        </Link>
      </div>
    </main>
  );
}

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div>
      <div className="text-neutral-500">{label}</div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
    </div>
  );
}

function StatusBadge({ status }: { status: CatalogUpload["status"] }) {
  const styles: Record<CatalogUpload["status"], string> = {
    pending: "bg-neutral-100 text-neutral-600",
    processing: "bg-blue-100 text-blue-700",
    completed: "bg-green-100 text-green-700",
    failed: "bg-red-100 text-red-700",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${styles[status]}`}>{status}</span>
  );
}
