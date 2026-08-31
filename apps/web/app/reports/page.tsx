"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import {
  generateReportNow,
  GeneratedReportSummary,
  getReport,
  getReportsOverview,
  scheduleReport,
  updateReportSchedule,
} from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { button, buttonSecondary, card, input, label } from "@/lib/styles";

const DAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"];

/** §27.14 Reports — "Weekly Digest - Mondays 8am - [Edit][Pause]", past
 * reports, "LOADING: Generating report... progress bar". */
export default function ReportsPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [schedule, setSchedule] = useState<{ id: string; day_of_week: number; hour: number; active: boolean } | null>(null);
  const [pastReports, setPastReports] = useState<GeneratedReportSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [editing, setEditing] = useState(false);
  const [dayOfWeek, setDayOfWeek] = useState(0);
  const [hour, setHour] = useState(8);
  const [viewing, setViewing] = useState<{ content: string } | null>(null);

  async function refresh(token: string) {
    const overview = await getReportsOverview(token);
    setSchedule(overview.schedule);
    setPastReports(overview.past_reports);
    if (overview.schedule) {
      setDayOfWeek(overview.schedule.day_of_week);
      setHour(overview.schedule.hour);
    }
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load reports"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleSaveSchedule(e: React.FormEvent) {
    e.preventDefault();
    if (!session) return;
    setError(null);
    try {
      await scheduleReport(session.accessToken, { day_of_week: dayOfWeek, hour });
      await refresh(session.accessToken);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save schedule");
    }
  }

  async function handlePauseToggle() {
    if (!session || !schedule) return;
    setError(null);
    try {
      await updateReportSchedule(session.accessToken, schedule.id, !schedule.active);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update schedule");
    }
  }

  async function handleGenerateNow() {
    if (!session) return;
    setGenerating(true);
    setError(null);
    try {
      await generateReportNow(session.accessToken);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate report");
    } finally {
      setGenerating(false);
    }
  }

  if (!session) return null;

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Reports</h1>
        <button className={button} onClick={handleGenerateNow} disabled={generating}>
          {generating ? "Generating report..." : "+ Generate Now"}
        </button>
      </div>

      {generating && (
        <div className="mt-4 h-1.5 w-full overflow-hidden rounded bg-neutral-100">
          <div className="h-1.5 w-1/3 animate-pulse rounded bg-neutral-700" />
        </div>
      )}

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      {loading ? (
        <p className="mt-6 text-sm text-neutral-500">Loading...</p>
      ) : (
        <>
          <section className={`${card} mt-6`}>
            {editing || !schedule ? (
              <form onSubmit={handleSaveSchedule} className="space-y-3">
                <p className="text-sm font-medium text-neutral-700">Weekly digest schedule</p>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className={label} htmlFor="day">
                      Day
                    </label>
                    <select id="day" className={input} value={dayOfWeek} onChange={(e) => setDayOfWeek(Number(e.target.value))}>
                      {DAYS.map((d, i) => (
                        <option key={d} value={i}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className={label} htmlFor="hour">
                      Hour (24h)
                    </label>
                    <input
                      id="hour"
                      type="number"
                      min={0}
                      max={23}
                      className={input}
                      value={hour}
                      onChange={(e) => setHour(Number(e.target.value))}
                    />
                  </div>
                </div>
                <div className="flex gap-2">
                  <button type="submit" className={button}>
                    Save
                  </button>
                  {schedule && (
                    <button type="button" className={buttonSecondary} onClick={() => setEditing(false)}>
                      Cancel
                    </button>
                  )}
                </div>
              </form>
            ) : (
              <div className="flex items-center justify-between">
                <p className="text-sm">
                  Weekly Digest - {DAYS[schedule.day_of_week]} {schedule.hour}:00
                  {!schedule.active && <span className="ml-2 text-xs text-neutral-400">(paused)</span>}
                </p>
                <div className="flex gap-2">
                  <button className={buttonSecondary} onClick={() => setEditing(true)}>
                    Edit
                  </button>
                  <button className={buttonSecondary} onClick={handlePauseToggle}>
                    {schedule.active ? "Pause" : "Resume"}
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="mt-6">
            <h2 className="text-sm font-medium text-neutral-700">Past reports</h2>
            {pastReports.length === 0 ? (
              <p className="mt-2 text-sm text-neutral-500">No reports generated yet.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {pastReports.map((r) => (
                  <li key={r.id} className="flex items-center justify-between text-sm">
                    <span>
                      {new Date(r.generated_at).toLocaleDateString()} Report.{r.format}
                    </span>
                    <button
                      className="text-neutral-600 underline hover:text-neutral-900"
                      onClick={async () => {
                        if (!session) return;
                        const detail = await getReport(session.accessToken, r.id);
                        setViewing(detail);
                      }}
                    >
                      View
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {viewing && (
            <section className={`${card} mt-6`}>
              <div className="flex items-center justify-between">
                <p className="text-sm font-medium text-neutral-700">Report preview</p>
                <button className="text-sm text-neutral-500 hover:text-neutral-900" onClick={() => setViewing(null)}>
                  Close
                </button>
              </div>
              <div className="prose prose-sm mt-3 max-w-none" dangerouslySetInnerHTML={{ __html: viewing.content }} />
            </section>
          )}
        </>
      )}
    </main>
  );
}
