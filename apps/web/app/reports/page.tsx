"use client";

import { ReportView } from "@/components/ReportView";
import { DigestDestinations, KIND_LABEL } from "@/components/DigestDestinations";
import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { FileText, Sparkles, AlertCircle, CalendarClock } from "lucide-react";
import {
  ReportSchedule,
  GeneratedReportSummary,
  GeneratedReportDetail,
  getReportsOverview,
  scheduleReport,
  updateReportSchedule,
  generateReportNow,
  getReport,
  ApiError,
} from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { MyEmailChoice } from "@/components/MyEmailChoice";
import { formatRelativeTime } from "@/lib/utils";

const DAY_LABELS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export default function ReportsPage() {
  const { session, ready } = useRequireSession();

  const [schedule, setSchedule] = useState<ReportSchedule | null>(null);
  const [pastReports, setPastReports] = useState<GeneratedReportSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [dayOfWeek, setDayOfWeek] = useState(1);
  const [hour, setHour] = useState(6);
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [togglingActive, setTogglingActive] = useState(false);

  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  const [selectedReportId, setSelectedReportId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<GeneratedReportDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    getReportsOverview(session.accessToken)
      .then((overview) => {
        if (cancelled) return;
        setSchedule(overview.schedule);
        setPastReports(overview.past_reports);
        if (overview.schedule) {
          setDayOfWeek(overview.schedule.day_of_week);
          setHour(overview.schedule.hour);
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load reports.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session]);

  if (!ready) return null;

  const handleSaveSchedule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session) return;
    setSavingSchedule(true);
    setScheduleError(null);
    try {
      const updated = await scheduleReport(session.accessToken, { day_of_week: dayOfWeek, hour });
      setSchedule(updated);
    } catch (err) {
      setScheduleError(err instanceof ApiError ? err.message : "Failed to save schedule.");
    } finally {
      setSavingSchedule(false);
    }
  };

  const handleToggleActive = async () => {
    if (!session || !schedule) return;
    setTogglingActive(true);
    setScheduleError(null);
    try {
      const updated = await updateReportSchedule(session.accessToken, schedule.id, !schedule.active);
      setSchedule(updated);
    } catch (err) {
      setScheduleError(err instanceof ApiError ? err.message : "Failed to update schedule.");
    } finally {
      setTogglingActive(false);
    }
  };

  const handleGenerate = async () => {
    if (!session) return;
    setGenerating(true);
    setGenerateError(null);
    try {
      const detail = await generateReportNow(session.accessToken);
      const summary: GeneratedReportSummary = {
        id: detail.id,
        period_start: detail.period_start,
        period_end: detail.period_end,
        format: detail.format,
        email_status: detail.email_status,
        generated_at: detail.generated_at,
      };
      setPastReports((prev) => [summary, ...prev]);
      setSelectedReportId(detail.id);
      setSelectedDetail(detail);
    } catch (err) {
      setGenerateError(err instanceof ApiError ? err.message : "Failed to generate report.");
    } finally {
      setGenerating(false);
    }
  };

  const handleSelectReport = async (report: GeneratedReportSummary) => {
    if (!session) return;
    setSelectedReportId(report.id);
    if (selectedDetail?.id === report.id) return;
    setSelectedDetail(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      const detail = await getReport(session.accessToken, report.id);
      setSelectedDetail(detail);
    } catch (err) {
      setDetailError(err instanceof ApiError ? err.message : "Failed to load report.");
    } finally {
      setDetailLoading(false);
    }
  };

  const formatDateRange = (start: string, end: string) =>
    `${new Date(start).toLocaleDateString()} – ${new Date(end).toLocaleDateString()}`;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <FileText className="h-3.5 w-3.5" />
              <span>REPORTS</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Your weekly report
            </h1>
            <p className="text-xs text-white/50">
              Emailed on the day you choose below, or made now. To look into one product or brand, use{" "}
              <Link href="/research" className="text-teal-300 hover:underline">Research</Link>.
            </p>
          </div>

          <button
            onClick={handleGenerate}
            disabled={generating}
            className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 text-slate-950 font-bold text-xs hover:opacity-90 disabled:opacity-50 transition-all shadow-lg shadow-teal-500/20 cursor-pointer"
          >
            <Sparkles className="h-4 w-4" />
            <span>{generating ? "Writing the report…" : "Make one now"}</span>
          </button>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {generateError && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{generateError}</span>
          </div>
        )}

        {loading ? (
          <div className="space-y-3">
            <div className="h-32 rounded-2xl bg-white/[0.03] border border-white/[0.08] animate-pulse" />
            <div className="h-64 rounded-2xl bg-white/[0.03] border border-white/[0.08] animate-pulse" />
          </div>
        ) : (
          <>
            {/* Schedule Section */}
            <GlassCard className="p-6 space-y-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <CalendarClock className="h-4 w-4 text-teal-400" />
                <span>Delivery Schedule</span>
                {schedule && (
                  <span
                    className={`ml-2 px-2 py-0.5 rounded-full text-[11px] font-mono border ${
                      schedule.active
                        ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30"
                        : "bg-white/[0.04] text-white/40 border-white/[0.08]"
                    }`}
                  >
                    {schedule.active ? "ACTIVE" : "PAUSED"}
                  </span>
                )}
              </div>

              {scheduleError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-300">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>{scheduleError}</span>
                </div>
              )}

              <form onSubmit={handleSaveSchedule} className="flex flex-wrap items-end gap-4 text-xs">
                <div>
                  <label className="block text-white/60 mb-1">Day of Week</label>
                  <select
                    value={dayOfWeek}
                    onChange={(e) => setDayOfWeek(Number(e.target.value))}
                    className="rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white focus:outline-none"
                  >
                    {DAY_LABELS.map((label, idx) => (
                      <option key={idx} value={idx} className="bg-surface-raised">
                        {label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-white/60 mb-1">Hour (UTC, 0-23)</label>
                  <input
                    type="number"
                    min={0}
                    max={23}
                    value={hour}
                    onChange={(e) => setHour(Number(e.target.value))}
                    className="w-24 rounded-xl bg-white/[0.04] border border-white/[0.1] px-3 py-2 text-sm text-white focus:outline-none"
                  />
                </div>

                <button
                  type="submit"
                  disabled={savingSchedule}
                  className="px-4 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 disabled:opacity-50"
                >
                  {savingSchedule ? "Saving..." : schedule ? "Update Schedule" : "Create Schedule"}
                </button>

                {schedule && (
                  <button
                    type="button"
                    onClick={handleToggleActive}
                    disabled={togglingActive}
                    className="px-4 py-2 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-white text-xs font-mono disabled:opacity-50"
                  >
                    {togglingActive ? "Updating..." : schedule.active ? "Pause" : "Resume"}
                  </button>
                )}

                {schedule?.last_sent_at && (
                  <span className="text-[11px] font-mono text-white/40">
                    Last sent {formatRelativeTime(schedule.last_sent_at)}
                  </span>
                )}
              </form>
              {session && (
                <div className="mt-3">
                  <MyEmailChoice token={session.accessToken} field="email_reports" label="Email me the weekly report (your choice only; others choose their own)" />
                </div>
              )}
            </GlassCard>

            {session && <DigestDestinations token={session.accessToken} role={session.role} />}

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              {/* Reports List */}
              <div className="space-y-3">
                {pastReports.length === 0 ? (
                  <GlassCard className="p-6 text-center text-xs text-white/40">
                    No reports have been generated yet.
                  </GlassCard>
                ) : (
                  pastReports.map((rep) => (
                    <GlassCard
                      key={rep.id}
                      hoverEffect
                      onClick={() => handleSelectReport(rep)}
                      className={`p-4 space-y-2 cursor-pointer transition-all ${
                        selectedReportId === rep.id ? "border-teal-400/40 bg-surface-overlay" : ""
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-teal-500/10 text-teal-400 border border-teal-500/20">
                          {rep.format}
                        </span>
                        <span className="text-[11px] font-mono text-white/40">
                          {new Date(rep.generated_at).toLocaleDateString()}
                        </span>
                      </div>
                      <h4 className="font-semibold text-sm text-white">{formatDateRange(rep.period_start, rep.period_end)}</h4>
                      <p className="text-xs text-white/60">Email status: {rep.email_status}</p>
                      {rep.channel_status?.map((c, i) => (
                        <p key={i} className="text-xs text-white/60" title={c.error ?? undefined}>
                          {KIND_LABEL[c.kind]} {c.hint}: {c.status}
                        </p>
                      ))}
                    </GlassCard>
                  ))
                )}
              </div>

              {/* Report Viewer */}
              <GlassCard className="lg:col-span-2 p-6 lg:p-8 space-y-6">
                {detailError ? (
                  <div className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span>{detailError}</span>
                  </div>
                ) : detailLoading ? (
                  <div className="h-64 rounded-xl bg-white/[0.03] border border-white/[0.06] animate-pulse" />
                ) : selectedDetail ? (
                  <div className="space-y-6">
                    <div className="flex items-start justify-between pb-4 border-b border-white/[0.08]">
                      <div>
                        <span className="text-xs font-mono text-teal-400">
                          FORMAT: {selectedDetail.format} • Email: {selectedDetail.email_status}
                        </span>
                        <h2 className="text-xl font-bold text-white mt-1">
                          {formatDateRange(selectedDetail.period_start, selectedDetail.period_end)}
                        </h2>
                      </div>
                    </div>

                    <ReportView html={selectedDetail.content} title="Report" />
                  </div>
                ) : (
                  <div className="py-20 text-center text-sm text-white/40">Select a report to view</div>
                )}
              </GlassCard>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
