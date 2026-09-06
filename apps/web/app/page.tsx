"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import {
  AlertHistoryItem,
  getMyOrganization,
  listAlertHistory,
  listOpportunities,
  listTrends,
  OpportunitySummary,
  Trend,
} from "@/lib/api";
import { AppShell } from "@/components/AppShell";
import { getSession, Session } from "@/lib/session";
import { formatAction } from "@/lib/styles";
import * as t from "@/lib/theme";

const ACTIONS = ["ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"] as const;

const NAV_GROUPS = (relevantCount: number, alertCount: number) => [
  { label: "Overview", links: [{ href: "/", label: "Dashboard" }] },
  {
    label: "Trends",
    links: [
      { href: "/trends", label: "All trends" },
      { href: "/trends/relevant", label: "Relevant to you", badge: relevantCount },
    ],
  },
  { label: "Catalog", links: [{ href: "/catalog", label: "Product catalog" }] },
  {
    label: "Operate",
    links: [
      { href: "/alerts", label: "Alerts", badge: alertCount },
      { href: "/reports", label: "Reports" },
    ],
  },
];

/** §27.7 Dashboard (Home) — "Top Relevant Trends This Week" cards + an
 * Opportunity-distribution chart, restyled to match a reference walkthrough
 * video of a "Trendline AI" dashboard mockup (components/AppShell.tsx has
 * the full story). The underlying data/requests are unchanged from before
 * this pass: every active, non-IGNORE opportunity sorted by Opportunity
 * desc, same set /trends/relevant shows, capped to 3 cards here. Only new
 * fetch: listTrends(), for the real tracked/relevant counts the reference
 * design's subheading needs — both derived from Trend.relevant (real,
 * already computed server-side), nothing invented.
 */
export default function DashboardPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [orgName, setOrgName] = useState("your catalog");
  const [top, setTop] = useState<OpportunitySummary[]>([]);
  const [all, setAll] = useState<OpportunitySummary[]>([]);
  const [trends, setTrends] = useState<Trend[]>([]);
  const [alertCount, setAlertCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    Promise.all([
      listOpportunities(s.accessToken, { top: true, limit: 3 }),
      listOpportunities(s.accessToken, { top: true, limit: 100 }),
      listAlertHistory(s.accessToken),
      listTrends(s.accessToken),
      getMyOrganization(s.accessToken),
    ])
      .then(
        ([topRows, allRows, history, trendRows, org]: [
          OpportunitySummary[],
          OpportunitySummary[],
          AlertHistoryItem[],
          Trend[],
          { name: string },
        ]) => {
          setTop(topRows);
          setAll(allRows);
          setAlertCount(history.length);
          setTrends(trendRows);
          setOrgName(org.name);
        },
      )
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load dashboard"))
      .finally(() => setLoading(false));
  }, [router]);

  if (!session) return null;

  const relevantCount = trends.filter((tr) => tr.relevant).length;
  const distribution = ACTIONS.map((action) => ({
    action,
    count: all.filter((o) => o.action === action).length,
  }));
  const maxCount = Math.max(1, ...distribution.map((d) => d.count));

  return (
    <AppShell navGroups={NAV_GROUPS(relevantCount, alertCount)}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className={t.displayFont("text-3xl font-extrabold text-white")}>Dashboard</h1>
          {!loading && (
            <p className={`mt-2 max-w-xl text-sm ${t.subtleText}`}>
              Out of {trends.length} tracked trend{trends.length === 1 ? "" : "s"} this cycle, {relevantCount} matter
              to {orgName}.
            </p>
          )}
        </div>
        <Link href="/trends/relevant" className={`${t.gradientButton} px-5 py-2.5 text-sm`}>
          View relevant trends
        </Link>
      </div>

      {error && <p className="mt-4 text-sm text-rose-400">{error}</p>}

      <section className="mt-8">
        {loading ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className={`${t.card} h-32 animate-pulse`} />
            ))}
          </div>
        ) : top.length === 0 ? (
          <p className={`text-sm ${t.mutedText}`}>No opportunities yet — check back after your first detection cycle.</p>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            {top.map((o) => (
              <Link
                key={o.id}
                href={`/opportunities/${o.id}`}
                className={`${t.card} ${t.cardHover} flex flex-col gap-3 p-5`}
              >
                <span className={`h-10 w-10 rounded-xl ${t.gradientIcon}`} />
                <p className="font-semibold text-white">{o.trend_name}</p>
                <p className={`text-sm ${t.mutedText}`}>
                  Opportunity {o.opportunity !== null ? Math.round(o.opportunity) : "—"}
                  {o.lifecycle_stage ? ` · ${o.lifecycle_stage}` : ""}
                </p>
                <span className="w-fit rounded-full border border-white/10 bg-white/5 px-2.5 py-1 text-xs font-semibold text-teal-300">
                  {formatAction(o.action)}
                </span>
              </Link>
            ))}
            {top.length < 3 && (
              <div className={`${t.card} flex flex-col justify-center gap-1 p-5`}>
                <p className="text-2xl font-bold text-white">
                  {relevantCount} of {trends.length}
                </p>
                <p className={`text-sm ${t.mutedText}`}>
                  detected trend{trends.length === 1 ? "" : "s"} {relevantCount === 1 ? "is" : "are"} relevant to{" "}
                  {orgName} so far this cycle.
                </p>
              </div>
            )}
          </div>
        )}
      </section>

      <section className="mt-10">
        <h2 className={t.displayFont("text-sm font-bold uppercase tracking-wide text-white/50")}>
          Opportunity distribution
        </h2>
        {!loading && (
          <div className={`${t.card} mt-3 space-y-3 p-5`}>
            {distribution.map((d) => (
              <div key={d.action} className="flex items-center gap-3 text-sm">
                <span className={`w-24 shrink-0 ${t.mutedText}`}>{formatAction(d.action)}</span>
                <div className="h-2.5 flex-1 rounded-full bg-white/5">
                  <div
                    className="h-2.5 rounded-full bg-gradient-to-r from-teal-400 to-indigo-500"
                    style={{ width: `${(d.count / maxCount) * 100}%` }}
                  />
                </div>
                <span className={`w-6 shrink-0 text-right ${t.mutedText}`}>{d.count}</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </AppShell>
  );
}
