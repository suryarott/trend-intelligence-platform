// Shared Tailwind class strings so every form on these onboarding/catalog
// screens looks consistent without a full component library — this is
// scaffolding for Sprint 1-2, not the design system Sprint 8's dashboard
// screens will need.
export const input =
  "w-full rounded-md border border-neutral-300 px-3 py-2 text-sm text-neutral-900 placeholder:text-neutral-400 focus:border-neutral-500 focus:outline-none";
export const label = "block text-sm font-medium text-neutral-700 mb-1";
export const button =
  "rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700 disabled:cursor-not-allowed disabled:opacity-50";
export const buttonSecondary =
  "rounded-md border border-neutral-300 px-4 py-2 text-sm font-medium text-neutral-700 hover:bg-neutral-50 disabled:cursor-not-allowed disabled:opacity-50";
export const card = "rounded-lg border border-neutral-200 bg-white p-6 shadow-sm";
export const errorText = "text-sm text-red-600";

// Sprint 8 (§27) — dashboard/trend/opportunity screens' shared bits.
export const linkText = "text-neutral-700 underline hover:text-neutral-900";
export const skeleton = "animate-pulse rounded-lg border border-neutral-200 bg-neutral-100";

/** §22's action taxonomy is ACT_NOW/TEST/MARKET/MONITOR/IGNORE; every
 * wireframe (§27.7/27.9/27.10) displays it as "ACT NOW" with a space. */
export function formatAction(action: string): string {
  return action.replace(/_/g, " ");
}

const ACTION_COLORS: Record<string, string> = {
  ACT_NOW: "bg-green-100 text-green-800",
  TEST: "bg-blue-100 text-blue-800",
  MARKET: "bg-purple-100 text-purple-800",
  MONITOR: "bg-amber-100 text-amber-800",
  IGNORE: "bg-neutral-100 text-neutral-500",
};

export function actionBadgeClass(action: string): string {
  return `rounded-full px-2 py-0.5 text-xs font-medium ${ACTION_COLORS[action] ?? "bg-neutral-100 text-neutral-600"}`;
}

const LIFECYCLE_COLORS: Record<string, string> = {
  EMERGING: "bg-sky-100 text-sky-800",
  ACCELERATING: "bg-green-100 text-green-800",
  PEAK: "bg-purple-100 text-purple-800",
  DECLINING: "bg-amber-100 text-amber-800",
  DORMANT: "bg-neutral-100 text-neutral-500",
};

export function lifecycleBadgeClass(stage: string): string {
  return `rounded-full px-2 py-0.5 text-xs font-medium ${LIFECYCLE_COLORS[stage] ?? "bg-neutral-100 text-neutral-600"}`;
}

// Addendum §42.2 step 4 — stockout risk, shown independent of recommended
// quantity (BR-021).
const RISK_COLORS: Record<string, string> = {
  CRITICAL: "bg-red-100 text-red-800",
  WARNING: "bg-amber-100 text-amber-800",
  OK: "bg-green-100 text-green-800",
};

export function riskBadgeClass(risk: string): string {
  return `rounded-full px-2 py-0.5 text-xs font-medium ${RISK_COLORS[risk] ?? "bg-neutral-100 text-neutral-600"}`;
}
