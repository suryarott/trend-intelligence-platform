"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import {
  AdminForecastRule,
  AdminScoringRule,
  createForecastRuleDraft,
  createScoringRuleDraft,
  ForecastSimulateRow,
  listForecastRules,
  listScoringRules,
  publishForecastRule,
  publishScoringRule,
  rollbackForecastRule,
  rollbackScoringRule,
  simulateForecastRule,
  SimulateRow,
  simulateScoringRule,
} from "@/lib/api";
import { AdminNav } from "@/components/AdminNav";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card, errorText, input, label } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);

// scoring_rules.params_json is two levels deep in practice (e.g.
// opportunity.timing_multiplier is itself a {lifecycle_stage: number}
// lookup table, not a plain number like every other weight) — this type
// and the recursive renderer/updater below handle both shapes rather than
// assuming every group is flat.
type WeightValue = number | Record<string, number>;
type WeightGroup = Record<string, WeightValue>;
type WeightParams = Record<string, WeightGroup>;

/** §27.22 Admin Rules/Scoring Management — "Scoring Rules v2.3 (active)
 * [+ New Version]", weight editor, "[Simulate on sample trends] [Publish]
 * [Rollback to v2.2]".
 *
 * Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md §5) extends this SAME screen
 * to also manage forecast_rules — a tab switcher below, not a second
 * route, per that sprint's own "same UI pattern, not a new screen"
 * instruction. ForecastRulesPanel is its own component rather than a
 * generalization of ScoringRulesPanel's recursive renderer: forecast_rules'
 * params_json mixes a nested weight group with a bare top-level scalar
 * (confidence_gate) and a second flat group — a shape
 * ScoringRulesPanel's "every top-level key is a weight group" assumption
 * doesn't hold for, and forcing it to hold risked breaking the
 * already-working scoring-rules editor for a shape it was never built to
 * handle.
 */
