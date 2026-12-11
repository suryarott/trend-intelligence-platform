"use client";

import React from "react";
import { MessageSquare } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { AskPanel } from "@/components/AskPanel";
import { useRequireSession } from "@/lib/session";

/** Ask: questions answered from the platform's own trends, news, best-seller lists and the client's products, with sources. */
export default function AskPage() {
  const { session, ready } = useRequireSession();
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12 max-w-3xl">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <MessageSquare className="h-3.5 w-3.5" />
            <span>ASK</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Ask about your market</h1>
          <p className="text-xs text-white/50">
            Answers come only from our own trends, news, best-seller lists and your catalog, and every sentence links to where it came from.
          </p>
        </div>
        <AskPanel token={session.accessToken} />
      </div>
    </AppShell>
  );
}
