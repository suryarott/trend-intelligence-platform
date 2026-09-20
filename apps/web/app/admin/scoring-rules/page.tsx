"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { DataTable, Column } from "@/components/DataTable";
import {
  AlertTriangle,
  ArrowRight,
  Plus,
  PlayCircle,
  RotateCcw,
  Sliders,
  UploadCloud,
} from "lucide-react";
import {
  AdminForecastRule,
  AdminScoringRule,
  ApiError,
  ForecastSimulateRow,
  SimulateRow,
  createForecastRuleDraft,
  createScoringRuleDraft,
  listForecastRules,
  listScoringRules,
  publishForecastRule,
  publishScoringRule,
  rollbackForecastRule,
  rollbackScoringRule,
  simulateForecastRule,
  simulateScoringRule,
} from "@/lib/api";
import { Session, useRequireSession } from "@/lib/session";
import { cn, formatRelativeTime } from "@/lib/utils";

// scoring_rules.params_json is two levels deep in practice (e.g.
// opportunity.timing_multiplier is itself a {lifecycle_stage: number}
// lookup table, not a plain number like every other weight) — this type
// and the recursive renderer/updater below handle both shapes rather than
// assuming every group is flat.
type WeightValue = number | Record<string, number>;
type WeightGroup = Record<string, WeightValue>;
type WeightParams = Record<string, WeightGroup>;

const inputCls =
  "w-full rounded-xl bg-white/[0.04] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/40 focus:border-teal-500/50 focus:outline-none focus:ring-1 focus:ring-teal-500/30 transition-all disabled:opacity-40 disabled:cursor-not-allowed";
const labelCls = "mb-1 block text-xs font-medium text-white/60";
const subLabelCls = "mb-1 block text-[11px] text-white/40";
const primaryBtn =
  "flex items-center gap-2 px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 transition-all shadow-lg shadow-teal-500/20 disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none";
const secondaryBtn =
  "flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-xs font-mono text-white transition-all disabled:opacity-40 disabled:cursor-not-allowed";
const amberBtn =
  "flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/30 text-xs font-mono text-amber-300 transition-all disabled:opacity-40 disabled:cursor-not-allowed";

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
      <AlertTriangle className="h-4 w-4 flex-shrink-0" />
      <span>{message}</span>
    </div>
  );
}

function EditorSkeleton() {
  return (
    <div className="space-y-4">
      <div className="h-10 w-full rounded-xl bg-white/[0.04] animate-pulse" />
      <GlassCard className="p-6 space-y-4">
        <div className="h-4 w-48 rounded bg-white/[0.06] animate-pulse" />
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="h-14 rounded-xl bg-white/[0.04] animate-pulse" />
          ))}
        </div>
      </GlassCard>
    </div>
  );
}

function DiffCell({ current, simulated }: { current: number; simulated: number }) {
  const delta = simulated - current;
  const color =
    Math.abs(delta) < 0.05 ? "text-white/50" : delta > 0 ? "text-emerald-400" : "text-rose-400";
  return (
    <span className="inline-flex items-center gap-1.5 font-mono text-xs">
      <span className="text-white/70">{current.toFixed(1)}</span>
      <ArrowRight className="h-3 w-3 text-white/30" />
      <span className={cn("font-bold", color)}>{simulated.toFixed(1)}</span>
    </span>
  );
}

/** §27.22 Admin Rules/Scoring Management — versioned scoring-rule editor
 * ("Scoring Rules v2.3 (active)", weight editor, Simulate/Publish/Rollback).
 *
 * Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md §5) extends this SAME screen
 * to also manage forecast_rules via a tab switcher, per that sprint's own
 * "same UI pattern, not a new screen" instruction. ForecastRulesPanel is
 * its own component rather than a generalization of ScoringRulesPanel's
 * recursive renderer: forecast_rules' params_json mixes a nested weight
 * group with a bare top-level scalar (confidence_gate) and a second flat
 * group — a shape ScoringRulesPanel's "every top-level key is a weight
 * group" assumption doesn't hold for.
 */
