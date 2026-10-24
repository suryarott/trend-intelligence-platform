"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, createInvite, getTeam, InviteCreated, revokeInvite, Team } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { Copy, Loader2, UserPlus, Users } from "lucide-react";

const ROLE_LABEL: Record<string, string> = { client_admin: "Admin", client_manager: "Manager", viewer: "Viewer" };

/** Who is in the organisation, and invites for colleagues (an invite is a one-time link; admins only). */
export default function TeamPage() {
  const { session, ready } = useRequireSession();
  const [team, setTeam] = useState<Team | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("client_manager");
  const [created, setCreated] = useState<InviteCreated | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const isAdmin = session?.role === "client_admin";

  const load = useCallback(async () => {
    if (!session) return;
    try {
      setTeam(await getTeam(session.accessToken));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load your team.");
    }
  }, [session]);

  useEffect(() => {
    if (ready) load();
  }, [ready, load]);

  async function invite(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      setCreated(await createInvite(session.accessToken, email.trim(), role));
      setEmail("");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the invite.");
    } finally {
      setBusy(false);
    }
  }

  async function copy(link: string) {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><Users className="h-3.5 w-3.5" /><span>TEAM</span></div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white lg:text-3xl">Team</h1>
          <p className="text-xs text-white/50">Everyone in your organisation sees the same catalog, trends and buy list.</p>
        </div>

        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}

        {isAdmin && (
          <GlassCard className="space-y-3 p-5">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><UserPlus className="h-4 w-4 text-teal-300" /> Invite a colleague</h2>
            <form onSubmit={invite} className="flex flex-wrap items-end gap-2">
              <label className="min-w-0 flex-1 text-xs text-white/50">
                Email
                <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com"
                  className="mt-1 w-full rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-sm text-white focus:border-teal-400 focus:outline-none" />
              </label>
              <label className="text-xs text-white/50">
                Role
                <select value={role} onChange={(e) => setRole(e.target.value)} className="mt-1 block rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-sm text-white">
                  <option value="client_manager" className="bg-slate-900">Manager: can edit</option>
                  <option value="viewer" className="bg-slate-900">Viewer: read only</option>
                  <option value="client_admin" className="bg-slate-900">Admin: can also invite</option>
                </select>
              </label>
              <button type="submit" disabled={busy} className="inline-flex items-center gap-2 rounded-lg bg-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-teal-300 disabled:opacity-50">
                {busy && <Loader2 className="h-4 w-4 animate-spin" />} Send invite
              </button>
            </form>
            {created && (
              <div className="rounded-lg border border-teal-400/20 bg-teal-400/[0.06] p-3 text-xs text-white/70">
                <p>{created.emailed ? `Invite emailed to ${created.email}.` : `Email isn't set up, so send ${created.email} this link yourself.`} It works once and expires in 14 days.</p>
                <div className="mt-2 flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate rounded bg-black/30 px-2 py-1 text-[11px] text-teal-100">{created.link}</code>
                  <button type="button" onClick={() => copy(created.link)} className="inline-flex shrink-0 items-center gap-1 rounded border border-white/10 px-2 py-1 text-white/70 hover:text-white">
                    <Copy className="h-3.5 w-3.5" /> {copied ? "Copied" : "Copy"}
                  </button>
                </div>
              </div>
            )}
          </GlassCard>
        )}

        <GlassCard className="p-5">
          <h2 className="mb-3 text-sm font-semibold text-white">Members</h2>
          {!team ? <div className="h-16 animate-pulse rounded-lg bg-white/[0.04]" /> : (
            <ul className="divide-y divide-white/[0.05] text-sm">
              {team.members.map((m) => (
                <li key={m.email} className="flex flex-wrap justify-between gap-2 py-2">
                  <span className="text-white/85">{m.email}</span>
                  <span className="text-xs text-white/45">{ROLE_LABEL[m.role] ?? m.role}{m.status !== "active" ? ` · ${m.status}` : ""}</span>
                </li>
              ))}
            </ul>
          )}
        </GlassCard>

        {team && team.invites.length > 0 && (
          <GlassCard className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-white">Waiting to join</h2>
            <ul className="divide-y divide-white/[0.05] text-sm">
              {team.invites.map((i) => (
                <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span className="text-white/75">{i.email} <span className="text-xs text-white/40">· {ROLE_LABEL[i.role] ?? i.role} · expires {i.expires_at.slice(0, 10)}</span></span>
                  {isAdmin && (
                    <button type="button" onClick={async () => { await revokeInvite(session.accessToken, i.id).catch(() => setError("Could not revoke the invite.")); await load(); }}
                      className="rounded border border-white/10 px-2 py-1 text-xs text-white/60 hover:text-rose-300">Revoke</button>
                  )}
                </li>
              ))}
            </ul>
          </GlassCard>
        )}
      </div>
    </AppShell>
  );
}
