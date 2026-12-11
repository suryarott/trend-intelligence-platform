"use client";

import React, { useState } from "react";
import Link from "next/link";
import { Loader2, ThumbsDown, ThumbsUp } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, AskResponse, AskSource, AskStatus, askQuestion, sendAskFeedback } from "@/lib/api";

const NOTICE: Record<Exclude<AskStatus, "answered">, string> = {
  not_enough_data: "Not enough data on this yet. Try a product or category name. The closest things we have:",
  no_answer: "What we found doesn't answer this. Here is what we have:",
  limit_reached: "Today's answers are used up; they come back at 00:00 UTC. The sources for your question:",
  unavailable: "Answers are unavailable right now. The sources for your question:",
};

const KIND: Record<AskSource["source_type"], string> = { trend: "Trend", news: "News", bestseller: "Best sellers", product: "Your product" };

/** A link to a source: app pages in the app, news articles in a new tab; a best-seller list has no page, so plain text. */
function SourceLink({ source, children, className }: { source: AskSource; children: React.ReactNode; className?: string }) {
  if (!source.url) return <span className={className}>{children}</span>;
  if (source.url.startsWith("/")) return <Link href={source.url} className={className}>{children}</Link>;
  return <a href={source.url} target="_blank" rel="noopener noreferrer" className={className}>{children}</a>;
}

/** Ask (docs/RAG_PLAN.md): a question answered from the platform's own data, every sentence linked to its sources. */
export function AskPanel({ token }: { token: string }) {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rated, setRated] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (question.trim().length < 3 || loading) return;
    setLoading(true);
    setError(null);
    setResult(null);
    setRated(false);
    try {
      setResult(await askQuestion(token, question.trim()));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not ask. Try again.");
    } finally {
      setLoading(false);
    }
  }

  async function rate(helpful: boolean) {
    if (!result) return;
    try {
      await sendAskFeedback(token, result.id, helpful);
      setRated(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not send your rating.");
    }
  }

  const byNumber = new Map((result?.sources ?? []).map((s) => [s.number, s]));

  return (
    <div className="space-y-4">
      <form onSubmit={submit} className="flex gap-2">
        <input
          aria-label="Ask a question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={300}
          placeholder="What is rising in pet supplies?"
          className="flex-1 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder:text-white/30 focus:border-teal-400/50 focus:outline-none"
        />
        <button
          type="submit"
          disabled={loading || question.trim().length < 3}
          className="rounded-lg bg-teal-500/20 px-4 py-2 text-sm font-medium text-teal-200 hover:bg-teal-500/30 disabled:opacity-40"
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" aria-label="Asking" /> : "Ask"}
        </button>
      </form>

      {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}

      {result && (
        <GlassCard className="space-y-4 p-5">
          {result.status === "answered" ? (
            <div className="space-y-2 text-sm leading-relaxed text-white/90">
              {result.answer.map((sentence, i) => (
                <p key={i}>
                  {sentence.text}{" "}
                  {sentence.sources.map((n) => {
                    const source = byNumber.get(n);
                    return source ? (
                      <SourceLink key={n} source={source} className="mr-1 rounded bg-teal-500/15 px-1.5 py-0.5 align-middle text-[10px] font-mono text-teal-200 hover:bg-teal-500/30">
                        {n}
                      </SourceLink>
                    ) : null;
                  })}
                </p>
              ))}
            </div>
          ) : (
            <p className="text-sm text-amber-200/90">{NOTICE[result.status]}</p>
          )}

          {result.sources.length > 0 && (
            <ol className="space-y-1.5 border-t border-white/10 pt-3">
              {result.sources.map((s) => (
                <li key={s.id} className="flex gap-2 text-xs text-white/60">
                  <span className="w-5 shrink-0 font-mono text-teal-300/80">{s.number}</span>
                  <span className="shrink-0 text-white/40">{KIND[s.source_type]}</span>
                  <SourceLink source={s} className={s.url ? "text-white/80 hover:text-teal-200 underline-offset-2 hover:underline" : "text-white/80"}>
                    {s.title}
                  </SourceLink>
                </li>
              ))}
            </ol>
          )}

          <div className="flex items-center justify-between border-t border-white/10 pt-3 text-xs text-white/40">
            <span>{result.asks_left} answers left today</span>
            {result.status === "answered" && (rated ? (
              <span className="text-teal-300/80">Thanks for the rating.</span>
            ) : (
              <span className="flex gap-1">
                <button type="button" aria-label="Helpful" onClick={() => rate(true)} className="rounded p-1.5 hover:bg-white/10 hover:text-teal-200">
                  <ThumbsUp className="h-3.5 w-3.5" />
                </button>
                <button type="button" aria-label="Not helpful" onClick={() => rate(false)} className="rounded p-1.5 hover:bg-white/10 hover:text-rose-200">
                  <ThumbsDown className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
          </div>
        </GlassCard>
      )}
    </div>
  );
}
