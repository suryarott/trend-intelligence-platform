"use client";

import React, { useEffect, useState } from "react";
import { ExternalLink, Loader2, Newspaper } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { categoryLabel } from "@/components/ProductImage";
import { ApiError, NewsArticle, listNews } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { cn, formatRelativeTime } from "@/lib/utils";

type Tab = "mine" | "all";

export default function NewsPage() {
  const { session, ready } = useRequireSession();
  const [articles, setArticles] = useState<NewsArticle[] | null>(null);
  const [tab, setTab] = useState<Tab | null>(null); // null until we know whether any article mentions the client's products
  const [error, setError] = useState<string | null>(null);

  const token = session?.accessToken;
  useEffect(() => {
    if (!token) return;
    listNews(token)
      .then(setArticles)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load the news. Try again."));
  }, [token]);

  if (!ready) return null;

  const mine = (articles ?? []).filter((a) => a.for_you);
  const active: Tab = tab ?? (mine.length > 0 ? "mine" : "all");
  const shown = active === "mine" ? mine : articles ?? [];

  const tabButton = (key: Tab, label: string) => (
    <button
      key={key}
      onClick={() => setTab(key)}
      className={cn(
        "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
        active === key ? "bg-teal-500/15 text-teal-200" : "text-white/50 hover:text-white/80",
      )}
    >
      {label}
    </button>
  );

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Newspaper className="h-3.5 w-3.5" />
            <span>E-COMMERCE NEWS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">What is happening in e-commerce</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            Headlines from retail and e-commerce publications, refreshed through the day. Stories that name one of
            your products, or cover a category you sell in, are also listed under “For your catalogue”. Each card opens
            the publisher’s own page.
          </p>
        </div>

        {articles && mine.length > 0 && (
          <div className="flex gap-1">
            {tabButton("mine", `For your catalogue (${mine.length})`)}
            {tabButton("all", `All news (${articles.length})`)}
          </div>
        )}

        {error && <div className="text-sm text-rose-300">{error}</div>}
        {!articles && !error && (
          <div className="flex items-center gap-2 text-sm text-white/50">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading the latest headlines…
          </div>
        )}
        {articles && shown.length === 0 && (
          <GlassCard variant="subtle" className="p-6 text-sm text-white/50">
            No articles yet. Headlines appear here a few minutes after the news collector first runs.
          </GlassCard>
        )}

        <div className="grid gap-3">
          {shown.map((a) => (
            <GlassCard key={a.id} className="p-5 space-y-2">
              <div className="flex items-center justify-between gap-3 text-[11px] font-mono uppercase tracking-wider text-white/40">
                <span>{a.source}</span>
                <span>{formatRelativeTime(a.published_at)}</span>
              </div>
              <a href={a.url} target="_blank" rel="noopener noreferrer" className="block text-base font-semibold text-white hover:text-teal-300">
                {a.title}
              </a>
              {a.summary && <p className="text-sm text-white/60">{a.summary}</p>}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-1.5">
                  {a.mentions.map((m) => (
                    <span key={m} className="rounded-lg bg-teal-500/15 px-2 py-0.5 text-[11px] text-teal-200">
                      mentions {m}
                    </span>
                  ))}
                  {a.categories.map((c) => (
                    <span
                      key={c}
                      className={cn(
                        "rounded-lg px-2 py-0.5 text-[11px]",
                        a.matched_categories.includes(c) ? "bg-teal-500/15 text-teal-200" : "bg-white/[0.06] text-white/50",
                      )}
                    >
                      {categoryLabel(c)}
                    </span>
                  ))}
                </div>
                <a href={a.url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1.5 text-xs text-teal-400 hover:text-teal-300">
                  <ExternalLink className="h-3.5 w-3.5" /> Read on {a.source}
                </a>
              </div>
            </GlassCard>
          ))}
        </div>
      </div>
    </AppShell>
  );
}
