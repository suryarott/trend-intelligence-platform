"use client";

import React from "react";
import Link from "next/link";
import { GlassCard } from "./GlassCard";
import { ArrowUpRight, ArrowDownRight, Minus } from "lucide-react";
import { cn } from "@/lib/utils";

interface KPICardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  change?: {
    value: string | number;
    trend: "up" | "down" | "neutral";
    label?: string;
  };
  icon?: React.ReactNode;
  sparklineData?: number[];
  variant?: "default" | "glow" | "active";
  // When set, the whole card opens this screen.
  href?: string;
}

export function KPICard({
  title,
  value,
  subtitle,
  change,
  icon,
  sparklineData,
  variant = "default",
  href,
}: KPICardProps) {
  const card = (
    <GlassCard variant={variant} hoverEffect className="p-5 flex flex-col justify-between">
      <div className="flex items-start justify-between">
        <div>
          <p className="text-xs font-medium uppercase tracking-wider text-white/50">{title}</p>
          <div className="mt-2 flex items-baseline gap-2">
            <h3 className="text-2xl lg:text-3xl font-bold tracking-tight text-white font-mono">
              {value}
            </h3>
          </div>
        </div>
        {icon && (
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/[0.05] border border-white/[0.08] text-teal-400">
            {icon}
          </div>
        )}
      </div>

      <div className="mt-4 flex items-center justify-between border-t border-white/[0.06] pt-3">
        {change && (
          <div className="flex items-center gap-1.5 text-xs">
            <span
              className={cn(
                "inline-flex items-center font-medium",
                change.trend === "up" && "text-emerald-400",
                change.trend === "down" && "text-rose-400",
                change.trend === "neutral" && "text-white/50"
              )}
            >
              {change.trend === "up" && <ArrowUpRight className="h-3.5 w-3.5 mr-0.5" />}
              {change.trend === "down" && <ArrowDownRight className="h-3.5 w-3.5 mr-0.5" />}
              {change.trend === "neutral" && <Minus className="h-3.5 w-3.5 mr-0.5" />}
              {change.value}
            </span>
            {change.label && <span className="text-white/40">{change.label}</span>}
          </div>
        )}

        {subtitle && !change && <p className="text-xs text-white/40">{subtitle}</p>}

        {sparklineData && sparklineData.length > 1 && (
          <div className="flex items-end gap-0.5 h-6">
            {sparklineData.map((val, idx) => {
              const max = Math.max(...sparklineData);
              const min = Math.min(...sparklineData);
              const range = max - min || 1;
              const heightPct = Math.max(15, Math.round(((val - min) / range) * 100));
              return (
                <div
                  key={idx}
                  style={{ height: `${heightPct}%` }}
                  className={cn(
                    "w-1 rounded-t-sm transition-all",
                    idx === sparklineData.length - 1
                      ? "bg-teal-400 shadow-[0_0_8px_rgba(45,212,191,0.5)]"
                      : "bg-white/20 hover:bg-white/40"
                  )}
                />
              );
            })}
          </div>
        )}
      </div>
    </GlassCard>
  );

  return href ? (
    <Link
      href={href}
      aria-label={`${title}: open details`}
      className="block rounded-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-teal-400/60"
    >
      {card}
    </Link>
  ) : (
    card
  );
}
