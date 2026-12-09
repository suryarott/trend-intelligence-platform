"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { DataTable, Column } from "@/components/DataTable";
import { StatusBadge } from "@/components/StatusBadge";
import { Bell, Plus, Trash2, X, Radio, AlertCircle } from "lucide-react";
import {
  AlertRule,
  AlertHistoryItem,
  listAlertRules,
  createAlertRule,
  updateAlertRule,
  deleteAlertRule,
  listAlertHistory,
  ApiError,
} from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { MyEmailChoice } from "@/components/MyEmailChoice";
import { formatRelativeTime } from "@/lib/utils";
import { AlertTrigger, MIN_MOVE_PCT, MIN_RANK_MOVE, MIN_UNDERCUT_PCT, PRICE_KINDS, PRICE_KIND_LABEL, PriceKind, buildRuleJson, describeRule } from "@/lib/alerts";

const CHANNEL_OPTIONS = [
  { value: "webhook", label: "Webhook (HTTP POST)" },
  { value: "email", label: "Email" },
  { value: "slack", label: "Slack channel" },
];

export default function AlertsPage() {
  const { session, ready } = useRequireSession();

  const [rules, setRules] = useState<AlertRule[]>([]);
  const [history, setHistory] = useState<AlertHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [rowBusyId, setRowBusyId] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [trigger, setTrigger] = useState<AlertTrigger>("opportunity");
  const [category, setCategory] = useState("");
  const [minOpportunity, setMinOpportunity] = useState(70);
  const [priceKinds, setPriceKinds] = useState<PriceKind[]>([...PRICE_KINDS]);
  const [undercutPct, setUndercutPct] = useState(MIN_UNDERCUT_PCT);
  const [movePct, setMovePct] = useState(MIN_MOVE_PCT);
  const [rankMove, setRankMove] = useState(5);
  const [channel, setChannel] = useState<"webhook" | "email" | "slack">("webhook");
  const [webhookUrl, setWebhookUrl] = useState("");

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([listAlertRules(session.accessToken), listAlertHistory(session.accessToken)])
      .then(([r, h]) => {
        if (cancelled) return;
        setRules(r);
        setHistory(h);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load alerts.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session]);

  if (!ready) return null;

  const resetForm = () => {
    setName("");
    setTrigger("opportunity");
    setCategory("");
    setMinOpportunity(70);
    setPriceKinds([...PRICE_KINDS]);
    setUndercutPct(MIN_UNDERCUT_PCT);
    setMovePct(MIN_MOVE_PCT);
    setChannel("webhook");
    setWebhookUrl("");
    setFormError(null);
  };

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session) return;
    setSubmitting(true);
    setFormError(null);
    try {
      if (trigger === "price_event" && priceKinds.length === 0) {
        setFormError("Pick at least one change to be told about.");
        setSubmitting(false);
        return;
      }
      const rule_json = buildRuleJson(trigger, { minOpportunity, category, priceKinds, undercutPct, movePct, rankMove });

      const created = await createAlertRule(session.accessToken, {
        name,
        rule_json,
        channel,
        webhook_url: channel === "email" ? undefined : webhookUrl,
      });
      setRules((prev) => [created, ...prev]);
      setModalOpen(false);
      resetForm();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to create alert rule.");
    } finally {
      setSubmitting(false);
    }
  };

  const toggleRule = async (rule: AlertRule) => {
    if (!session) return;
    setRowBusyId(rule.id);
    try {
      const updated = await updateAlertRule(session.accessToken, rule.id, { active: !rule.active });
      setRules((prev) => prev.map((r) => (r.id === rule.id ? updated : r)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update alert rule.");
    } finally {
      setRowBusyId(null);
    }
  };

  const handleDelete = async (rule: AlertRule) => {
    if (!session) return;
    setRowBusyId(rule.id);
    try {
      await deleteAlertRule(session.accessToken, rule.id);
      setRules((prev) => prev.filter((r) => r.id !== rule.id));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete alert rule.");
    } finally {
      setRowBusyId(null);
    }
  };

  const ruleColumns: Column<AlertRule>[] = [
    {
      key: "name",
      header: "Rule Name & Config",
      sortable: true,
      render: (r) => (
        <div className="flex items-center gap-3">
          <div className="h-8 w-8 rounded-xl bg-teal-500/10 border border-teal-500/20 flex items-center justify-center text-teal-400 shrink-0">
            <Bell className="h-4 w-4" />
          </div>
          <div>
            <span className="font-semibold text-white text-sm">{r.name}</span>
            <div className="text-[11px] text-white/40 max-w-[320px]">{describeRule(r.rule_json)}</div>
          </div>
        </div>
      ),
    },
    {
      key: "channel",
      header: "Channel",
      render: (r) => (
        <span className="text-xs font-mono font-medium px-2 py-0.5 rounded bg-white/[0.04] border border-white/[0.08] text-white/80">
          {r.channel}
        </span>
      ),
    },
    {
      key: "webhook_url",
      header: "Target",
      render: (r) => (
        <span className="text-xs font-mono text-white/60">{r.webhook_url ?? "—"}</span>
      ),
    },
    {
      key: "active",
      header: "State",
      render: (r) => (
        <button
          onClick={() => toggleRule(r)}
          disabled={rowBusyId === r.id}
          className={`px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border cursor-pointer transition-all disabled:opacity-50 ${
            r.active
              ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30"
              : "bg-white/[0.04] text-white/40 border-white/[0.08]"
          }`}
        >
          {r.active ? "ACTIVE" : "PAUSED"}
        </button>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      className: "text-right",
      render: (r) => (
        <div className="flex items-center justify-end gap-2">
          <button
            onClick={() => handleDelete(r)}
            disabled={rowBusyId === r.id}
            className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/[0.04] hover:bg-rose-500/10 text-xs text-white/80 hover:text-rose-400 font-mono transition-all disabled:opacity-50"
          >
            <Trash2 className="h-3 w-3" />
            <span>Delete</span>
          </button>
        </div>
      ),
    },
  ];

  const historyColumns: Column<AlertHistoryItem>[] = [
    {
      key: "alert_rule_id",
      header: "Rule",
      render: (h) => {
        const rule = rules.find((r) => r.id === h.alert_rule_id);
        return <span className="font-semibold text-white text-xs">{rule?.name ?? h.alert_rule_id}</span>;
      },
    },
    {
      key: "message",
      header: "Message",
      render: (h) => <span className="text-white/60 text-xs">{h.message}</span>,
    },
    {
      key: "channel",
      header: "Channel",
      render: (h) => <span className="text-xs font-mono text-white/60">{h.channel}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (h) => (
        <StatusBadge
          label={h.status}
          variant={h.status?.toLowerCase() === "sent" || h.status?.toLowerCase() === "success" ? "emerald" : "rose"}
          size="sm"
        />
      ),
    },
    {
      key: "dispatched_at",
      header: "Dispatched",
      render: (h) => <span className="text-[11px] font-mono text-white/40">{formatRelativeTime(h.dispatched_at)}</span>,
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Bell className="h-3.5 w-3.5" />
              <span>AUTOMATION ENGINE</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Alert Rules & Webhooks
            </h1>
            <p className="text-xs text-white/50">
              Configure automated notifications to email or webhook receivers on trend and opportunity changes.
            </p>
            {session && (
              <div className="mt-2">
                <MyEmailChoice token={session.accessToken} field="email_alerts" label="Email me when an email alert fires (your choice only; others choose their own)" />
              </div>
            )}
          </div>

          <button
            onClick={() => setModalOpen(true)}
            className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
          >
            <Plus className="h-4 w-4" />
            <span>Create Alert Rule</span>
          </button>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <div className="space-y-3">
            <div className="h-40 rounded-2xl bg-white/[0.03] border border-white/[0.08] animate-pulse" />
            <div className="h-32 rounded-2xl bg-white/[0.03] border border-white/[0.08] animate-pulse" />
          </div>
        ) : (
          <>
            {/* Rules Table */}
            <DataTable
              columns={ruleColumns}
              data={rules}
              searchPlaceholder="Search alert rules..."
              emptyMessage="No rules yet. Click Create Alert Rule to be emailed when something you care about changes."
            />

            {/* Dispatch History */}
            <GlassCard className="p-0 border-white/[0.08]">
              <div className="flex items-center gap-2 text-sm font-semibold text-white p-6 pb-4">
                <Radio className="h-4 w-4 text-teal-400" />
                <span>Recent Alert Dispatches</span>
              </div>
              <DataTable
                columns={historyColumns}
                data={history}
                searchable={false}
                emptyMessage="Nothing sent yet. Alerts appear here when one of your rules fires."
              />
            </GlassCard>
          </>
        )}

        {/* Create Modal */}
        {modalOpen && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md">
            <div className="w-full max-w-md rounded-2xl bg-surface-raised border border-white/[0.12] p-6 space-y-6 shadow-2xl">
              <div className="flex justify-between items-center pb-3 border-b border-white/[0.08]">
                <h3 className="font-bold text-white text-base">New Alert Rule</h3>
                <button
                  onClick={() => {
                    setModalOpen(false);
                    resetForm();
                  }}
                  className="rounded-lg p-1 text-white/40 hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <form onSubmit={handleCreateRule} className="space-y-4 text-xs">
                {formError && (
                  <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-300">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span>{formError}</span>
                  </div>
                )}

                <div>
                  <label className="block text-white/60 mb-1">Rule Name</label>
                  <input
                    type="text"
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. Breakthrough Trend Alert"
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3.5 py-2 text-sm text-white focus:outline-none focus:border-teal-400"
                  />
                </div>

                <div>
                  <label htmlFor="alert-trigger" className="block text-white/60 mb-1">Alert me when</label>
                  <select
                    id="alert-trigger"
                    value={trigger}
                    onChange={(e) => setTrigger(e.target.value as AlertTrigger)}
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white focus:outline-none"
                  >
                    <option value="opportunity" className="bg-surface-raised">A trend scores high enough for me</option>
                    <option value="demand_event" className="bg-surface-raised">A product of mine has a demand signal</option>
                    <option value="price_event" className="bg-surface-raised">The market for a product I follow changes</option>
                    <option value="rank_event" className="bg-surface-raised">My Amazon ranks move</option>
                  </select>
                  {trigger === "demand_event" && (
                    <p className="mt-1 text-[11px] text-white/40">
                      A demand signal is one of your products selling much faster than usual, searches for it climbing, a matching trend lifting demand, the
                      product about to run out before an order could arrive, or far more stock than the coming weeks need. They also appear on your Buy List and
                      product pages whether or not you set up an alert.
                    </p>
                  )}
                </div>

                {trigger === "price_event" && (
                  <fieldset className="space-y-2 rounded-xl border border-white/[0.08] p-3">
                    <legend className="px-1 text-white/60">Tell me when</legend>
                    {PRICE_KINDS.map((kind) => (
                      <label key={kind} className="flex items-center gap-2 text-white/80">
                        <input
                          type="checkbox"
                          checked={priceKinds.includes(kind)}
                          onChange={(e) => setPriceKinds((prev) => (e.target.checked ? [...prev, kind] : prev.filter((k) => k !== kind)))}
                          className="accent-teal-400"
                        />
                        <span>{PRICE_KIND_LABEL[kind]}</span>
                      </label>
                    ))}
                    <div className="grid grid-cols-2 gap-3 pt-1">
                      <label className="space-y-1">
                        <span className="block text-white/50">Undercut by at least (%)</span>
                        <input
                          type="number"
                          min={MIN_UNDERCUT_PCT}
                          value={undercutPct}
                          onChange={(e) => setUndercutPct(Number(e.target.value))}
                          className="w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-2.5 py-1.5 text-sm text-white"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="block text-white/50">Typical price moves by at least (%)</span>
                        <input
                          type="number"
                          min={MIN_MOVE_PCT}
                          value={movePct}
                          onChange={(e) => setMovePct(Number(e.target.value))}
                          className="w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-2.5 py-1.5 text-sm text-white"
                        />
                      </label>
                    </div>
                    <p className="text-[11px] text-white/40">
                      A change is only noticed from {MIN_UNDERCUT_PCT}% (undercut) and {MIN_MOVE_PCT}% (typical price), so you can ask for more, not less. They also appear on the Pricing
                      screen whether or not you set up an alert. Prices are read weekly; this only advises and never changes a price.
                    </p>
                  </fieldset>
                )}

                {trigger === "rank_event" && (
                  <div className="space-y-1">
                    <label htmlFor="rank-move" className="block text-white/60">Tell me when a rank moves at least (places)</label>
                    <input
                      id="rank-move"
                      type="number"
                      min={MIN_RANK_MOVE}
                      value={rankMove}
                      onChange={(e) => setRankMove(Number(e.target.value))}
                      className="w-full rounded-lg bg-white/[0.04] border border-white/[0.1] px-2.5 py-1.5 text-sm text-white"
                    />
                    <p className="text-[11px] text-white/40">
                      For the phrases in your Rank Tracker. You are also told when a listing gets into or drops out of the top 10, or out of the results.
                      Ranks are read about weekly; each change is sent once.
                    </p>
                  </div>
                )}

                {trigger === "opportunity" && (
                  <>
                    <div>
                      <label className="block text-white/60 mb-1">Trend Category (optional)</label>
                      <input
                        type="text"
                        value={category}
                        onChange={(e) => setCategory(e.target.value)}
                        placeholder="e.g. wellness, apparel"
                        className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3.5 py-2 text-sm text-white focus:outline-none focus:border-teal-400"
                      />
                    </div>

                    <div>
                      <label className="block text-white/60 mb-1">
                        Minimum Opportunity Score: <span className="text-teal-400 font-mono">{minOpportunity}</span>
                      </label>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={minOpportunity}
                        onChange={(e) => setMinOpportunity(Number(e.target.value))}
                        className="w-full accent-teal-400"
                      />
                    </div>
                  </>
                )}

                <div>
                  <label className="block text-white/60 mb-1">Channel</label>
                  <select
                    value={channel}
                    onChange={(e) => setChannel(e.target.value as "webhook" | "email" | "slack")}
                    className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white focus:outline-none"
                  >
                    {CHANNEL_OPTIONS.map((c) => (
                      <option key={c.value} value={c.value} className="bg-surface-raised">
                        {c.label}
                      </option>
                    ))}
                  </select>
                </div>

                {channel !== "email" && (
                  <div>
                    <label className="block text-white/60 mb-1">{channel === "slack" ? "Slack incoming webhook URL" : "Webhook URL"}</label>
                    <input
                      type="text"
                      required
                      value={webhookUrl}
                      onChange={(e) => setWebhookUrl(e.target.value)}
                      placeholder={channel === "slack" ? "https://hooks.slack.com/services/..." : "https://hooks.example.com/..."}
                      className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3.5 py-2 text-sm text-white font-mono focus:outline-none focus:border-teal-400"
                    />
                  </div>
                )}

                <div className="flex justify-end gap-2 pt-4 border-t border-white/[0.06]">
                  <button
                    type="button"
                    onClick={() => {
                      setModalOpen(false);
                      resetForm();
                    }}
                    className="px-4 py-2 rounded-xl text-white/60 hover:text-white"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={submitting}
                    className="px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold hover:bg-teal-300 disabled:opacity-50"
                  >
                    {submitting ? "Saving..." : "Save Rule"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}
