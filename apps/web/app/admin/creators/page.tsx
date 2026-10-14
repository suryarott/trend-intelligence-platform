"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Check, ExternalLink, Loader2, Plus, Users, X } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { useRequireSession } from "@/lib/session";
import {
  addTrackedCreator, ApiError, CreatorPlatform, CreatorStatus, listTrackedCreators, setTrackedCreatorStatus, TrackedCreator,
} from "@/lib/api";

const PLATFORMS: CreatorPlatform[] = ["TikTok", "Instagram", "YouTube"];
const STATUSES: { value: CreatorStatus; label: string }[] = [
  { value: "pending", label: "Waiting for review" },
  { value: "approved", label: "Tracked" },
  { value: "rejected", label: "Rejected" },
];
const PLACEHOLDER: Record<CreatorPlatform, string> = {
  TikTok: "https://www.tiktok.com/@simplysalfinds or simplysalfinds",
  Instagram: "https://www.instagram.com/teresalaucar/ or teresalaucar",
  YouTube: "https://www.youtube.com/@SheaWhitney",
};
const n = (value: number | null) => (value == null ? "—" : value.toLocaleString("en-US"));

export default function AdminCreatorsPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const token = session?.accessToken;
  const [status, setStatus] = useState<CreatorStatus>("pending");
  const [platform, setPlatform] = useState<CreatorPlatform | "">("");
  const [creators, setCreators] = useState<TrackedCreator[]>([]);
  const [counts, setCounts] = useState<Record<CreatorStatus, number>>({ pending: 0, approved: 0, rejected: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [newPlatform, setNewPlatform] = useState<CreatorPlatform>("TikTok");
  const [profile, setProfile] = useState("");
  const [name, setName] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const data = await listTrackedCreators(token, { status, platform: platform || undefined });
      setCreators(data.creators);
      setCounts(data.counts);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the creators.");
    } finally {
      setLoading(false);
    }
  }, [token, status, platform]);

  useEffect(() => { if (ready) void load(); }, [ready, load]);

  const decide = async (creator: TrackedCreator, next: CreatorStatus) => {
    if (!token) return;
    setBusy(creator.id);
    try {
      await setTrackedCreatorStatus(token, creator.id, next);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update the creator.");
    } finally {
      setBusy(null);
    }
  };

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!token || !profile.trim()) return;
    setBusy("add");
    setNotice(null);
    try {
      const added = await addTrackedCreator(token, { platform: newPlatform, profile: profile.trim(), name: name.trim() || undefined });
      setNotice(`@${added.handle} on ${added.platform} is tracked from the next weekly run.`);
      setProfile("");
      setName("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add the creator.");
    } finally {
      setBusy(null);
    }
  };

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Users className="h-3.5 w-3.5" /> CREATORS</div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white">E-commerce creators we track</h1>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-white/50">
            The newest posts of every tracked creator are read once a week, and the products they post about count towards the virality
            part of “Products with upside”. The discovery run adds creators who sell (a storefront or affiliate link, shopping words in the bio,
            TikTok Shop products) with 10,000+ followers for review; you can also add an account yourself.
          </p>
        </div>

        <GlassCard className="p-5">
          <form onSubmit={add} className="flex flex-wrap items-end gap-3 text-sm">
            <label className="space-y-1">
              <span className="block text-xs text-white/50">Platform</span>
              <select aria-label="New creator platform" value={newPlatform} onChange={(e) => setNewPlatform(e.target.value as CreatorPlatform)} className="rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-white">
                {PLATFORMS.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <label className="min-w-[260px] flex-1 space-y-1">
              <span className="block text-xs text-white/50">Profile address or handle</span>
              <input aria-label="New creator profile" value={profile} onChange={(e) => setProfile(e.target.value)} placeholder={PLACEHOLDER[newPlatform]} className="w-full rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-white placeholder:text-white/25" />
            </label>
            <label className="space-y-1">
              <span className="block text-xs text-white/50">Name (optional)</span>
              <input aria-label="New creator name" value={name} onChange={(e) => setName(e.target.value)} className="w-48 rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-white" />
            </label>
            <button type="submit" disabled={busy === "add" || !profile.trim()} className="inline-flex items-center gap-1.5 rounded-lg bg-teal-500 px-4 py-2 font-medium text-[#071016] disabled:opacity-50">
              {busy === "add" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} Add creator
            </button>
          </form>
          {notice && <p className="mt-3 text-xs text-teal-300">{notice}</p>}
        </GlassCard>

        <div className="flex flex-wrap items-center gap-2">
          {STATUSES.map((s) => (
            <button key={s.value} type="button" aria-pressed={status === s.value} onClick={() => setStatus(s.value)} className={`rounded-full border px-3 py-1.5 text-xs ${status === s.value ? "border-teal-300/40 bg-teal-400/15 text-teal-100" : "border-white/10 text-white/55 hover:text-white"}`}>
              {s.label} ({counts[s.value]})
            </button>
          ))}
          <select aria-label="Filter by platform" value={platform} onChange={(e) => setPlatform(e.target.value as CreatorPlatform | "")} className="ml-auto rounded-lg border border-white/10 bg-black/30 px-3 py-1.5 text-xs text-white">
            <option value="">All platforms</option>
            {PLATFORMS.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </div>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}
        <GlassCard className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="text-[11px] uppercase tracking-wider text-white/40">
              <tr><th className="px-4 py-3">Creator</th><th className="px-4 py-3">Followers</th><th className="px-4 py-3">Why they sell</th><th className="px-4 py-3">Last read</th><th className="px-4 py-3" /></tr>
            </thead>
            <tbody>
              {loading ? (
                <tr><td colSpan={5} className="px-4 py-6 text-white/45"><Loader2 className="inline h-4 w-4 animate-spin" /> Loading…</td></tr>
              ) : creators.length === 0 ? (
                <tr><td colSpan={5} className="px-4 py-6 text-white/45">No creators here.</td></tr>
              ) : creators.map((c) => (
                <tr key={c.id} className="border-t border-white/[0.06]">
                  <td className="px-4 py-3">
                    <a href={c.profile_url} target="_blank" rel="noopener noreferrer" className="font-medium text-white hover:text-teal-200">{c.name} <ExternalLink className="inline h-3 w-3" /></a>
                    <div className="text-[11px] text-white/40">{c.platform} · @{c.handle} · {c.source === "admin" ? "added by an admin" : "found by discovery"}</div>
                  </td>
                  <td className="px-4 py-3 font-mono text-white/80">{n(c.followers)}</td>
                  <td className="px-4 py-3 text-xs text-white/55">{c.selling_signals.join(", ") || "—"}</td>
                  <td className="px-4 py-3 text-xs text-white/45">{c.last_tracked_on ?? "not yet"}</td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex gap-2">
                      {c.status !== "approved" && <button type="button" disabled={busy === c.id} onClick={() => void decide(c, "approved")} aria-label={`Track ${c.handle}`} className="inline-flex items-center gap-1 rounded-md border border-teal-400/30 px-2 py-1 text-xs text-teal-200 disabled:opacity-40"><Check className="h-3.5 w-3.5" /> Track</button>}
                      {c.status !== "rejected" && <button type="button" disabled={busy === c.id} onClick={() => void decide(c, "rejected")} aria-label={`Reject ${c.handle}`} className="inline-flex items-center gap-1 rounded-md border border-white/10 px-2 py-1 text-xs text-white/55 disabled:opacity-40"><X className="h-3.5 w-3.5" /> Reject</button>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      </div>
    </AppShell>
  );
}
