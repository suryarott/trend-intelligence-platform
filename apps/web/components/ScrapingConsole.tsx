"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Download, Plus, Trash2, X } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { ApiError } from "@/lib/api";
import {
  ScrapeJob, ScrapeJobStatus, ScrapeResults, ScrapeStatus, ScrapeTarget,
  cancelScrapeJob, createScrapeJob, deleteScrapeJob, downloadScrapeCsv, getScrapeResults, getScrapeStatus, listScrapeJobs, uploadScrapeJob,
} from "@/lib/scraping";
import { SCRAPE_PRESETS } from "@/lib/scrapingPresets";
import { formatRelativeTime } from "@/lib/utils";

const POLL_MS = 3000;
const STATUS_VARIANT: Record<ScrapeJobStatus, StatusVariant> = { queued: "amber", running: "sky", completed: "emerald", failed: "rose", cancelled: "neutral" };
const ACTIVE = new Set<ScrapeJobStatus>(["queued", "running"]);
const NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
const isUrl = (s: string) => /^https?:\/\//i.test(s);
const input = "w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50";
const labelClass = "block text-[11px] font-mono uppercase tracking-wide text-white/40 mb-1";
const ghost = "px-3 py-1.5 rounded-xl border border-white/[0.12] text-xs font-medium text-white/80 hover:bg-white/[0.06] cursor-pointer disabled:opacity-40 disabled:cursor-default";

interface FieldRow {
  name: string;
  css: string;
  all: boolean;
}

/** A small amount of money: cents show their third decimal, so a $0.004 run is not "$0.00". */
const money = (n: number) => `$${n < 0.1 ? n.toFixed(3) : n.toFixed(2)}`;
const cell = (v: unknown) => (Array.isArray(v) ? v.join(", ") : v == null ? "" : String(v));

