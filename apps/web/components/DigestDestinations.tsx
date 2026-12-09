"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AlertCircle, MessageSquare, Send, Trash2 } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { MARKET } from "@/lib/market";
import {
  ApiError,
  DeliveryOutcome,
  DigestDestination,
  DigestDestinationKind,
  addDigestDestination,
  listDigestDestinations,
  removeDigestDestination,
  testDigestDestination,
} from "@/lib/api";

export const KIND_LABEL: Record<DigestDestinationKind, string> = { slack: "Slack", whatsapp: "WhatsApp" };
const PLACEHOLDER: Record<DigestDestinationKind, string> = {
  slack: "https://hooks.slack.com/services/…",
  whatsapp: MARKET.code === "IN" ? "+91 98765 43210" : "+1 415 555 0123",
};
const SLACK_HELP_URL = "https://api.slack.com/messaging/webhooks";
const EDITOR_ROLES = ["client_admin", "client_manager"];
const KINDS: DigestDestinationKind[] = ["slack", "whatsapp"];

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

/** One "add" row: a target for one kind of destination. WhatsApp is the user's own number and needs their consent. */
function AddForm({ kind, busy, onAdd }: { kind: DigestDestinationKind; busy: boolean; onAdd: (kind: DigestDestinationKind, target: string, consent: boolean) => Promise<boolean> }) {
  const [target, setTarget] = useState("");
  const [consent, setConsent] = useState(false);
  const needsConsent = kind === "whatsapp";
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await onAdd(kind, target.trim(), consent)) {
      setTarget("");
      setConsent(false);
    }
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2 text-xs">
      <div className="grow min-w-[16rem]">
        <label htmlFor={`digest-${kind}`} className="block text-white/60 mb-1">
          {kind === "slack" ? "Slack incoming webhook" : "Your WhatsApp number, with country code"}
        </label>
        <input
          id={`digest-${kind}`}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
          placeholder={PLACEHOLDER[kind]}
          className="w-full rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white focus:outline-none"
        />
      </div>
      <button
        type="submit"
        disabled={busy || !target.trim() || (needsConsent && !consent)}
        className="px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-50"
      >
        Add {KIND_LABEL[kind]}
      </button>
      {needsConsent && (
        <label className="basis-full flex items-start gap-2 text-white/60">
          <input type="checkbox" className="mt-0.5 accent-teal-400" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          <span>I agree to get the weekly brief from Nexsys on WhatsApp at this number. I can remove it here at any time. Only I see it.</span>
        </label>
      )}
    </form>
  );
}

/** Where the weekly brief goes besides email: Slack channels everywhere, WhatsApp numbers where the market uses it (India). */
export function DigestDestinations({ token, role }: { token: string; role: string }) {
  const canEdit = EDITOR_ROLES.includes(role);
  const [items, setItems] = useState<DigestDestination[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<Record<string, DeliveryOutcome>>({});

  const load = useCallback(async () => {
    try {
      setItems(await listDigestDestinations(token));
    } catch (err) {
      setError(errorText(err, "Could not load where the brief is sent."));
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  const add = async (kind: DigestDestinationKind, target: string, consent: boolean): Promise<boolean> => {
    setBusy(`add-${kind}`);
    setError(null);
    try {
      const created = await addDigestDestination(token, kind === "whatsapp" ? { kind, target, consent } : { kind, target });
      setItems((prev) => [...(prev ?? []), created]);
      return true;
    } catch (err) {
      setError(errorText(err, `Could not add the ${KIND_LABEL[kind]} destination.`));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const remove = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await removeDigestDestination(token, id);
      setItems((prev) => (prev ?? []).filter((d) => d.id !== id));
    } catch (err) {
      setError(errorText(err, "Could not remove it."));
    } finally {
      setBusy(null);
    }
  };

  const test = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      const outcome = await testDigestDestination(token, id);
      setOutcomes((prev) => ({ ...prev, [id]: outcome }));
    } catch (err) {
      setError(errorText(err, "Could not send the test."));
    } finally {
      setBusy(null);
    }
  };

  return (
    <GlassCard className="p-6 space-y-4" aria-label="Also send the brief to">
      <div className="flex items-center gap-2 text-sm font-semibold text-white">
        <MessageSquare className="h-4 w-4 text-teal-400" />
        <span>Also send the brief to</span>
      </div>
      <p className="text-xs text-white/50">
        A short buy brief (this week&apos;s orders, what they cost, a link to the Buy List) goes out with the scheduled email.
        &ldquo;Make one now&rdquo; doesn&apos;t post here; use Send test.{" "}
        <a href={SLACK_HELP_URL} target="_blank" rel="noreferrer" className="text-teal-300 hover:underline">
          How to make a Slack webhook
        </a>
      </p>

      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-300">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {items && items.length > 0 && (
        <ul className="space-y-2">
          {items.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-3 rounded-xl border border-white/[0.08] px-3 py-2 text-xs">
              <span className="font-mono text-teal-300">{KIND_LABEL[d.kind]}{d.mine ? " (you)" : ""}</span>
              <span className="text-white/80">{d.hint}</span>
              {outcomes[d.id] && (
                <span className={outcomes[d.id].status === "sent" ? "text-emerald-400" : "text-rose-300"}>
                  {outcomes[d.id].status === "sent" ? "Test sent" : `Test failed: ${outcomes[d.id].error}`}
                </span>
              )}
              {(d.kind === "slack" ? canEdit : d.mine) && (
                <span className="ml-auto flex gap-2">
                  <button type="button" onClick={() => test(d.id)} disabled={busy !== null} className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] text-white disabled:opacity-50">
                    <Send className="h-3 w-3" />
                    {busy === d.id ? "Sending…" : "Send test"}
                  </button>
                  <button type="button" onClick={() => remove(d.id)} disabled={busy !== null} aria-label={`Remove ${KIND_LABEL[d.kind]} ${d.hint}`} className="px-2 py-1.5 rounded-lg bg-white/[0.04] hover:bg-rose-500/20 text-white/70 disabled:opacity-50">
                    <Trash2 className="h-3 w-3" />
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {items && items.length === 0 && <p className="text-xs text-white/40">Only email for now.</p>}

      {/* Slack channels are the organization's (editors); a WhatsApp number is each user's own, one per user. */}
      {KINDS.filter((k) => (k === "slack" ? canEdit : !(items ?? []).some((d) => d.kind === "whatsapp" && d.mine))).map((k) => (
        <AddForm key={k} kind={k} busy={busy !== null} onAdd={add} />
      ))}
    </GlassCard>
  );
}
