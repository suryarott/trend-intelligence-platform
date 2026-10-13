/**
 * The scraping service as the admin screen sees it (apps/api app/routers/admin_scraping.py, which forwards to apps/scraping-service).
 * Its own file, with the same error shape as lib/api.ts (ApiError with the API's `detail`).
 */

import { ApiError } from "@/lib/api";

const API_URL = process.env.NODE_ENV === "development"
  ? "/backend-api"
  : process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface ScrapeField {
  css: string;
  all?: boolean;
}

export interface ScrapeTarget {
  url_template?: string | null;
  row_selector?: string | null;
  /** Not given when a paid `source` is read: it keeps a fixed set of columns. */
  selectors?: Record<string, ScrapeField | string>;
  max_rows?: number | null;
  /** Walmart or Target, read through Apify (paid, per product) instead of fetched here. */
  source?: "walmart" | "target";
}

export interface ScrapeOptions {
  use_proxy?: boolean;
  delay_seconds?: number | null;
  max_attempts?: number | null;
  timeout_seconds?: number | null;
}

export interface ScrapeCounts {
  queued: number;
  running: number;
  done: number;
  failed: number;
  cancelled: number;
}

export type ScrapeJobStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface ScrapeJob {
  id: string;
  name: string | null;
  status: ScrapeJobStatus;
  total: number;
  counts: ScrapeCounts;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  target: ScrapeTarget;
  options: ScrapeOptions;
  skipped: number;
  /** What the paid source is estimated to have spent on this job (USD); 0 or absent for jobs fetched here. */
  cost_usd?: number;
}

export interface ScrapeResultItem {
  keyword: string | null;
  url: string | null;
  status: string;
  http_status: number | null;
  error: string | null;
  proxy: string | null;
  rows: Record<string, unknown>[];
  cost_usd?: number;
}

export interface ScrapeResults {
  job_id: string;
  total: number;
  items: ScrapeResultItem[];
}

export interface ScrapeStatus {
  reachable: boolean;
  queued: number;
  running: number;
  proxies: { configured: number; ready: number; require_proxy: boolean; strategy: string };
}

export interface ScrapeJobInput {
  name?: string;
  keywords: string[];
  urls: string[];
  target: ScrapeTarget;
  options: ScrapeOptions;
}

async function call<T>(path: string, token: string, init: { method?: string; json?: unknown; formData?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  if (init.json !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`${API_URL}/admin/scraping${path}`, {
    method: init.method ?? (init.json !== undefined || init.formData ? "POST" : "GET"),
    headers,
    body: init.formData ?? (init.json !== undefined ? JSON.stringify(init.json) : undefined),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      // not JSON: keep the status text
    }
    throw new ApiError(res.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  if (res.status === 204) return undefined as T;
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("text/csv") ? await res.blob() : await res.json()) as T;
}

export const getScrapeStatus = (token: string) => call<ScrapeStatus>("/status", token);
export const listScrapeJobs = (token: string, limit = 20) => call<ScrapeJob[]>(`/jobs?limit=${limit}`, token);
export const createScrapeJob = (token: string, job: ScrapeJobInput) => call<ScrapeJob>("/jobs", token, { json: job });
export const getScrapeResults = (token: string, id: string, limit = 100) => call<ScrapeResults>(`/jobs/${id}/results?limit=${limit}`, token);
export const cancelScrapeJob = (token: string, id: string) => call<ScrapeJob>(`/jobs/${id}/cancel`, token, { method: "POST" });
export const deleteScrapeJob = (token: string, id: string) => call<void>(`/jobs/${id}`, token, { method: "DELETE" });
export const downloadScrapeCsv = (token: string, id: string) => call<Blob>(`/jobs/${id}/results?format=csv&limit=10000`, token);

/** A bulk file: the job's target and options go in `spec`, its keywords and addresses come from the file. */
export function uploadScrapeJob(token: string, file: File, spec: { name?: string; target: ScrapeTarget; options: ScrapeOptions }) {
  const form = new FormData();
  form.append("file", file);
  form.append("spec", JSON.stringify(spec));
  return call<ScrapeJob>("/jobs/upload", token, { formData: form });
}
