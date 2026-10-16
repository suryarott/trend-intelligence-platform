import {
  Activity,
  BadgePercent,
  BarChart3,
  Bell,
  Building2,
  Compass,
  ExternalLink,
  FileText,
  GitMerge,
  KeyRound,
  LineChart,
  Lightbulb,
  Newspaper,
  Package,
  Search,
  Settings,
  ShoppingCart,
  Sliders,
  Sparkles,
  Tag,
  Target,
  Users,
} from "lucide-react";
import type { ComponentType } from "react";

export interface NavItem {
  name: string;
  href: string;
  icon: ComponentType<{ className?: string }>;
  badge?: string;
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

export const CLIENT_NAVIGATION: NavGroup[] = [
  {
    label: "Intelligence",
    items: [
      { name: "Dashboard", href: "/", icon: Activity },
      { name: "Trends Explorer", href: "/trends", icon: Compass },
      { name: "Product Opportunities", href: "/trends/relevant", icon: Sparkles },
      { name: "Market Research", href: "/research", icon: Search },
      { name: "Keywords", href: "/keywords", icon: KeyRound },
      { name: "Discover", href: "/discover", icon: Lightbulb },
      { name: "E-commerce News", href: "/news", icon: Newspaper },
      { name: "Product Catalog", href: "/catalog", icon: Package },
      { name: "Sales Data", href: "/sales", icon: BarChart3 },
      { name: "Pricing", href: "/pricing", icon: Tag },
      { name: "Deals", href: "/deals", icon: BadgePercent },
    ],
  },
  {
    label: "Actions & Workflows",
    items: [
      { name: "Opportunities", href: "/opportunities", icon: Sparkles },
      { name: "Buy List", href: "/buy-list", icon: ShoppingCart },
      { name: "Alert Rules", href: "/alerts", icon: Bell },
      { name: "Intelligence Reports", href: "/reports", icon: FileText },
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
      { name: "Scoring & Forecast Rules", href: "/admin/scoring-rules", icon: Sliders },
      { name: "Data Sufficiency", href: "/admin/data-sufficiency", icon: LineChart },
      { name: "Pilot Metrics", href: "/admin/pilot-metrics", icon: Target },
      { name: "Telemetry & Jobs", href: "/admin/monitoring", icon: Activity },
    ],
  },
];

export function navForRole(role: string | undefined): NavGroup[] {
  return role && ADMIN_ROLES.has(role) ? ADMIN_NAVIGATION : CLIENT_NAVIGATION;
}

/** The one menu item to highlight: the most specific href the path sits under, by whole path segments
 *  ("/trends/relevant" is Product Opportunities, not also Trends Explorer). Null when none matches. */
export function activeHref(pathname: string, navigation: NavGroup[]): string | null {
  const hrefs = navigation.flatMap((group) => group.items.map((item) => item.href));
  const under = hrefs.filter((href) => pathname === href || (href !== "/" && pathname.startsWith(`${href}/`)));
  return under.sort((a, b) => b.length - a.length)[0] ?? null;
}
