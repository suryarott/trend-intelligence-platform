"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AlertHistoryItem, AlertRule, createAlertRule, deleteAlertRule, listAlertHistory, listAlertRules, updateAlertRule } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card, errorText, input, label } from "@/lib/styles";

type Metric = "opportunity" | "action";

function describeRule(rule: AlertRule): string {
  const rj = rule.rule_json as Record<string, unknown>;
  if (rj.metric === "opportunity") return `"Opportunity ${rj.operator ?? ">"} ${rj.threshold}"`;
  if (rj.metric === "action") return `"New ${String(rj.equals).replace(/_/g, " ")} trend"`;
  return rule.name;
}

/** §27.13 Alerts — rule CRUD + history, driven by app/tasks/alerts.py's
 * evaluate_alerts job (runs on a schedule server-side; there's no manual
 * "run now" trigger exposed here — [NOT YET IMPLEMENTED] if that's wanted). */
export default function AlertsPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [history, setHistory] = useState<AlertHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [metric, setMetric] = useState<Metric>("opportunity");
  const [threshold, setThreshold] = useState("80");
  const [equals, setEquals] = useState("ACT_NOW");
  const [channel, setChannel] = useState<"webhook" | "email">("email");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [saving, setSaving] = useState(false);

  async function refresh(token: string) {
    const [ruleRows, historyRows] = await Promise.all([listAlertRules(token), listAlertHistory(token)]);
    setRules(ruleRows);
    setHistory(historyRows);
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load alerts"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setError(null);
    setSaving(true);
    try {
      const rule_json = metric === "opportunity" ? { metric, operator: ">", threshold: Number(threshold) } : { metric, equals };
      await createAlertRule(session.accessToken, {
        name: name || describeRuleJson(rule_json),
        rule_json,
        channel,
        webhook_url: channel === "webhook" ? webhookUrl : undefined,
      });
      setName("");
      setShowForm(false);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create alert rule");
    } finally {
      setSaving(false);
    }
  }

  function describeRuleJson(rj: Record<string, unknown>): string {
    if (rj.metric === "opportunity") return `Opportunity ${rj.operator} ${rj.threshold}`;
    return `Action = ${rj.equals}`;
  }

  async function toggleActive(rule: AlertRule) {
    if (!session) return;
    setError(null);
    try {
      await updateAlertRule(session.accessToken, rule.id, { active: !rule.active });
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update rule");
    }
  }

  async function handleDelete(rule: AlertRule) {
    if (!session) return;
    setError(null);
    try {
      await deleteAlertRule(session.accessToken, rule.id);
      await refresh(session.accessToken);
    } catch (err) {
      // A rule with existing alert_history can't be deleted yet (FK
      // RESTRICT — app/routers/alerts.py's delete_alert_rule docstring).
      setError(err instanceof Error ? err.message : "Failed to delete rule");
    }
  }

  if (!session) return null;

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Alerts</h1>
        <button className={button} onClick={() => setShowForm((v) => !v)}>
          + New Alert Rule
        </button>
      </div>

      {error && <p className={`${errorText} mt-4`}>{error}</p>}

      {showForm && (
        <form onSubmit={handleCreate} className={`${card} mt-4 space-y-3`}>
          <div>
            <label className={label} htmlFor="rule-name">
              Name (optional)
            </label>
            <input id="rule-name" className={input} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={label} htmlFor="rule-metric">
                Trigger on
              </label>
              <select id="rule-metric" className={input} value={metric} onChange={(e) => setMetric(e.target.value as Metric)}>
                <option value="opportunity">Opportunity crosses threshold</option>
                <option value="action">A trend gets a specific action</option>
              </select>
            </div>
            <div>
              <label className={label} htmlFor="rule-channel">
                Channel
              </label>
              <select id="rule-channel" className={input} value={channel} onChange={(e) => setChannel(e.target.value as "webhook" | "email")}>
                <option value="email">Email</option>
                <option value="webhook">Webhook</option>
              </select>
            </div>
          </div>
          {metric === "opportunity" ? (
            <div>
              <label className={label} htmlFor="rule-threshold">
                Opportunity &gt;
              </label>
              <input id="rule-threshold" type="number" min={0} max={100} className={input} value={threshold} onChange={(e) => setThreshold(e.target.value)} />
            </div>
          ) : (
            <div>
              <label className={label} htmlFor="rule-equals">
                Action equals
              </label>
              <select id="rule-equals" className={input} value={equals} onChange={(e) => setEquals(e.target.value)}>
                {["ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"].map((a) => (
                  <option key={a} value={a}>
                    {a.replace(/_/g, " ")}
                  </option>
                ))}
              </select>
            </div>
          )}
          {channel === "webhook" && (
            <div>
              <label className={label} htmlFor="rule-webhook">
                Webhook URL
              </label>
              <input id="rule-webhook" className={input} value={webhookUrl} onChange={(e) => setWebhookUrl(e.target.value)} placeholder="https://..." />
            </div>
          )}
          <div className="flex gap-2">
            <button type="submit" disabled={saving} className={button}>
              {saving ? "Saving..." : "Create rule"}
            </button>
            <button type="button" className={buttonSecondary} onClick={() => setShowForm(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      <section className="mt-6 space-y-2">
        {loading ? (
          <p className="text-sm text-neutral-500">Loading...</p>
        ) : rules.length === 0 ? (
          <p className="text-sm text-neutral-500">No alert rules yet.</p>
        ) : (
          rules.map((rule) => (
            <div key={rule.id} className={`${card} flex items-center justify-between`}>
              <div>
                <p className="text-sm">
                  Rule: {describeRule(rule)} -&gt; {rule.channel === "webhook" ? "Webhook" : "Email"}
                </p>
                {!rule.active && <p className="mt-0.5 text-xs text-neutral-400">Inactive</p>}
              </div>
              <div className="flex shrink-0 gap-2">
                <button className={buttonSecondary} onClick={() => toggleActive(rule)}>
                  {rule.active ? "Deactivate" : "Activate"}
                </button>
                <button className={`${buttonSecondary} text-red-600`} onClick={() => handleDelete(rule)}>
                  Del
                </button>
              </div>
            </div>
          ))
        )}
      </section>

      <section className="mt-8">
        <h2 className="text-sm font-medium text-neutral-700">History</h2>
        {history.length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">No alerts have fired yet.</p>
        ) : (
          <ul className="mt-2 space-y-1 text-sm text-neutral-600">
            {history.map((h) => (
              <li key={h.id}>
                {h.message} — {h.status} ({new Date(h.dispatched_at).toLocaleString()})
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
