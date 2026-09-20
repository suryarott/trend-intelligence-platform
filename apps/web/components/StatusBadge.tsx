import React from "react";
import { cn } from "@/lib/utils";

export type StatusVariant =
  | "emerald"
  | "teal"
  | "indigo"
  | "amber"
  | "rose"
  | "neutral"
  | "sky"
  | "purple";

interface StatusBadgeProps {
  label: string;
  variant?: StatusVariant;
  pulse?: boolean;
  size?: "sm" | "md";
  className?: string;
}

const VARIANT_MAP: Record<StatusVariant, { bg: string; text: string; border: string; dot: string }> = {
  emerald: {
    bg: "bg-emerald-500/10",
    text: "text-emerald-400",
    border: "border-emerald-500/25",
    dot: "bg-emerald-400",
  },
  teal: {
    bg: "bg-teal-500/10",
    text: "text-teal-400",
    border: "border-teal-500/25",
    dot: "bg-teal-400",
  },
  indigo: {
    bg: "bg-indigo-500/10",
    text: "text-indigo-400",
    border: "border-indigo-500/25",
    dot: "bg-indigo-400",
  },
  amber: {
    bg: "bg-amber-500/10",
    text: "text-amber-400",
    border: "border-amber-500/25",
    dot: "bg-amber-400",
  },
  rose: {
    bg: "bg-rose-500/10",
    text: "text-rose-400",
    border: "border-rose-500/25",
    dot: "bg-rose-400",
  },
  neutral: {
    bg: "bg-neutral-500/10",
    text: "text-neutral-400",
    border: "border-neutral-500/25",
    dot: "bg-neutral-400",
  },
  sky: {
    bg: "bg-sky-500/10",
    text: "text-sky-400",
    border: "border-sky-500/25",
    dot: "bg-sky-400",
  },
  purple: {
    bg: "bg-purple-500/10",
    text: "text-purple-400",
    border: "border-purple-500/25",
    dot: "bg-purple-400",
  },
};

export function StatusBadge({
  label,
  variant = "neutral",
  pulse = false,
  size = "sm",
  className,
}: StatusBadgeProps) {
  const styles = VARIANT_MAP[variant] || VARIANT_MAP.neutral;

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 font-medium border rounded-full backdrop-blur-sm transition-all",
        size === "sm" ? "px-2.5 py-0.5 text-xs" : "px-3 py-1 text-sm",
        styles.bg,
        styles.text,
        styles.border,
        className
      )}
    >
      <span className="relative flex h-1.5 w-1.5">
        {pulse && (
          <span
            className={cn(
              "animate-ping absolute inline-flex h-full w-full rounded-full opacity-75",
              styles.dot
            )}
          />
        )}
        <span className={cn("relative inline-flex rounded-full h-1.5 w-1.5", styles.dot)} />
      </span>
      {label}
    </span>
  );
}
