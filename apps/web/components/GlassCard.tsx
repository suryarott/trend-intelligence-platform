"use client";

import React from "react";
import { cn } from "@/lib/utils";

interface GlassCardProps extends React.HTMLAttributes<HTMLDivElement> {
  children: React.ReactNode;
  variant?: "default" | "subtle" | "glow" | "active";
  hoverEffect?: boolean;
  className?: string;
}

export function GlassCard({
  children,
  variant = "default",
  hoverEffect = false,
  className,
  ...props
}: GlassCardProps) {
  return (
    <div
      className={cn(
        "rounded-2xl border transition-all duration-300 relative overflow-hidden",
        // Variant backgrounds
        variant === "default" && "bg-surface-raised/80 backdrop-blur-xl border-white/[0.08]",
        variant === "subtle" && "bg-white/[0.02] backdrop-blur-md border-white/[0.05]",
        variant === "glow" && "bg-surface-raised/90 backdrop-blur-xl border-teal-500/30 shadow-[0_0_30px_-5px_rgba(45,212,191,0.15)]",
        variant === "active" && "bg-surface-overlay/90 backdrop-blur-xl border-indigo-500/40 shadow-[0_0_30px_-5px_rgba(99,102,241,0.2)]",
        // Hover effects
        hoverEffect && "hover:border-white/[0.18] hover:bg-surface-overlay hover:-translate-y-0.5 hover:shadow-xl hover:shadow-black/40 cursor-pointer",
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
}
