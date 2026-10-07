"use client";

import React, { useEffect, useState } from "react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, PlatformSwitch, listAdminSwitches, setAdminSwitch } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";

/** On/off levers that take effect at once, without a deploy. Switching one off asks for a second click. */
export function PlatformSwitches({ token }: { token: string }) {
  const [switches, setSwitches] = useState<PlatformSwitch[] | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listAdminSwitches(token)
      .then(setSwitches)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the switches."));
  }, [token]);

  const flip = async (s: PlatformSwitch) => {
    setPending(s.name);
    setError(null);
    try {
      const updated = await setAdminSwitch(token, s.name, !s.enabled);
      setSwitches((prev) => (prev ?? []).map((x) => (x.name === s.name ? updated : x)));
      setConfirming(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not change the switch.");
    } finally {
      setPending(null);
    }
  };

  if (!switches && !error) return null;
  return (
    <div className="space-y-2" aria-label="Platform switches">
      {error && <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">{error}</div>}
      {(switches ?? []).map((s) => (
        <GlassCard key={s.name} variant={s.enabled ? "default" : "glow"} className="p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-sm font-semibold text-white">{s.label}</div>
            <div className="text-xs text-white/50">
              {s.enabled ? "On." : "Off: no new analysis starts for any client; one already running finishes."}
              {s.updated_at ? ` Changed ${formatRelativeTime(s.updated_at)}.` : ""}
            </div>
          </div>
          {s.enabled && confirming !== s.name ? (
            <button onClick={() => setConfirming(s.name)} className="px-3 py-1.5 rounded-xl border border-white/[0.12] text-xs font-medium text-white/80 hover:bg-white/[0.06] cursor-pointer">
              Switch off
            </button>
          ) : s.enabled ? (
            <div className="flex gap-2">
              <button onClick={() => flip(s)} disabled={pending === s.name} className="px-3 py-1.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-xs font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-40 cursor-pointer">
                {pending === s.name ? "Switching off…" : "Yes, switch off"}
              </button>
              <button onClick={() => setConfirming(null)} className="px-3 py-1.5 rounded-xl border border-white/[0.12] text-xs text-white/60 hover:text-white cursor-pointer">
                Cancel
              </button>
            </div>
          ) : (
            <button onClick={() => flip(s)} disabled={pending === s.name} className="px-3 py-1.5 rounded-xl bg-teal-500/15 border border-teal-500/30 text-xs font-semibold text-teal-200 hover:bg-teal-500/25 disabled:opacity-40 cursor-pointer">
              {pending === s.name ? "Switching on…" : "Switch on"}
            </button>
          )}
        </GlassCard>
      ))}
    </div>
  );
}
