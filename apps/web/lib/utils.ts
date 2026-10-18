import { clsx, type ClassValue } from "clsx";
import { MARKET } from "@/lib/market";

export function cn(...inputs: ClassValue[]): string {
  return clsx(inputs);
}

/** "1 week", "2 weeks". */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

export function formatAction(action: string): string {
  return action ? action.replace(/_/g, " ") : "";
}

export function formatNumber(num: number | null | undefined, options?: Intl.NumberFormatOptions): string {
  if (num === null || num === undefined || isNaN(num)) return "0";
  return new Intl.NumberFormat("en-US", options).format(num);
}

/** "$1,234.56", "£33.99", "A$40.00"; "—" when missing; an unknown currency code reads "40.00 XYZ" instead of throwing. No currency: the market's. */
export function formatCurrency(amount: number | null | undefined, currency: string | null = MARKET.currency): string {
  if (amount === null || amount === undefined || isNaN(amount)) return "—";
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency: currency || MARKET.currency }).format(amount);
  } catch {
    return `${amount.toFixed(2)} ${currency}`;
  }
}

/** A share as a whole percent: 0.12 → "12%" (signed: "+12%"); `empty` when missing. */
export function share(value: number | null | undefined, { signed = false, empty = "—" }: { signed?: boolean; empty?: string } = {}): string {
  if (value === null || value === undefined || isNaN(value)) return empty;
  return `${signed && value >= 0 ? "+" : ""}${Math.round(value * 100)}%`;
}

/** A count with thousands separators ("12,400"), compact from a million ("2.5M"); "—" when missing. */
export function count(value: number | null | undefined): string {
  if (value === null || value === undefined || isNaN(value)) return "—";
  return new Intl.NumberFormat("en-US", { notation: value >= 1_000_000 ? "compact" : "standard", maximumFractionDigits: value >= 1_000_000 ? 1 : 0 }).format(value);
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || isNaN(value)) return "0%";
  const pct = value > 1 ? value : value * 100;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
}

export function formatRelativeTime(dateString: string | null | undefined): string {
  if (!dateString) return "Never";
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffSec = Math.floor(diffMs / 1000);
  const diffMin = Math.floor(diffSec / 60);
  const diffHours = Math.floor(diffMin / 60);
  const diffDays = Math.floor(diffHours / 24);

  if (diffSec < 60) return "Just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export const ACTION_STYLES: Record<string, { bg: string; text: string; border: string; glow: string }> = {
  ACT_NOW: {
    bg: "bg-emerald-500/15",
    text: "text-emerald-400",
    border: "border-emerald-500/30",
    glow: "shadow-[0_0_12px_rgba(16,185,129,0.2)]",
  },
  TEST: {
    bg: "bg-indigo-500/15",
    text: "text-indigo-400",
    border: "border-indigo-500/30",
    glow: "shadow-[0_0_12px_rgba(99,102,241,0.2)]",
  },
  MARKET: {
    bg: "bg-cyan-500/15",
    text: "text-cyan-400",
    border: "border-cyan-500/30",
    glow: "shadow-[0_0_12px_rgba(6,182,212,0.2)]",
  },
  MONITOR: {
    bg: "bg-amber-500/15",
    text: "text-amber-400",
    border: "border-amber-500/30",
    glow: "shadow-[0_0_12px_rgba(245,158,11,0.2)]",
  },
  IGNORE: {
    bg: "bg-neutral-800/40",
    text: "text-neutral-400",
    border: "border-neutral-700/40",
    glow: "none",
  },
};

export const LIFECYCLE_STYLES: Record<string, { bg: string; text: string; border: string }> = {
  EMERGING: {
    bg: "bg-sky-500/15",
    text: "text-sky-400",
    border: "border-sky-500/30",
  },
  ACCELERATING: {
    bg: "bg-emerald-500/15",
    text: "text-emerald-400",
    border: "border-emerald-500/30",
  },
  PEAK: {
    bg: "bg-purple-500/15",
    text: "text-purple-400",
    border: "border-purple-500/30",
  },
  DECLINING: {
    bg: "bg-amber-500/15",
    text: "text-amber-400",
    border: "border-amber-500/30",
  },
  DORMANT: {
    bg: "bg-neutral-800/40",
    text: "text-neutral-400",
    border: "border-neutral-700/40",
  },
};
