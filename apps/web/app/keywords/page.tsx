"use client";

import React from "react";
import { KeyRound } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { KeywordsReport } from "@/components/KeywordsReport";
import { useRequireSession } from "@/lib/session";

export default function KeywordsPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <KeyRound className="h-3.5 w-3.5" />
            <span>KEYWORDS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">How shoppers search for your products</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            The keywords rising around your products, how often each is searched on Google and Amazon, and listing copy written around them for your titles,
            descriptions and FAQs. Refreshed every Monday.
          </p>
        </div>
        <KeywordsReport token={session.accessToken} />
      </div>
    </AppShell>
  );
}