/** Admin: send keywords or a bulk file to the scraping service, watch each job, read and download what it found. */
export function ScrapingConsole({ token }: { token: string }) {
  const [status, setStatus] = useState<ScrapeStatus | null>(null);
  const [jobs, setJobs] = useState<ScrapeJob[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [results, setResults] = useState<ScrapeResults | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const [mode, setMode] = useState<"keywords" | "file">("keywords");
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [urlTemplate, setUrlTemplate] = useState("");
  const [rowSelector, setRowSelector] = useState("");
  const [fields, setFields] = useState<FieldRow[]>([{ name: "", css: "", all: false }]);
  const [presetId, setPresetId] = useState<string | null>(null);
  const preset = SCRAPE_PRESETS.find((p) => p.id === presetId) ?? null;
  const [useProxy, setUseProxy] = useState(true);
  const [delay, setDelay] = useState("");
  const [attempts, setAttempts] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const selectedRef = useRef<string | null>(null);
  useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);

  const refresh = useCallback(async () => {
    try {
      const [s, j] = await Promise.all([getScrapeStatus(token), listScrapeJobs(token)]);
      setStatus(s);
      setJobs(j);
      setError(null);
      const open = selectedRef.current;
      if (open && j.some((x) => x.id === open)) setResults(await getScrapeResults(token, open));
    } catch (err) {
      setStatus(null);
      setError(err instanceof ApiError ? err.message : "Could not reach the scraping engine.");
      setJobs((prev) => prev ?? []);
    }
  }, [token]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const anyActive = (jobs ?? []).some((j) => ACTIVE.has(j.status));
  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [anyActive, refresh]);

  const open = async (id: string) => {
    setSelected(id);
    setResults(null);
    try {
      setResults(await getScrapeResults(token, id));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the results.");
    }
  };

  const choosePreset = (id: string | null) => {
    setPresetId(id);
    const chosen = SCRAPE_PRESETS.find((p) => p.id === id);
    if (chosen) setDelay(chosen.delaySeconds == null ? "" : String(chosen.delaySeconds));
    setFormError(null);
  };

  /** "Edit the selectors": the preset's settings become the editable fields of a custom job. */
  const customize = () => {
    if (!preset?.target.selectors) return;
    setUrlTemplate(preset.target.url_template ?? "");
    setRowSelector(preset.target.row_selector ?? "");
    setFields(Object.entries(preset.target.selectors).map(([n, f]) => (typeof f === "string" ? { name: n, css: f, all: false } : { name: n, css: f.css, all: !!f.all })));
    setPresetId(null);
  };

  const buildTarget = (): { target: ScrapeTarget } | { problem: string } => {
    if (preset) return { target: preset.target };
    const selectors: NonNullable<ScrapeTarget["selectors"]> = {};
    for (const f of fields) {
      const fieldName = f.name.trim();
      if (!fieldName && !f.css.trim()) continue;
      if (!NAME.test(fieldName)) return { problem: `Field name "${fieldName}": start with a letter, then letters, digits or _ (40 at most).` };
      if (!f.css.trim()) return { problem: `Give the field "${fieldName}" a CSS selector, for example h1::text.` };
      if (fieldName in selectors) return { problem: `The field name "${fieldName}" is used twice.` };
      selectors[fieldName] = f.all ? { css: f.css.trim(), all: true } : f.css.trim();
    }
    if (Object.keys(selectors).length === 0) return { problem: "Add at least one field to keep: a name and a CSS selector." };
    const target: ScrapeTarget = { selectors };
    if (urlTemplate.trim()) target.url_template = urlTemplate.trim();
    if (rowSelector.trim()) target.row_selector = rowSelector.trim();
    return { target };
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setFormError(null);
    const built = buildTarget();
    if ("problem" in built) return setFormError(built.problem);
    const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
    const keywords = mode === "keywords" ? lines.filter((l) => !isUrl(l)) : [];
    const urls = mode === "keywords" ? lines.filter(isUrl) : [];
    if (mode === "keywords" && lines.length === 0) return setFormError("Type or paste at least one keyword or address, one per line.");
    if (mode === "file" && !file) return setFormError("Choose a .txt, .csv, .json or .jsonl file.");
    if (keywords.length > 0 && !built.target.source && !built.target.url_template?.includes("{keyword}")) {
      return setFormError(preset
        ? "This reads pages you already have the address of: paste addresses (https://…) or choose a file with a url column."
        : "Keywords need an address template with {keyword} in it, for example https://shop.example/search?q={keyword}.");
    }
    const jobName = name.trim() || preset?.label;
    const options = built.target.source ? {} : { // a paid source has no proxy and no pauses of ours to set
      use_proxy: useProxy,
      ...(delay.trim() ? { delay_seconds: Number(delay) } : {}),
      ...(attempts.trim() ? { max_attempts: Number(attempts) } : {}),
    };
    setSubmitting(true);
    try {
      const job = mode === "file" && file
        ? await uploadScrapeJob(token, file, { ...(jobName ? { name: jobName } : {}), target: built.target, options })
        : await createScrapeJob(token, { ...(jobName ? { name: jobName } : {}), keywords, urls, target: built.target, options });
      setText("");
      setFile(null);
      await refresh();
      await open(job.id);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "The job could not be started.");
    } finally {
      setSubmitting(false);
    }
  };

  const act = async (job: ScrapeJob, what: "cancel" | "delete") => {
    try {
      if (what === "cancel") await cancelScrapeJob(token, job.id);
      else {
        await deleteScrapeJob(token, job.id);
        setConfirmDelete(null);
        if (selected === job.id) {
          setSelected(null);
          setResults(null);
        }
      }
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That did not work.");
    }
  };

  const download = async (job: ScrapeJob) => {
    try {
      const blob = await downloadScrapeCsv(token, job.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `scrape-${job.id.slice(0, 8)}.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The download failed.");
    }
  };

  const columns = Array.from(new Set((results?.items ?? []).flatMap((i) => i.rows.flatMap((r) => Object.keys(r)))));

  return (
    <div className="space-y-6">
      {error && <div role="alert" className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">{error}</div>}

      {status && (
        <div className="flex flex-wrap gap-2" aria-label="Engine status">
          <span className="inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-xs text-white/80"><span className="h-2 w-2 rounded-full bg-emerald-400" />engine running</span>
          <span className="inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-xs text-white/80"><span className="font-semibold text-white">{status.queued}</span> waiting · <span className="font-semibold text-white">{status.running}</span> in progress</span>
          <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs ${status.proxies.configured === 0 ? "border-amber-500/30 bg-amber-500/10 text-amber-200" : "border-white/[0.08] bg-white/[0.03] text-white/80"}`}>
            <span className="font-semibold">{status.proxies.ready}</span> of {status.proxies.configured} proxies ready
            {status.proxies.configured === 0 && (status.proxies.require_proxy ? " · nothing can be fetched without a proxy" : " · fetching from the server's own address")}
          </span>
        </div>
      )}

      <GlassCard className="p-6">
        <form onSubmit={submit} className="space-y-5" aria-label="New scraping job">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-base font-semibold text-white">New job</h2>
            <div className="flex rounded-xl border border-white/[0.1] p-0.5" role="tablist" aria-label="Where the keywords come from">
              {(["keywords", "file"] as const).map((m) => (
                <button key={m} type="button" role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
                  className={`px-3 py-1 rounded-[10px] text-xs font-medium cursor-pointer ${mode === m ? "bg-teal-500/20 text-teal-200" : "text-white/50 hover:text-white"}`}>
                  {m === "keywords" ? "Keywords" : "Bulk file"}
                </button>
              ))}
            </div>
          </div>

          <div>
            <span className={labelClass} id="preset-label">What are you reading?</span>
            <div role="radiogroup" aria-labelledby="preset-label" className="grid gap-2 sm:grid-cols-3">
              {[...SCRAPE_PRESETS, null].map((p) => {
                const checked = (p?.id ?? null) === presetId;
                return (
                  <button key={p?.id ?? "custom"} type="button" role="radio" aria-checked={checked} onClick={() => choosePreset(p?.id ?? null)}
                    className={`text-left rounded-xl border px-3 py-2 cursor-pointer transition-colors ${checked ? "border-teal-500/50 bg-teal-500/10" : "border-white/[0.1] hover:bg-white/[0.04]"}`}>
                    <span className="block text-sm font-semibold text-white">{p ? p.label : "Something else"}</span>
                    <span className="block text-[11px] text-white/50">{p ? p.hint : "I write the selectors myself"}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <label className={labelClass} htmlFor="job-name">Name (optional)</label>
              <input id="job-name" className={input} value={name} onChange={(e) => setName(e.target.value)} maxLength={120} placeholder={preset?.label ?? "Dog beds on shop.example"} />
            </div>
            {!preset && (
              <div>
                <label className={labelClass} htmlFor="job-template">Address for each keyword</label>
                <input id="job-template" className={input} value={urlTemplate} onChange={(e) => setUrlTemplate(e.target.value)}
                  placeholder="https://shop.example/search?q={keyword}" />
              </div>
            )}
          </div>

          {mode === "keywords" ? (
            <div>
              <label className={labelClass} htmlFor="job-keywords">Keywords or addresses, one per line</label>
              <textarea id="job-keywords" className={`${input} h-28 font-mono`} value={text} onChange={(e) => setText(e.target.value)}
                placeholder={"dog bed\nyoga mat\nhttps://shop.example/p/123"} />
            </div>
          ) : (
            <div>
              <label className={labelClass} htmlFor="job-file">File (.txt, .csv, .json or .jsonl, up to 5 MB)</label>
              <input id="job-file" type="file" accept=".txt,.csv,.json,.jsonl" onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="block w-full text-xs text-white/60 file:mr-3 file:rounded-lg file:border-0 file:bg-teal-500/15 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-teal-200" />
              <p className="mt-1 text-[11px] text-white/40">One keyword or address per line, or a CSV with a <code>keyword</code> or <code>url</code> column.</p>
            </div>
          )}

          {preset ? (
            <div className="rounded-xl border border-white/[0.1] bg-white/[0.02] p-4 space-y-3" aria-label="What this keeps">
              <p className="text-sm text-white/80">{preset.description}</p>
              <div className="flex flex-wrap items-center gap-2">
                <span className={`${labelClass} mb-0`}>Keeps</span>
                {(preset.columns ?? Object.keys(preset.target.selectors ?? {})).map((n) => (
                  <span key={n} className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 text-xs text-white/80">{n}</span>
                ))}
              </div>
              {preset.paid && <p className="text-xs text-amber-200/90">{preset.paid}</p>}
              {preset.target.selectors && <button type="button" onClick={customize} className={ghost}>Edit the selectors</button>}
            </div>
          ) : (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className={labelClass}>What to keep from each page</span>
              <button type="button" onClick={() => setFields((f) => [...f, { name: "", css: "", all: false }])} className={`${ghost} inline-flex items-center gap-1`}><Plus className="h-3 w-3" />Add field</button>
            </div>
            <div>
              <label className="sr-only" htmlFor="job-rows">Row selector</label>
              <input id="job-rows" className={input} value={rowSelector} onChange={(e) => setRowSelector(e.target.value)}
                placeholder="Row selector (optional): each match is one row, e.g. .item" />
            </div>
            {fields.map((f, i) => (
              <div key={i} className="grid grid-cols-[1fr_2fr_auto_auto] items-center gap-2">
                <input aria-label={`Field ${i + 1} name`} className={input} value={f.name} placeholder="name"
                  onChange={(e) => setFields((all) => all.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)))} />
                <input aria-label={`Field ${i + 1} CSS selector`} className={`${input} font-mono`} value={f.css} placeholder="a.name::text"
                  onChange={(e) => setFields((all) => all.map((x, k) => (k === i ? { ...x, css: e.target.value } : x)))} />
                <label className="flex items-center gap-1.5 text-xs text-white/60 cursor-pointer">
                  <input type="checkbox" checked={f.all} onChange={(e) => setFields((all) => all.map((x, k) => (k === i ? { ...x, all: e.target.checked } : x)))} />all matches
                </label>
                <button type="button" aria-label={`Remove field ${i + 1}`} disabled={fields.length === 1} onClick={() => setFields((all) => all.filter((_, k) => k !== i))}
                  className="p-1.5 rounded-lg text-white/40 hover:text-rose-300 disabled:opacity-30 cursor-pointer"><X className="h-4 w-4" /></button>
              </div>
            ))}
          </div>
          )}

          <div className="flex flex-wrap items-end gap-4">
            {!preset?.target.source && (
              <>
                <label className="flex items-center gap-2 text-xs text-white/70 cursor-pointer">
                  <input type="checkbox" checked={useProxy} onChange={(e) => setUseProxy(e.target.checked)} />Use the proxy pool
                </label>
                <div className="w-36">
                  <label className={labelClass} htmlFor="job-delay">Pause between pages (s)</label>
                  <input id="job-delay" className={input} inputMode="decimal" value={delay} onChange={(e) => setDelay(e.target.value)} placeholder="2 (the least)" />
                </div>
                <div className="w-28">
                  <label className={labelClass} htmlFor="job-attempts">Attempts</label>
                  <input id="job-attempts" className={input} inputMode="numeric" value={attempts} onChange={(e) => setAttempts(e.target.value)} placeholder="3" />
                </div>
              </>
            )}
            <button type="submit" disabled={submitting} className="ml-auto px-4 py-2 rounded-xl bg-teal-500/20 border border-teal-500/40 text-sm font-semibold text-teal-100 hover:bg-teal-500/30 cursor-pointer disabled:opacity-50">
              {submitting ? "Starting…" : "Start job"}
            </button>
          </div>
          {formError && <div role="alert" className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">{formError}</div>}
        </form>
      </GlassCard>

      <section aria-label="Jobs" className="space-y-3">
        <h2 className="text-base font-semibold text-white">Jobs</h2>
        {jobs === null ? (
          <GlassCard className="p-6 h-24 animate-pulse"><span /></GlassCard>
        ) : jobs.length === 0 ? (
          <GlassCard className="p-8 text-center text-sm text-white/40">No jobs yet. Start one above.</GlassCard>
        ) : (
          jobs.map((job) => {
            const finished = job.counts.done + job.counts.failed + job.counts.cancelled;
            const percent = job.total ? Math.round((finished / job.total) * 100) : 0;
            return (
              <GlassCard key={job.id} variant={selected === job.id ? "glow" : "default"} className="p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-semibold text-white">{job.name || `Job ${job.id.slice(0, 8)}`}</span>
                      <StatusBadge label={job.status} variant={STATUS_VARIANT[job.status]} size="sm" pulse={job.status === "running"} />
                    </div>
                    <div className="text-xs text-white/50">
                      Started {formatRelativeTime(job.created_at)} · {job.counts.done} done, {job.counts.failed} failed of {job.total}
                      {job.counts.cancelled > 0 ? `, ${job.counts.cancelled} cancelled` : ""}
                      {job.skipped > 0 ? ` · ${job.skipped} file values skipped (empty, too long or repeated)` : ""}
                      {job.cost_usd ? ` · cost about ${money(job.cost_usd)}` : ""}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button className={ghost} onClick={() => open(job.id)}>Results</button>
                    <button className={`${ghost} inline-flex items-center gap-1`} onClick={() => download(job)} aria-label={`Download CSV of ${job.name || job.id.slice(0, 8)}`}><Download className="h-3 w-3" />CSV</button>
                    {ACTIVE.has(job.status) ? (
                      <button className={ghost} onClick={() => act(job, "cancel")}>Cancel</button>
                    ) : confirmDelete === job.id ? (
                      <>
                        <button className="px-3 py-1.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-xs font-semibold text-rose-200 cursor-pointer" onClick={() => act(job, "delete")}>Yes, delete</button>
                        <button className={ghost} onClick={() => setConfirmDelete(null)}>Keep</button>
                      </>
                    ) : (
                      <button className={`${ghost} inline-flex items-center gap-1`} onClick={() => setConfirmDelete(job.id)} aria-label={`Delete ${job.name || job.id.slice(0, 8)}`}><Trash2 className="h-3 w-3" />Delete</button>
                    )}
                  </div>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-white/10" role="progressbar" aria-label="Job progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
                  <div className={`h-full rounded-full ${job.status === "failed" ? "bg-rose-400" : "bg-teal-400"}`} style={{ width: `${percent}%` }} />
                </div>
              </GlassCard>
            );
          })
        )}
      </section>

      {selected && (
        <section aria-label="Results" className="space-y-3">
          <h2 className="text-base font-semibold text-white">Results</h2>
          {!results ? (
            <GlassCard className="p-6 h-24 animate-pulse"><span /></GlassCard>
          ) : results.items.length === 0 ? (
            <GlassCard className="p-8 text-center text-sm text-white/40">Nothing has been fetched yet.</GlassCard>
          ) : (
            <GlassCard className="p-0 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-white/[0.08] text-[11px] font-mono uppercase text-white/40">
                    <th className="px-4 py-3">Keyword or address</th>
                    <th className="px-4 py-3">Result</th>
                    {columns.map((c) => <th key={c} className="px-4 py-3">{c}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {results.items.flatMap((item, n) =>
                    (item.rows.length ? item.rows : [{}]).map((row, k) => (
                      <tr key={`${n}-${k}`} className="border-b border-white/[0.05] align-top text-white/80">
                        <td className="px-4 py-2.5 max-w-[16rem] truncate">{k === 0 ? item.keyword ?? item.url : ""}</td>
                        <td className="px-4 py-2.5 whitespace-nowrap">
                          {k === 0 && (item.status === "failed" || item.error
                            ? <span className="text-rose-300">{item.error ?? "failed"}</span>
                            : <span className="text-emerald-300">{item.rows.length} rows</span>)}
                        </td>
                        {columns.map((c) => <td key={c} className="px-4 py-2.5 max-w-[18rem]">{cell((row as Record<string, unknown>)[c])}</td>)}
                      </tr>
                    )),
                  )}
                </tbody>
              </table>
              {results.total > results.items.length && (
                <div className="px-4 py-3 text-[11px] text-white/40">Showing the first {results.items.length} of {results.total}. Download the CSV for everything.</div>
              )}
            </GlassCard>
          )}
        </section>
      )}
    </div>
  );
}