export default function AdminScoringRulesPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const [tab, setTab] = useState<"scoring" | "forecast">("scoring");

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Sliders className="h-3.5 w-3.5" />
            <span>ALGORITHMIC CALIBRATION</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
            Scoring &amp; Forecast Rules
          </h1>
          <p className="text-xs text-white/50">
            Manage versioned scoring and forecasting formulas — simulate on real data before publishing, roll back
            when needed.
          </p>
        </div>

        <div className="flex items-center gap-1 border-b border-white/[0.08]">
          {(["scoring", "forecast"] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={cn(
                "-mb-px border-b-2 px-4 py-2.5 text-xs font-mono font-semibold uppercase tracking-wider transition-all",
                tab === t ? "border-teal-400 text-teal-300" : "border-transparent text-white/40 hover:text-white/70",
              )}
            >
              {t === "scoring" ? "Scoring Rules" : "Forecast Rules"}
            </button>
          ))}
        </div>

        {session && tab === "scoring" && <ScoringRulesPanel session={session} />}
        {session && tab === "forecast" && <ForecastRulesPanel session={session} />}
      </div>
    </AppShell>
  );
}

function ScoringRulesPanel({ session }: { session: Session }) {
  const [rules, setRules] = useState<AdminScoringRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [selectedVersion, setSelectedVersion] = useState<string | null>(null);
  const [editedWeights, setEditedWeights] = useState<WeightParams>({});
  const [newDraftName, setNewDraftName] = useState("");
  const [simulateRows, setSimulateRows] = useState<SimulateRow[] | null>(null);

  async function refresh(token: string) {
    const rows = await listScoringRules(token);
    setRules(rows);
    return rows;
  }

  useEffect(() => {
    let cancelled = false;
    refresh(session.accessToken)
      .then((rows) => {
        if (cancelled) return;
        const active = rows.find((r) => r.active) ?? rows[0];
        if (active) {
          setSelectedVersion(active.version);
          setEditedWeights(structuredClone(active.params_json));
        }
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load scoring rules"))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
     
  }, [session]);

  const selected = rules.find((r) => r.version === selectedVersion) ?? null;
  const locked = !!selected && (selected.active || !!selected.published_at);

  function selectVersion(version: string) {
    const rule = rules.find((r) => r.version === version);
    setSelectedVersion(version);
    setSimulateRows(null);
    if (rule) setEditedWeights(structuredClone(rule.params_json));
  }

  function updateWeight(group: string, key: string, value: string, subKey?: string) {
    const num = Number(value);
    const safeNum = Number.isFinite(num) ? num : 0;
    setEditedWeights((prev) => {
      const current = prev[group]?.[key];
      const nextValue: WeightValue =
        subKey !== undefined && typeof current === "object" ? { ...current, [subKey]: safeNum } : safeNum;
      return { ...prev, [group]: { ...prev[group], [key]: nextValue } };
    });
  }

  async function handleCreateDraft(e: React.FormEvent) {
    e.preventDefault();
    if (!newDraftName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await createScoringRuleDraft(session.accessToken, {
        version: newDraftName.trim(),
        params_json: editedWeights,
      });
      await refresh(session.accessToken);
      setSelectedVersion(created.version);
      setNewDraftName("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create version");
    } finally {
      setBusy(false);
    }
  }

  async function handleSimulate() {
    if (!selectedVersion) return;
    setBusy(true);
    setError(null);
    try {
      setSimulateRows(await simulateScoringRule(session.accessToken, selectedVersion));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to simulate");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublish() {
    if (!selectedVersion) return;
    setBusy(true);
    setError(null);
    try {
      await publishScoringRule(session.accessToken, selectedVersion);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to publish");
    } finally {
      setBusy(false);
    }
  }

  async function handleRollback(version: string) {
    setBusy(true);
    setError(null);
    try {
      await rollbackScoringRule(session.accessToken, version);
      await refresh(session.accessToken);
      setSelectedVersion(version);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to roll back");
    } finally {
      setBusy(false);
    }
  }

  const activeRule = rules.find((r) => r.active);

  const versionColumns: Column<AdminScoringRule>[] = [
    {
      key: "version",
      header: "Version",
      sortable: true,
      render: (r) => (
        <span className={cn("font-mono text-sm", r.version === selectedVersion ? "text-teal-300 font-bold" : "text-white/80")}>
          {r.version}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) =>
        r.active ? (
          <StatusBadge label="Active" variant="emerald" pulse />
        ) : r.published_at ? (
          <StatusBadge label="Published" variant="indigo" />
        ) : (
          <StatusBadge label="Draft" variant="neutral" />
        ),
    },
    {
      key: "published_at",
      header: "Published",
      render: (r) => <span className="text-xs text-white/50">{formatRelativeTime(r.published_at)}</span>,
    },
    {
      key: "created_by",
      header: "Created By",
      render: (r) => <span className="text-xs font-mono text-white/50">{r.created_by ?? "system"}</span>,
    },
  ];

  if (loading) return <EditorSkeleton />;

  return (
    <div className="space-y-6">
      {error && <ErrorBanner message={error} />}

      {rules.length === 0 ? (
        <GlassCard className="p-8 text-center text-sm text-white/50">No scoring_rules versions found.</GlassCard>
      ) : (
        <>
          <div>
            <p className="mb-2 text-xs font-mono uppercase tracking-wider text-white/40">
              Versions {activeRule && <span className="text-teal-400">· {activeRule.version} active</span>}
            </p>
            <DataTable
              columns={versionColumns}
              data={rules}
              searchable={false}
              pageSize={5}
              onRowClick={(r) => selectVersion(r.version)}
              emptyMessage="No versions found."
            />
          </div>

          {selected && (
            <GlassCard variant="glow" className="p-6 space-y-5">
              <div className="flex items-center justify-between pb-4 border-b border-white/[0.08]">
                <h3 className="font-bold text-base text-white">Weight editor — {selected.version}</h3>
              </div>

              {Object.entries(editedWeights).map(([group, weights]) => (
                <div key={group}>
                  <p className="text-xs font-mono font-medium uppercase tracking-wide text-teal-400/80">
                    {group.replace(/_/g, " ")}
                  </p>
                  <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {Object.entries(weights).map(([key, value]) =>
                      typeof value === "object" ? (
                        <div key={key} className="col-span-full">
                          <p className={labelCls}>{key.replace(/_/g, " ")}</p>
                          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                            {Object.entries(value).map(([subKey, subValue]) => (
                              <div key={subKey}>
                                <label className={subLabelCls} htmlFor={`${group}-${key}-${subKey}`}>
                                  {subKey}
                                </label>
                                <input
                                  id={`${group}-${key}-${subKey}`}
                                  type="number"
                                  step="0.01"
                                  className={inputCls}
                                  value={subValue}
                                  disabled={locked}
                                  onChange={(e) => updateWeight(group, key, e.target.value, subKey)}
                                />
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : (
                        <div key={key}>
                          <label className={labelCls} htmlFor={`${group}-${key}`}>
                            {key.replace(/_/g, " ")}
                          </label>
                          <input
                            id={`${group}-${key}`}
                            type="number"
                            step="0.01"
                            className={inputCls}
                            value={value}
                            disabled={locked}
                            onChange={(e) => updateWeight(group, key, e.target.value)}
                          />
                        </div>
                      ),
                    )}
                  </div>
                </div>
              ))}

              {locked && (
                <p className="text-xs text-white/40">
                  Published versions are immutable (BR-018) — edit these values under a new version name below instead.
                </p>
              )}

              <form onSubmit={handleCreateDraft} className="flex items-end gap-2 border-t border-white/[0.08] pt-4">
                <div className="flex-1">
                  <label className={labelCls} htmlFor="new-version">
                    Save edited weights as new version
                  </label>
                  <input
                    id="new-version"
                    className={inputCls}
                    placeholder="e.g. v3"
                    value={newDraftName}
                    onChange={(e) => setNewDraftName(e.target.value)}
                  />
                </div>
                <button type="submit" disabled={busy || !newDraftName.trim()} className={secondaryBtn}>
                  <Plus className="h-3.5 w-3.5" />
                  New Version
                </button>
              </form>

              <div className="flex flex-wrap gap-2 border-t border-white/[0.08] pt-4">
                <button className={secondaryBtn} disabled={busy} onClick={handleSimulate}>
                  <PlayCircle className="h-3.5 w-3.5" />
                  Simulate on sample trends
                </button>
                {!selected.active &&
                  (selected.published_at ? (
                    <button className={amberBtn} disabled={busy} onClick={() => handleRollback(selected.version)}>
                      <RotateCcw className="h-3.5 w-3.5" />
                      Rollback to {selected.version}
                    </button>
                  ) : (
                    <button className={primaryBtn} disabled={busy} onClick={handlePublish}>
                      <UploadCloud className="h-3.5 w-3.5" />
                      Publish
                    </button>
                  ))}
              </div>
            </GlassCard>
          )}

          {simulateRows && (
            <div>
              <p className="mb-2 text-xs font-mono uppercase tracking-wider text-white/40">Simulation results</p>
              <DataTable
                columns={[
                  { key: "trend_name", header: "Trend", sortable: true, render: (r) => <span className="text-sm text-white/90">{r.trend_name}</span> },
                  {
                    key: "trend_strength",
                    header: "Strength (current → sim)",
                    render: (r) => <DiffCell current={r.current_trend_strength} simulated={r.simulated_trend_strength} />,
                  },
                  {
                    key: "client_relevance",
                    header: "Relevance (current → sim)",
                    render: (r) => <DiffCell current={r.current_client_relevance} simulated={r.simulated_client_relevance} />,
                  },
                ]}
                data={simulateRows}
                searchable={false}
                pageSize={10}
                emptyMessage="No scored trends available to sample yet."
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}

function ForecastRulesPanel({ session }: { session: Session }) {
  const [rules, setRules] = useState<AdminForecastRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [selectedVersion, setSelectedVersion] = useState<string | null>(null);
  const [edited, setEdited] = useState<AdminForecastRule["params_json"] | null>(null);
  const [newDraftName, setNewDraftName] = useState("");
  const [simulateRows, setSimulateRows] = useState<ForecastSimulateRow[] | null>(null);

  async function refresh(token: string) {
    const rows = await listForecastRules(token);
    setRules(rows);
    return rows;
  }

  useEffect(() => {
    let cancelled = false;
    refresh(session.accessToken)
      .then((rows) => {
        if (cancelled) return;
        const active = rows.find((r) => r.active) ?? rows[0];
        if (active) {
          setSelectedVersion(active.version);
          setEdited(structuredClone(active.params_json));
        }
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load forecast rules"))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
     
  }, [session]);

  const selected = rules.find((r) => r.version === selectedVersion) ?? null;
  const locked = !!selected && (selected.active || !!selected.published_at);

  function selectVersion(version: string) {
    const rule = rules.find((r) => r.version === version);
    setSelectedVersion(version);
    setSimulateRows(null);
    if (rule) setEdited(structuredClone(rule.params_json));
  }

  function updateDemandSignalWeight(key: keyof AdminForecastRule["params_json"]["demand_signal"], value: string) {
    const num = Number(value);
    const safeNum = Number.isFinite(num) ? num : 0;
    setEdited((prev) => (prev ? { ...prev, demand_signal: { ...prev.demand_signal, [key]: safeNum } } : prev));
  }

  function updateLifecycleMultiplier(stage: string, value: string) {
    const num = Number(value);
    const safeNum = Number.isFinite(num) ? num : 0;
    setEdited((prev) =>
      prev
        ? {
            ...prev,
            demand_signal: {
              ...prev.demand_signal,
              lifecycle_multiplier: { ...prev.demand_signal.lifecycle_multiplier, [stage]: safeNum },
            },
          }
        : prev,
    );
  }

  function updateConfidenceGate(value: string) {
    const num = Number(value);
    setEdited((prev) => (prev ? { ...prev, confidence_gate: Number.isFinite(num) ? num : 0 } : prev));
  }

  function updateExternalAdjustment(
    key: keyof AdminForecastRule["params_json"]["purchase_recommendation_external_adjustment"],
    value: string,
  ) {
    const num = Number(value);
    const safeNum = Number.isFinite(num) ? num : 0;
    setEdited((prev) =>
      prev
        ? { ...prev, purchase_recommendation_external_adjustment: { ...prev.purchase_recommendation_external_adjustment, [key]: safeNum } }
        : prev,
    );
  }

  async function handleCreateDraft(e: React.FormEvent) {
    e.preventDefault();
    if (!newDraftName.trim() || !edited) return;
    setBusy(true);
    setError(null);
    try {
      const created = await createForecastRuleDraft(session.accessToken, { version: newDraftName.trim(), params_json: edited });
      await refresh(session.accessToken);
      setSelectedVersion(created.version);
      setNewDraftName("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create version");
    } finally {
      setBusy(false);
    }
  }

  async function handleSimulate() {
    if (!selectedVersion) return;
    setBusy(true);
    setError(null);
    try {
      setSimulateRows(await simulateForecastRule(session.accessToken, selectedVersion));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to simulate");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublish() {
    if (!selectedVersion) return;
    setBusy(true);
    setError(null);
    try {
      await publishForecastRule(session.accessToken, selectedVersion);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to publish");
    } finally {
      setBusy(false);
    }
  }

  async function handleRollback(version: string) {
    setBusy(true);
    setError(null);
    try {
      await rollbackForecastRule(session.accessToken, version);
      await refresh(session.accessToken);
      setSelectedVersion(version);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to roll back");
    } finally {
      setBusy(false);
    }
  }

  const activeRule = rules.find((r) => r.active);

  const versionColumns: Column<AdminForecastRule>[] = [
    {
      key: "version",
      header: "Version",
      sortable: true,
      render: (r) => (
        <span className={cn("font-mono text-sm", r.version === selectedVersion ? "text-teal-300 font-bold" : "text-white/80")}>
          {r.version}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) =>
        r.active ? (
          <StatusBadge label="Active" variant="emerald" pulse />
        ) : r.published_at ? (
          <StatusBadge label="Published" variant="indigo" />
        ) : (
          <StatusBadge label="Draft" variant="neutral" />
        ),
    },
    {
      key: "published_at",
      header: "Published",
      render: (r) => <span className="text-xs text-white/50">{formatRelativeTime(r.published_at)}</span>,
    },
    {
      key: "created_by",
      header: "Created By",
      render: (r) => <span className="text-xs font-mono text-white/50">{r.created_by ?? "system"}</span>,
    },
  ];

  if (loading) return <EditorSkeleton />;

  return (
    <div className="space-y-6">
      <p className="text-xs text-white/40">
        docs/FORECASTING_ENGINE_PLAN.md §3.2&apos;s Phase-1 DemandSignal formula — a transparent weighted sum, not a
        trained model yet.
      </p>

      {error && <ErrorBanner message={error} />}

      {rules.length === 0 || !edited ? (
        <GlassCard className="p-8 text-center text-sm text-white/50">No forecast_rules versions found.</GlassCard>
      ) : (
        <>
          <div>
            <p className="mb-2 text-xs font-mono uppercase tracking-wider text-white/40">
              Versions {activeRule && <span className="text-teal-400">· {activeRule.version} active</span>}
            </p>
            <DataTable
              columns={versionColumns}
              data={rules}
              searchable={false}
              pageSize={5}
              onRowClick={(r) => selectVersion(r.version)}
              emptyMessage="No versions found."
            />
          </div>

          <GlassCard variant="glow" className="p-6 space-y-5">
            <div className="flex items-center justify-between pb-4 border-b border-white/[0.08]">
              <h3 className="font-bold text-base text-white">Weight editor — {selected?.version}</h3>
            </div>

            <div>
              <p className="text-xs font-mono font-medium uppercase tracking-wide text-teal-400/80">demand signal</p>
              <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
                {(
                  [
                    ["opportunity_weight", edited.demand_signal.opportunity_weight],
                    ["search_volume_growth_weight", edited.demand_signal.search_volume_growth_weight],
                    ["category_popularity_weight", edited.demand_signal.category_popularity_weight],
                    ["lifecycle_weight", edited.demand_signal.lifecycle_weight],
                  ] as const
                ).map(([key, value]) => (
                  <div key={key}>
                    <label className={labelCls} htmlFor={`demand-signal-${key}`}>
                      {key.replace(/_/g, " ")}
                    </label>
                    <input
                      id={`demand-signal-${key}`}
                      type="number"
                      step="0.01"
                      className={inputCls}
                      value={value}
                      disabled={locked}
                      onChange={(e) => updateDemandSignalWeight(key, e.target.value)}
                    />
                  </div>
                ))}
                <div className="col-span-full">
                  <p className={labelCls}>lifecycle multiplier</p>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {Object.entries(edited.demand_signal.lifecycle_multiplier).map(([stage, value]) => (
                      <div key={stage}>
                        <label className={subLabelCls} htmlFor={`lifecycle-${stage}`}>
                          {stage}
                        </label>
                        <input
                          id={`lifecycle-${stage}`}
                          type="number"
                          step="0.01"
                          className={inputCls}
                          value={value}
                          disabled={locked}
                          onChange={(e) => updateLifecycleMultiplier(stage, e.target.value)}
                        />
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>

            <div>
              <p className="text-xs font-mono font-medium uppercase tracking-wide text-teal-400/80">confidence gate</p>
              <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
                <div>
                  <label className={labelCls} htmlFor="confidence-gate">
                    confidence gate (mirrors BR-004)
                  </label>
                  <input
                    id="confidence-gate"
                    type="number"
                    step="1"
                    className={inputCls}
                    value={edited.confidence_gate}
                    disabled={locked}
                    onChange={(e) => updateConfidenceGate(e.target.value)}
                  />
                </div>
              </div>
            </div>

            <div>
              <p className="text-xs font-mono font-medium uppercase tracking-wide text-teal-400/80">
                purchase recommendation external adjustment
              </p>
              <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
                {(
                  [
                    ["weight", edited.purchase_recommendation_external_adjustment.weight],
                    ["min_multiplier", edited.purchase_recommendation_external_adjustment.min_multiplier],
                    ["max_multiplier", edited.purchase_recommendation_external_adjustment.max_multiplier],
                  ] as const
                ).map(([key, value]) => (
                  <div key={key}>
                    <label className={labelCls} htmlFor={`external-adjustment-${key}`}>
                      {key.replace(/_/g, " ")}
                    </label>
                    <input
                      id={`external-adjustment-${key}`}
                      type="number"
                      step="0.01"
                      className={inputCls}
                      value={value}
                      disabled={locked}
                      onChange={(e) => updateExternalAdjustment(key, e.target.value)}
                    />
                  </div>
                ))}
              </div>
            </div>

            {locked && (
              <p className="text-xs text-white/40">
                Published versions are immutable (BR-018) — edit these values under a new version name below instead.
              </p>
            )}

            <form onSubmit={handleCreateDraft} className="flex items-end gap-2 border-t border-white/[0.08] pt-4">
              <div className="flex-1">
                <label className={labelCls} htmlFor="new-forecast-version">
                  Save edited weights as new version
                </label>
                <input
                  id="new-forecast-version"
                  className={inputCls}
                  placeholder="e.g. v2"
                  value={newDraftName}
                  onChange={(e) => setNewDraftName(e.target.value)}
                />
              </div>
              <button type="submit" disabled={busy || !newDraftName.trim()} className={secondaryBtn}>
                <Plus className="h-3.5 w-3.5" />
                New Version
              </button>
            </form>

            <div className="flex flex-wrap gap-2 border-t border-white/[0.08] pt-4">
              <button className={secondaryBtn} disabled={busy} onClick={handleSimulate}>
                <PlayCircle className="h-3.5 w-3.5" />
                Simulate on sample signals
              </button>
              {selected &&
                !selected.active &&
                (selected.published_at ? (
                  <button className={amberBtn} disabled={busy} onClick={() => handleRollback(selected.version)}>
                    <RotateCcw className="h-3.5 w-3.5" />
                    Rollback to {selected.version}
                  </button>
                ) : (
                  <button className={primaryBtn} disabled={busy} onClick={handlePublish}>
                    <UploadCloud className="h-3.5 w-3.5" />
                    Publish
                  </button>
                ))}
            </div>
          </GlassCard>

          {simulateRows && (
            <div>
              <p className="mb-2 text-xs font-mono uppercase tracking-wider text-white/40">Simulation results</p>
              <DataTable
                columns={[
                  { key: "product_id", header: "Product", sortable: true, render: (r) => <span className="font-mono text-xs text-white/90">{r.product_id}</span> },
                  {
                    key: "demand_signal",
                    header: "Demand Signal (current → sim)",
                    render: (r) => <DiffCell current={r.current_demand_signal} simulated={r.simulated_demand_signal} />,
                  },
                ]}
                data={simulateRows}
                searchable={false}
                pageSize={10}
                emptyMessage="No product-level demand signals available to sample yet."
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}
