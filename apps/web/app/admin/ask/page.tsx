"use client";

import React from "react";
import { MessageSquare } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { AdminAsk } from "@/components/AdminAsk";
import { useRequireSession } from "@/lib/session";

/** Ask questions across this market's clients: how many were refused or rated down, and what was asked (docs/RAG_PLAN.md). */
export default function AdminAskPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <MessageSquare className="h-3.5 w-3.5" />
            <span>ASK</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Ask questions</h1>
          <p className="text-xs text-white/50">What clients asked, how often Ask had no answer, and how they rated the answers it gave.</p>
        </div>
        <AdminAsk token={session.accessToken} />
      </div>
    </AppShell>
  );
}
