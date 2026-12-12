import {
  Activity,
  Bell,
  Building2,
  Compass,
  Database,
  ExternalLink,
  FileText,
  GitMerge,
  LineChart,
  Lightbulb,
  MessageSquare,
  Package,
  Settings,
  ShoppingCart,
  Sliders,
  Sparkles,
  Store,
  Tag,
  Target,
  Users,
} from "lucide-react";
import type { ComponentType } from "react";

export interface NavTab {
  name: string;
  href: string;
}

export interface NavItem {
  name: string;
  href: string;
  icon: ComponentType<{ className?: string }>;
  badge?: string;
  /** Sibling pages shown as tabs above the page (the item's own page first); each keeps its own URL. */
  tabs?: NavTab[];
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

/**
 * Platform-admin sessions (`super_admin`/`platform_admin`) live under a
 * reserved pseudo-org (apps/api/app/models.py) — the client-scoped routes
 * below (dashboard, trends, catalog, opportunities...) have no org to load
 * data for, so admins get a completely separate nav tree, not the same one
 * with extra items. Mirrors the split already established by the old
 * NavBar.tsx/AdminNav.tsx (client app vs admin app, two shells).
 */
export const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);

// Grouped by what the client is doing (docs/UX_SIMPLIFICATION_PLAN.md, 2026-11-08): 10 entries, not 12, and no page listed twice.
// Pages that used to be separate entries are tabs of their section and keep their URLs, so links in old emails still work.
export const CLIENT_NAVIGATION: NavGroup[] = [
  {
    label: "This week",
    items: [
      { name: "Dashboard", href: "/", icon: Activity },
      { name: "Buy List", href: "/buy-list", icon: ShoppingCart },
      { name: "Opportunities", href: "/opportunities", icon: Sparkles, tabs: [
        { name: "Board", href: "/opportunities" },
        { name: "New product ideas", href: "/trends/relevant" },
      ] },
    ],
  },
  {
    label: "Market",
    items: [
      { name: "Ask", href: "/ask", icon: MessageSquare }, // questions answered from our own data, with sources (Surya, 2026-12-11)
      { name: "Search", href: "/trends", icon: Compass, tabs: [
        { name: "Trends & keywords", href: "/trends" },
        { name: "Rank Tracker", href: "/rank-tracker" },
      ] },
      { name: "Social", href: "/discover", icon: Lightbulb, tabs: [
        { name: "Discover", href: "/discover" },
        { name: "E-commerce News", href: "/news" },
      ] },
    ],
  },
  {
    label: "Your business",
    items: [
      { name: "Pricing", href: "/pricing", icon: Tag, tabs: [
        { name: "Pricing", href: "/pricing" },
        { name: "Deals", href: "/deals" },
      ] },
      { name: "Catalog", href: "/catalog", icon: Package, tabs: [
        { name: "Products", href: "/catalog" },
        { name: "Sales Data", href: "/sales" },
      ] },
    ],
  },
  {
    label: "More",
    items: [
      { name: "Reports", href: "/reports", icon: FileText, tabs: [
        { name: "Weekly report", href: "/reports" },
        { name: "Research", href: "/research" },
        { name: "Your results", href: "/results" },
      ] },
      { name: "Alerts", href: "/alerts", icon: Bell },
      { name: "Team", href: "/team", icon: Users, tabs: [
        { name: "Members", href: "/team" },
        { name: "Billing", href: "/billing" },
      ] },
    ],
  },
];

export const ADMIN_NAVIGATION: NavGroup[] = [
  {
    label: "Platform Admin",
    items: [
      { name: "Overview", href: "/admin", icon: Settings },
      { name: "Organizations", href: "/admin/clients", icon: Building2 },
      { name: "Trend Review Queue", href: "/admin/trends", icon: GitMerge },
      { name: "Sources", href: "/admin/sources", icon: ExternalLink },
      { name: "Creators", href: "/admin/creators", icon: Users },
      { name: "Stores", href: "/admin/stores", icon: Store },
      { name: "Market data", href: "/admin/market-data", icon: Database },
      { name: "Scoring & Forecast Rules", href: "/admin/scoring-rules", icon: Sliders },
      { name: "Data Sufficiency", href: "/admin/data-sufficiency", icon: LineChart },
      { name: "Pilot Metrics", href: "/admin/pilot-metrics", icon: Target },
      { name: "Ask questions", href: "/admin/ask", icon: MessageSquare },
      { name: "Telemetry & Jobs", href: "/admin/monitoring", icon: Activity },
    ],
  },
];

export function navForRole(role: string | undefined): NavGroup[] {
  return role && ADMIN_ROLES.has(role) ? ADMIN_NAVIGATION : CLIENT_NAVIGATION;
}

function isUnder(pathname: string, href: string): boolean {
  return pathname === href || (href !== "/" && pathname.startsWith(`${href}/`));
}

/** The most specific (href, owner) the path sits under, by whole path segments: a tab counts for the menu item it belongs to. */
function bestMatch(pathname: string, navigation: NavGroup[]): { href: string; item: NavItem } | null {
  const candidates = navigation.flatMap((group) => group.items.flatMap((item) => [item.href, ...(item.tabs ?? []).map((t) => t.href)].map((href) => ({ href, item }))));
  return candidates.filter((c) => isUnder(pathname, c.href)).sort((a, b) => b.href.length - a.href.length)[0] ?? null;
}

/** The one menu item to highlight ("/research" highlights Trends, whose tab it is). Null when none matches. */
export function activeHref(pathname: string, navigation: NavGroup[]): string | null {
  return bestMatch(pathname, navigation)?.item.href ?? null;
}

/** The tabs to show above the page and the active one, when the path belongs to a menu item with tabs. */
export function sectionTabs(pathname: string, navigation: NavGroup[]): { tabs: NavTab[]; active: string } | null {
  const match = bestMatch(pathname, navigation);
  if (!match?.item.tabs) return null;
  const active = match.item.tabs.filter((t) => isUnder(pathname, t.href)).sort((a, b) => b.href.length - a.href.length)[0];
  return active ? { tabs: match.item.tabs, active: active.href } : null;
}
