// Dark-theme class-string tokens for the new AppShell/Dashboard, matching
// the reference design (a recorded walkthrough of a "Trendline AI" mockup).
// Deliberately separate from lib/styles.ts, which stays exactly as-is for
// every page not yet restyled — see AppShell.tsx's own docstring for why
// this is scoped to the Dashboard for now rather than a global re-theme.
//
// Colors are read off the reference video by eye, not pixel-sampled hex
// values (it's a compressed 848x396 recording — there's no meaningful
// "exact" value to extract) — Tailwind's own teal-400/indigo-500 already
// land right where the reference gradient sits, so this leans on the
// existing palette rather than inventing custom hex tokens.

export const page = "min-h-screen bg-[#0a0b0f] text-white";
export const surfaceHeader = "border-b border-white/10 bg-[#0a0b0f]/95 backdrop-blur";
export const surfaceSidebar = "border-r border-white/10 bg-[#0a0b0f]";
export const card = "rounded-2xl border border-white/10 bg-white/[0.03]";
export const cardHover = "transition hover:border-white/20 hover:bg-white/[0.05]";

export const gradientIcon = "bg-gradient-to-br from-teal-400 to-indigo-500";
export const gradientButton =
  "rounded-full bg-gradient-to-r from-teal-400 to-indigo-500 font-semibold text-[#0a0b0f] shadow-lg shadow-indigo-500/20 transition hover:brightness-110";

export const pill = "rounded-full border border-white/10 bg-white/[0.03] text-sm";
export const pillActive = "rounded-full border border-white/20 bg-white/[0.08] text-sm font-semibold text-white";

export const navGroupLabel = "px-3 text-[11px] font-semibold uppercase tracking-wider text-white/35";
export const navItem = "flex items-center justify-between rounded-lg px-3 py-2 text-sm text-white/60 transition hover:bg-white/[0.04] hover:text-white/90";
export const navItemActive =
  "flex items-center justify-between rounded-lg border-l-2 border-indigo-400 bg-indigo-400/10 px-3 py-2 text-sm font-semibold text-white";

export const badge = "rounded-full bg-rose-500/90 px-1.5 py-0.5 text-[11px] font-semibold leading-none text-white";

export const mutedText = "text-white/50";
export const subtleText = "text-white/70";

export function displayFont(extra = ""): string {
  return `font-display ${extra}`.trim();
}
