"use client";

import React, { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { ApiError, getGoogleTop, GoogleRank, GoogleTop, updateMyOrganization } from "@/lib/api";

const FEATURE_LABELS: Record<string, string> = {
  paid: "Ads", ai_overview: "AI overview", people_also_ask: "People also ask", shopping: "Shopping", popular_products: "Popular products",
  local_pack: "Local results", featured_snippet: "Featured snippet", images: "Images", video: "Videos", top_stories: "Top stories",
};

export function featureLabel(kind: string): string {
  return FEATURE_LABELS[kind] ?? kind.replace(/_/g, " ");
}

/** The Google cell of a phrase: "#3 ▲9", "Not in top 30", "Not read yet". A site missing from the results is never rank 0. */
export function googleCell(g: GoogleRank | null | undefined): string {
  if (!g) return "Not read yet";
  if (g.rank === null) return `Not in top ${g.depth}`;
  const move = g.change ? ` ${g.change > 0 ? "▲" : "▼"}${Math.abs(g.change)}` : "";
  return `#${g.rank}${move}`;
}

/** The client's own website, which the Google column is about. Only a client admin can change it (the API refuses others). */
export function WebsiteSetting({ token, website, googleOn, onSaved }: { token: string; website: string | null; googleOn: boolean; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(website ?? "");
  const [error, setError] = useState<string | null>(null);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await updateMyOrganization(token, { website_domain: value.trim() || null });
      setEditing(false);
      onSaved();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) setError("Only an admin of your organization can change the website.");
      else if (err instanceof ApiError && err.status === 422) setError("Enter your website's domain, like example.com.");
      else setError("Could not save the website; try again.");
    }
  };
  return (
    <div className="text-xs text-white/55">
      {editing ? (
        <form onSubmit={save} className="flex flex-wrap items-center gap-2">
          <label htmlFor="website" className="text-white/70">Your website</label>
          <input id="website" value={value} onChange={(e) => setValue(e.target.value)} placeholder="example.com" maxLength={300}
                 className="rounded border border-white/10 bg-transparent px-2 py-0.5 text-white/85" />
          <button type="submit" className="rounded border border-teal-300/40 px-2 py-0.5 text-teal-200 hover:bg-teal-300/10">Save</button>
          <button type="button" onClick={() => setEditing(false)} className="text-white/45 hover:text-white">Cancel</button>
        </form>
      ) : website ? (
        <p>
          Google ranks for <span className="font-mono text-white/80">{website}</span>{" "}
          <button type="button" onClick={() => setEditing(true)} className="text-teal-300 hover:underline">Change</button>
          {!googleOn && <span className="block text-white/40">Google is read once the paid Google option is switched on (ask your admin).</span>}
        </p>
      ) : (
        <p>
          Track where your own website ranks on Google for these phrases.{" "}
          <button type="button" onClick={() => setEditing(true)} className="text-teal-300 hover:underline">Add your website</button>
        </p>
      )}
      {error && <p className="text-rose-300">{error}</p>}
    </div>
  );
}

/** Who ranks on Google's page 1 for one phrase, the client's own site marked, and what sits above the results. */
export function GoogleTopList({ token, phrase }: { token: string; phrase: string }) {
  const [top, setTop] = useState<GoogleTop | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    getGoogleTop(token, phrase).then(setTop).catch(() => setFailed(true));
  }, [token, phrase]);
  if (failed) return <p className="text-xs text-rose-300">Could not load Google&apos;s results.</p>;
  if (!top) return <Loader2 className="h-4 w-4 animate-spin text-white/40" />;
  if (!top.captured_on) return <p className="text-xs text-white/45">Not read on Google yet.</p>;
  const mineBelow = top.mine && !top.results.some((r) => r.mine) ? top.mine : null;
  return (
    <div className="space-y-1 text-[11px] text-white/60">
      <h4 className="text-xs font-semibold text-white">Who ranks on Google ({top.captured_on})</h4>
      {top.features.length > 0 && <p className="text-white/45">Also on the page: {top.features.map(featureLabel).join(", ")}.</p>}
      <ol className="space-y-0.5">
        {top.results.map((r) => (
          <li key={r.rank} className={`flex flex-wrap items-center gap-2 ${r.mine ? "text-teal-200" : ""}`}>
            <span className="tabular-nums text-white/75">#{r.rank}</span>
            <span className="font-mono text-[10px]">{r.domain}</span>
            {r.url ? <a href={r.url} target="_blank" rel="noopener noreferrer nofollow" className="min-w-0 truncate hover:underline">{r.title ?? r.url}</a>
              : <span className="min-w-0 truncate">{r.title}</span>}
            {r.mine && <span className="rounded-full bg-teal-300/10 px-1.5 text-[10px]">you</span>}
          </li>
        ))}
      </ol>
      {mineBelow && <p className="text-teal-200">Your best result: #{mineBelow.rank} ({mineBelow.domain}).</p>}
      {!top.mine && <p className="text-white/45">Your site is not in Google&apos;s top {top.depth} for this phrase.</p>}
      <p className="text-[10px] text-white/35">One sample from the country, desktop: people in other places, or signed in, may see a different page.</p>
    </div>
  );
}
