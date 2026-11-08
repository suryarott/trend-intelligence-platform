import React from "react";

interface TimelineItemProps {
  title: string;
  timestamp: string;
  description?: string;
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  tags?: string[];
  metadata?: Record<string, unknown>;
  isLast?: boolean;
}

export function TimelineItem({
  title,
  timestamp,
  description,
  icon,
  badge,
  tags,
  metadata,
  isLast = false,
}: TimelineItemProps) {
  return (
    <div className="relative flex gap-4 pb-6 group">
      {/* Vertical line */}
      {!isLast && (
        <div className="absolute left-[17px] top-9 bottom-0 w-[2px] bg-white/[0.08] group-hover:bg-white/[0.15] transition-colors" />
      )}

      {/* Node icon */}
      <div className="relative z-10 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-surface-overlay border border-white/[0.12] text-teal-400 shadow-sm">
        {icon || <div className="h-2 w-2 rounded-full bg-teal-400" />}
      </div>

      {/* Content */}
      <div className="flex-1 rounded-xl bg-white/[0.02] border border-white/[0.05] p-3.5 hover:bg-white/[0.04] transition-all">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-semibold text-sm text-white">{title}</span>
            {badge}
          </div>
          <span className="text-xs text-white/40 font-mono shrink-0">{timestamp}</span>
        </div>

        {description && <p className="mt-1 text-xs text-white/70 leading-relaxed">{description}</p>}

        {tags && tags.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {tags.map((tag, idx) => (
              <span
                key={idx}
                className="rounded-md bg-white/[0.04] border border-white/[0.06] px-2 py-0.5 text-[11px] font-mono text-white/60"
              >
                {tag}
              </span>
            ))}
          </div>
        )}

        {metadata && Object.keys(metadata).length > 0 && (
          <div className="mt-3 rounded-lg bg-black/30 border border-white/[0.04] p-2 text-[11px] font-mono text-white/60 overflow-x-auto">
            <pre>{JSON.stringify(metadata, null, 2)}</pre>
          </div>
        )}
      </div>
    </div>
  );
}