export default function AdminRulesPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"scoring" | "forecast">("scoring");

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    setLoading(false);
  }, [router]);

  if (!session) return null;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-3xl px-6 py-10">
        <div className="flex items-center gap-1 border-b border-neutral-200">
          {(["scoring", "forecast"] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${
                tab === t ? "border-neutral-900 text-neutral-900" : "border-transparent text-neutral-500 hover:text-neutral-700"
              }`}
            >
              {t === "scoring" ? "Scoring Rules" : "Forecast Rules"}
            </button>
          ))}
        </div>

        {loading ? (
          <p className="mt-6 text-sm text-neutral-500">Loading...</p>
        ) : tab === "scoring" ? (
          <ScoringRulesPanel session={session} />
        ) : (
          <ForecastRulesPanel session={session} />
        )}
      </div>
    </main>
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
    refresh(session.accessToken)
      .then((rows) => {
        const active = rows.find((r) => r.active) ?? rows[0];
        if (active) {
          setSelectedVersion(active.version);
          setEditedWeights(structuredClone(active.params_json));
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load scoring rules"))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selected = rules.find((r) => r.version === selectedVersion) ?? null;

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
      setError(err instanceof Error ? err.message : "Failed to create version");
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
      setError(err instanceof Error ? err.message : "Failed to simulate");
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
      setError(err instanceof Error ? err.message : "Failed to publish");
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
      setError(err instanceof Error ? err.message : "Failed to roll back");
    } finally {
      setBusy(false);
    }
  }

  const activeRule = rules.find((r) => r.active);

  return (
    <>
      <div className="mt-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">
          Scoring Rules {activeRule && <span className="text-base font-normal text-neutral-500">{activeRule.version} (active)</span>}
        </h1>
      </div>

      {error && <p className={`${errorText} mt-4`}>{error}</p>}

      {loading ? (
        <p className="mt-6 text-sm text-neutral-500">Loading...</p>
      ) : (
        <>
          <div className="mt-6 flex flex-wrap items-end gap-3">
            <div>
              <label className={label} htmlFor="version-select">
                Version
              </label>
              <select
                id="version-select"
                className={input}
                value={selectedVersion ?? ""}
                onChange={(e) => selectVersion(e.target.value)}
              >
                {rules.map((r) => (
                  <option key={r.id} value={r.version}>
                    {r.version} {r.active ? "(active)" : r.published_at ? "" : "(draft)"}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {selected && (
            <div className={`${card} mt-6`}>
              <p className="text-sm font-medium text-neutral-700">Weight editor — {selected.version}</p>
              {Object.entries(editedWeights).map(([group, weights]) => (
                <div key={group} className="mt-4">
                  <p className="text-xs font-medium uppercase tracking-wide text-neutral-400">{group.replace(/_/g, " ")}</p>
                  <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {Object.entries(weights).map(([key, value]) =>
                      typeof value === "object" ? (
                        <div key={key} className="col-span-full">
                          <p className={label}>{key.replace(/_/g, " ")}</p>
                          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                            {Object.entries(value).map(([subKey, subValue]) => (
                              <div key={subKey}>
                                <label className="mb-1 block text-xs text-neutral-500" htmlFor={`${group}-${key}-${subKey}`}>
                                  {subKey}
                                </label>
                                <input
                                  id={`${group}-${key}-${subKey}`}
                                  type="number"
                                  step="0.01"
                                  className={input}
                                  value={subValue}
                                  disabled={selected.active || !!selected.published_at}
                                  onChange={(e) => updateWeight(group, key, e.target.value, subKey)}
                                />
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : (
                        <div key={key}>
                          <label className={label} htmlFor={`${group}-${key}`}>
                            {key.replace(/_/g, " ")}
                          </label>
                          <input
                            id={`${group}-${key}`}
                            type="number"
                            step="0.01"
                            className={input}
                            value={value}
                            disabled={selected.active || !!selected.published_at}
                            onChange={(e) => updateWeight(group, key, e.target.value)}
                          />
                        </div>
                      ),
                    )}
                  </div>
                </div>
              ))}

              {(selected.active || selected.published_at) && (
                <p className="mt-3 text-xs text-neutral-400">
                  Published versions are immutable (BR-018) — edit these values under a new version name below instead.
                </p>
              )}

              <form onSubmit={handleCreateDraft} className="mt-4 flex items-end gap-2 border-t border-neutral-100 pt-4">
                <div className="flex-1">
                  <label className={label} htmlFor="new-version">
                    Save edited weights as new version
                  </label>
                  <input
                    id="new-version"
                    className={input}
                    placeholder="e.g. v3"
                    value={newDraftName}
                    onChange={(e) => setNewDraftName(e.target.value)}
                  />
                </div>
                <button type="submit" disabled={busy || !newDraftName.trim()} className={buttonSecondary}>
                  + New Version
                </button>
              </form>

              <div className="mt-4 flex flex-wrap gap-2 border-t border-neutral-100 pt-4">
                <button className={buttonSecondary} disabled={busy} onClick={handleSimulate}>
                  Simulate on sample trends
                </button>
                {!selected.active &&
                  (selected.published_at ? (
                    <button className={button} disabled={busy} onClick={() => handleRollback(selected.version)}>
                      Rollback to {selected.version}
                    </button>
                  ) : (
                    <button className={button} disabled={busy} onClick={handlePublish}>
                      Publish
                    </button>
                  ))}
              </div>
            </div>
          )}

          {simulateRows && (
            <div className={`${card} mt-4`}>
              <p className="text-sm font-medium text-neutral-700">Simulation results</p>
              {simulateRows.length === 0 ? (
                <p className="mt-2 text-sm text-neutral-500">No scored trends available to sample yet.</p>
              ) : (
                <table className="mt-2 w-full text-left text-sm">
                  <thead className="text-neutral-500">
                    <tr>
                      <th className="py-1 font-medium">Trend</th>
                      <th className="py-1 font-medium">Strength (current → sim)</th>
                      <th className="py-1 font-medium">Relevance (current → sim)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {simulateRows.map((row) => (
                      <tr key={`${row.trend_id}-${row.organization_id}`} className="border-t border-neutral-100">
                        <td className="py-1.5">{row.trend_name}</td>
                        <td className="py-1.5">
                          {row.current_trend_strength.toFixed(1)} → {row.simulated_trend_strength.toFixed(1)}
                        </td>
                        <td className="py-1.5">
                          {row.current_client_relevance.toFixed(1)} → {row.simulated_client_relevance.toFixed(1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </>
      )}
    </>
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
    refresh(session.accessToken)
      .then((rows) => {
        const active = rows.find((r) => r.active) ?? rows[0];
        if (active) {
          setSelectedVersion(active.version);
          setEdited(structuredClone(active.params_json));
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load forecast rules"))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
        ? { ...prev, demand_signal: { ...prev.demand_signal, lifecycle_multiplier: { ...prev.demand_signal.lifecycle_multiplier, [stage]: safeNum } } }
        : prev,
    );
  }

  function updateConfidenceGate(value: string) {
    const num = Number(value);
    setEdited((prev) => (prev ? { ...prev, confidence_gate: Number.isFinite(num) ? num : 0 } : prev));
  }

  function updateExternalAdjustment(key: keyof AdminForecastRule["params_json"]["purchase_recommendation_external_adjustment"], value: string) {
    const num = Number(value);
    const safeNum = Number.isFinite(num) ? num : 0;
    setEdited((prev) =>
      prev ? { ...prev, purchase_recommendation_external_adjustment: { ...prev.purchase_recommendation_external_adjustment, [key]: safeNum } } : prev,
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
      setError(err instanceof Error ? err.message : "Failed to create version");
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
      setError(err instanceof Error ? err.message : "Failed to simulate");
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
      setError(err instanceof Error ? err.message : "Failed to publish");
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
      setError(err instanceof Error ? err.message : "Failed to roll back");
    } finally {
      setBusy(false);
    }
  }

  const activeRule = rules.find((r) => r.active);

  return (
    <>
      <div className="mt-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">
          Forecast Rules {activeRule && <span className="text-base font-normal text-neutral-500">{activeRule.version} (active)</span>}
        </h1>
      </div>
      <p className="mt-1 text-xs text-neutral-500">
        docs/FORECASTING_ENGINE_PLAN.md §3.2&apos;s Phase-1 DemandSignal formula — a transparent weighted sum, not a
        trained model yet.
      </p>

      {error && <p className={`${errorText} mt-4`}>{error}</p>}

      {loading ? (
        <p className="mt-6 text-sm text-neutral-500">Loading...</p>
      ) : rules.length === 0 || !edited ? (
        <p className="mt-6 text-sm text-neutral-500">No forecast_rules versions found.</p>
      ) : (
        <>
          <div className="mt-6 flex flex-wrap items-end gap-3">
            <div>
              <label className={label} htmlFor="forecast-version-select">
                Version
              </label>
              <select
                id="forecast-version-select"
                className={input}
                value={selectedVersion ?? ""}
                onChange={(e) => selectVersion(e.target.value)}
              >
                {rules.map((r) => (
                  <option key={r.id} value={r.version}>
                    {r.version} {r.active ? "(active)" : r.published_at ? "" : "(draft)"}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className={`${card} mt-6`}>
            <p className="text-sm font-medium text-neutral-700">Weight editor — {selected?.version}</p>

            <p className="mt-4 text-xs font-medium uppercase tracking-wide text-neutral-400">demand signal</p>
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
                  <label className={label} htmlFor={`demand-signal-${key}`}>
                    {key.replace(/_/g, " ")}
                  </label>
                  <input
                    id={`demand-signal-${key}`}
                    type="number"
                    step="0.01"
                    className={input}
                    value={value}
                    disabled={locked}
                    onChange={(e) => updateDemandSignalWeight(key, e.target.value)}
                  />
                </div>
              ))}
              <div className="col-span-full">
                <p className={label}>lifecycle multiplier</p>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {Object.entries(edited.demand_signal.lifecycle_multiplier).map(([stage, value]) => (
                    <div key={stage}>
                      <label className="mb-1 block text-xs text-neutral-500" htmlFor={`lifecycle-${stage}`}>
                        {stage}
                      </label>
                      <input
                        id={`lifecycle-${stage}`}
                        type="number"
                        step="0.01"
                        className={input}
                        value={value}
                        disabled={locked}
                        onChange={(e) => updateLifecycleMultiplier(stage, e.target.value)}
                      />
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <p className="mt-4 text-xs font-medium uppercase tracking-wide text-neutral-400">confidence gate</p>
            <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3">
              <div>
                <label className={label} htmlFor="confidence-gate">
                  confidence gate (mirrors BR-004)
                </label>
                <input
                  id="confidence-gate"
                  type="number"
                  step="1"
                  className={input}
                  value={edited.confidence_gate}
                  disabled={locked}
                  onChange={(e) => updateConfidenceGate(e.target.value)}
                />
              </div>
            </div>

            <p className="mt-4 text-xs font-medium uppercase tracking-wide text-neutral-400">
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
                  <label className={label} htmlFor={`external-adjustment-${key}`}>
                    {key.replace(/_/g, " ")}
                  </label>
                  <input
                    id={`external-adjustment-${key}`}
                    type="number"
                    step="0.01"
                    className={input}
                    value={value}
                    disabled={locked}
                    onChange={(e) => updateExternalAdjustment(key, e.target.value)}
                  />
                </div>
              ))}
            </div>

            {locked && (
              <p className="mt-3 text-xs text-neutral-400">
                Published versions are immutable (BR-018) — edit these values under a new version name below instead.
              </p>
            )}

            <form onSubmit={handleCreateDraft} className="mt-4 flex items-end gap-2 border-t border-neutral-100 pt-4">
              <div className="flex-1">
                <label className={label} htmlFor="new-forecast-version">
                  Save edited weights as new version
                </label>
                <input
                  id="new-forecast-version"
                  className={input}
                  placeholder="e.g. v2"
                  value={newDraftName}
                  onChange={(e) => setNewDraftName(e.target.value)}
                />
              </div>
              <button type="submit" disabled={busy || !newDraftName.trim()} className={buttonSecondary}>
                + New Version
              </button>
            </form>

            <div className="mt-4 flex flex-wrap gap-2 border-t border-neutral-100 pt-4">
              <button className={buttonSecondary} disabled={busy} onClick={handleSimulate}>
                Simulate on sample signals
              </button>
              {selected && !selected.active &&
                (selected.published_at ? (
                  <button className={button} disabled={busy} onClick={() => handleRollback(selected.version)}>
                    Rollback to {selected.version}
                  </button>
                ) : (
                  <button className={button} disabled={busy} onClick={handlePublish}>
                    Publish
                  </button>
                ))}
            </div>
          </div>

          {simulateRows && (
            <div className={`${card} mt-4`}>
              <p className="text-sm font-medium text-neutral-700">Simulation results</p>
              {simulateRows.length === 0 ? (
                <p className="mt-2 text-sm text-neutral-500">No product-level demand signals available to sample yet.</p>
              ) : (
                <table className="mt-2 w-full text-left text-sm">
                  <thead className="text-neutral-500">
                    <tr>
                      <th className="py-1 font-medium">Product</th>
                      <th className="py-1 font-medium">Demand Signal (current → sim)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {simulateRows.map((row) => (
                      <tr key={`${row.product_id}-${row.trend_id ?? "fallback"}`} className="border-t border-neutral-100">
                        <td className="py-1.5">{row.product_id}</td>
                        <td className="py-1.5">
                          {row.current_demand_signal.toFixed(1)} → {row.simulated_demand_signal.toFixed(1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </>
      )}
    </>
  );
}
