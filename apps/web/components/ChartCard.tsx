"use client";

import React from "react";
import { GlassCard } from "./GlassCard";
import { cn } from "@/lib/utils";

interface ChartCardProps {
  title: string;
  subtitle?: string;
  badge?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  height?: number | string;
}

export function ChartCard({
  title,
  subtitle,
  badge,
  actions,
  children,
  className,
  height = 280,
}: ChartCardProps) {
  return (
    <GlassCard className={cn("p-6 flex flex-col justify-between", className)}>
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-6">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-base font-semibold text-white tracking-tight">{title}</h3>
            {badge}
          </div>
          {subtitle && <p className="text-xs text-white/50 mt-0.5">{subtitle}</p>}
        </div>
        {actions && <div className="flex items-center gap-2">{actions}</div>}
      </div>

      <div style={{ height }} className="w-full relative">
        {children}
      </div>
    </GlassCard>
  );
}
