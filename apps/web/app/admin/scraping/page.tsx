"use client";

import React from "react";
import { Globe } from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { ScrapingConsole } from "@/components/ScrapingConsole";
import { useRequireSession } from "@/lib/session";

export default function AdminScrapingPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Globe className="h-3.5 w-3.5" />
            <span>WEB SCRAPING ENGINE</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Scraping</h1>
          <p className="text-xs text-white/50">
            Fetch public pages for a list of keywords or a bulk file, through the proxy pool, and keep the short facts you pick with CSS selectors.
            Nothing here logs in, solves a CAPTCHA or reads more than a short snippet of a page.
          </p>
        </div>
        {session && <ScrapingConsole token={session.accessToken} />}
      </div>
    </AppShell>
  );
}
