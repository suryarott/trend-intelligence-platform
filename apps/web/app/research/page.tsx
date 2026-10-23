"use client";

import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import {
  AlertCircle,
  ArrowUpRight,
  BarChart3,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  Info,
  Layers,
  Lightbulb,
  Loader2,
  Search,
  Sparkles,
  Tag,
  TrendingUp,
  X,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { ChartCard } from "@/components/ChartCard";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ApiError,
  ResearchLocation,
  ResearchRange,
  ResearchRelated,
  ResearchReport,
  ResearchReportSummary,
  createResearchReport,
  getResearchReport,
  listResearchReports,
} from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { formatRelativeTime } from "@/lib/utils";
import { MARKET } from "@/lib/market";

const MAX_KEYWORDS = 5;
const COLORS = ["#2dd4bf", "#818cf8", "#fbbf24", "#fb7185", "#38bdf8"];
const LOCATIONS: [ResearchLocation, string][] = [
  ["US", "United States"],
  ["GB", "United Kingdom"],
  ["CA", "Canada"],
  ["AU", "Australia"],
  ["IN", "India"],
  ["DE", "Germany"],
  ["worldwide", "Worldwide"],
];
const RANGES: [ResearchRange, string][] = [
  ["past_90_days", "Past 90 days"],
  ["past_12_months", "Past 12 months"],
  ["past_5_years", "Past 5 years"],
];
const DIRECTION_VARIANT = { rising: "emerald", falling: "rose", steady: "neutral" } as const;

const inputClass =
  "rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-teal-500/50";

// Google reports rising searches as percent growth; huge values are its "Breakout".
const risingLabel = (value: number) => (value >= 5000 ? "Breakout" : `+${value.toLocaleString("en-US")}%`);

// Curated industry starters so a layman never has to guess exact product keywords
interface IndustryPreset {
  id: string;
  name: string;
  icon: string;
  description: string;
  keywords: string[];
}

const INDUSTRY_PRESETS: IndustryPreset[] = [
  {
    id: "footwear",
    name: "Footwear & Shoes",
    icon: "👟",
    description: "Athletic, lifestyle, and casual shoes trending among shoppers",
    keywords: ["Running shoes", "Everyday sneakers", "Trail running shoes", "Slide sandals", "Platform clogs"],
  },
  {
    id: "apparel",
    name: "Apparel & Streetwear",
    icon: "👕",
    description: "Everyday silhouettes, activewear, and outerwear categories",
    keywords: ["Oversized hoodie", "Cargo pants", "Activewear leggings", "Puffer jacket", "Linen shirts"],
  },
  {
    id: "fitness",
    name: "Fitness & Supplements",
    icon: "🏋️",
    description: "Sports nutrition, recovery supplements, and home gym equipment",
    keywords: ["Creatine powder", "Protein powder", "Pre-workout", "Resistance bands", "Adjustable dumbbells"],
  },
  {
    id: "outdoor",
    name: "Outdoor & Adventure",
    icon: "🏕️",
    description: "Camping, trail hiking, and active recreational equipment",
    keywords: ["Camping tent", "Hiking backpack", "Insulated water bottle", "Pickleball paddles", "Trekking poles"],
  },
  {
    id: "beauty",
    name: "Beauty & Skincare",
    icon: "💄",
    description: "Active skincare ingredients and viral daily beauty routines",
    keywords: ["Vitamin C serum", "Sunscreen SPF 50", "Lip oil", "Retinol cream", "Gua sha"],
  },
  {
    id: "brands-footwear",
    name: "Footwear Brands (Mindshare)",
    icon: "🏷️",
    description: "Major athletic footwear brands compared by search mindshare",
    keywords: ["Nike", "Adidas", "Puma", "New Balance", "Hoka"],
  },
  {
    id: "brands-activewear",
    name: "Activewear Brands",
    icon: "⚡",
    description: "Leading performance & athleisure apparel brands",
    keywords: ["Lululemon", "Gymshark", "Under Armour", "Alo Yoga", "Athleta"],
  },
];

// Well-known consumer brands for automated entity classification
const COMMON_BRANDS = new Set([
  "nike", "adidas", "puma", "reebok", "new balance", "asics", "hoka", "on running",
  "under armour", "lululemon", "gymshark", "alo yoga", "athleta", "zara", "h&m",
  "shein", "uniqlo", "gucci", "prada", "apple", "samsung", "sony", "bose", "garmin",
  "fitbit", "patagonia", "the north face", "columbia", "arc'teryx", "crocs", "birkenstock",
  "ugg", "vans", "converse", "timberland", "dyson", "stanley", "yeti", "skechers",
  "saucony", "brooks", "target", "walmart", "amazon"
]);

interface NaturalLanguageInterpretation {
  raw: string;
  detectedTopic: string;
  suggestions: string[];
  explanation: string;
  isTypo?: boolean;
  normalizedTerm?: string;
}

/**
 * Intelligent assistant that detects conversational/natural language queries or typos
 * (e.g. "trending footware", "what are the trending products in my industry")
 * and translates them into actionable Google Trends search terms.
 */
function interpretSearchPrompt(input: string): NaturalLanguageInterpretation | null {
  const normalized = input.toLowerCase().trim();
  if (!normalized) return null;

  const hasFootwearTypo = normalized.includes("footware");
  const conversationalMarkers = [
    "trending", "trends", "trend", "what are", "what is", "popular", "best selling",
    "top selling", "in my industry", "my industry", "products in", "best products",
    "hot products", "ideas", "good products", "top products", "recommend", "how are",
  ];

  const isConversational = conversationalMarkers.some((m) => normalized.includes(m)) || hasFootwearTypo;

  // If it's a short, specific product term like "running shoes", let it pass through
  if (!isConversational && normalized.split(/\s+/).length <= 2) {
    return null;
  }

  // Detect footwear
  if (
    hasFootwearTypo ||
    /footwear|shoes?|sneakers?|boots?|sandals?|kicks|running shoes|clogs/.test(normalized)
  ) {
    return {
      raw: input,
      detectedTopic: "Footwear & Shoes",
      suggestions: ["Running shoes", "Everyday sneakers", "Trail running shoes", "Slide sandals", "Platform clogs"],
      explanation:
        "Google Trends tracks exact search terms shoppers type (e.g. 'running shoes' rather than questions like 'trending footware'). Here are high-volume consumer footwear terms:",
      isTypo: hasFootwearTypo,
      normalizedTerm: "footwear",
    };
  }

  // Detect apparel / streetwear
  if (/apparel|clothing|clothes|fashion|hoodie|pants|jacket|streetwear|athleisure/.test(normalized)) {
    return {
      raw: input,
      detectedTopic: "Apparel & Streetwear",
      suggestions: ["Oversized hoodie", "Cargo pants", "Activewear leggings", "Puffer jacket", "Linen shirts"],
      explanation:
        "Shoppers search for specific garment categories. Here are high-volume apparel keywords to evaluate market demand:",
    };
  }

  // Detect fitness & nutrition
  if (/fitness|gym|workout|supplements?|creatine|protein|wellness|nutrition/.test(normalized)) {
    return {
      raw: input,
      detectedTopic: "Fitness & Nutrition",
      suggestions: ["Creatine powder", "Protein powder", "Pre-workout", "Resistance bands", "Adjustable dumbbells"],
      explanation:
        "Direct consumable and equipment keywords give accurate seasonal and growth signals on Google Trends:",
    };
  }

  // Detect outdoor & gear
  if (/outdoor|hiking|camping|tent|backpack|pickleball|adventure/.test(normalized)) {
    return {
      raw: input,
      detectedTopic: "Outdoor & Sporting Gear",
      suggestions: ["Camping tent", "Hiking backpack", "Insulated water bottle", "Pickleball paddles", "Trekking poles"],
      explanation:
        "Specific outdoor equipment queries reveal seasonal peaks and real consumer buying cycles:",
    };
  }

  // Detect beauty & personal care
  if (/beauty|skincare|skin|makeup|serum|cosmetics?|face/.test(normalized)) {
    return {
      raw: input,
      detectedTopic: "Beauty & Personal Care",
      suggestions: ["Vitamin C serum", "Sunscreen SPF 50", "Lip oil", "Retinol cream", "Gua sha"],
      explanation:
        "Consumers search for specific active ingredients and formats rather than broad concepts. Try these top terms:",
    };
  }

  // Detect brand queries
  if (/brand|brands|competitor|competitors|nike|adidas|puma|reebok/.test(normalized)) {
    return {
      raw: input,
      detectedTopic: "Brand Comparison (Mindshare)",
      suggestions: ["Nike", "Adidas", "Puma", "New Balance", "Hoka"],
      explanation:
        "Comparing brand names measures Share of Search (consumer mindshare and brand awareness) across your competitive set:",
    };
  }

  // Broad / conversational question (e.g. "what are the trending products in my industry")
  if (
    normalized.includes("industry") ||
    normalized.includes("trending products") ||
    normalized.includes("what are") ||
    normalized.includes("popular")
  ) {
    return {
      raw: input,
      detectedTopic: "Cross-Industry Trending Products",
      suggestions: ["Running shoes", "Creatine powder", "Oversized hoodie", "Vitamin C serum", "Wireless earbuds"],
      explanation:
        "Google Trends indexes specific search phrases buyers use, rather than conversational questions. Select an industry starter below or try these leading product terms:",
    };
  }

  return null;
}

/**
 * Classifies whether the searched keywords represent Brands, Products, or a Mixed set.
 * This determines how we statistically justify the data to the user.
 */
function classifyReportEntities(keywords: string[]) {
  const brandMatches = keywords.filter((k) => COMMON_BRANDS.has(k.toLowerCase().trim()));
  const brandCount = brandMatches.length;

  if (brandCount === keywords.length && keywords.length > 0) {
    return {
      type: "brands" as const,
      label: "Brand Mindshare Analysis (Share of Search)",
      badgeColor: "indigo" as const,
      description:
        "You are comparing brand entities. In marketing economics, relative search interest measures Share of Search (brand mindshare), which empirically correlates with consumer purchase intent and future market share shifts.",
    };
  } else if (brandCount > 0 && brandCount < keywords.length) {
    return {
      type: "mixed" as const,
      label: "Cross-Market Comparison (Brands & Products)",
      badgeColor: "amber" as const,
      description:
        "You are comparing both brand names and product categories. Brand curves reflect general brand awareness and marketing campaigns, while product curves reflect organic consumer category demand.",
    };
  } else {
    return {
      type: "products" as const,
      label: "Consumer Product Category Demand",
      badgeColor: "teal" as const,
      description:
        "You are analyzing consumer product search demand. This reflects organic shopper intent, seasonal buying cycles, and whether category demand is expanding or contracting.",
    };
  }
}

function RelatedList({ title, data }: { title: string; data: ResearchRelated | null }) {
  if (!data) return null;
  const column = (label: string, items: ResearchRelated["top"], rising: boolean) => (
    <div className="space-y-2">
      <div className="text-[11px] font-mono uppercase tracking-wider text-white/40">{label}</div>
      {items.length === 0 && <div className="text-xs text-white/30">Nothing reported.</div>}
      {rising && items.some((i) => i.value >= 5000) && (
        <div className="text-[11px] text-amber-300/80">
          “Breakout” means growth above 5,000%. For niche searches Google sometimes surfaces unrelated breakout terms,
          so check them before acting.
        </div>
      )}
      {items.map((item) => (
        <div key={item.name} className="flex items-center justify-between gap-3 text-sm">
          <span className="text-white/80 truncate">
            {item.name}
            {item.kind && <span className="ml-2 text-[10px] text-white/30">{item.kind}</span>}
          </span>
          <span className={rising ? "font-mono text-xs text-emerald-400" : "font-mono text-xs text-white/40"}>
            {rising ? risingLabel(item.value) : item.value}
          </span>
        </div>
      ))}
    </div>
  );
  return (
    <GlassCard className="p-6">
      <h3 className="text-base font-semibold text-white mb-4">{title}</h3>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
        {column("Top (index 0–100)", data.top, false)}
        {column("Rising (growth)", data.rising, true)}
      </div>
    </GlassCard>
  );
}

/**
 * Interactive Data Justification Guide that thoroughly explains:
 * - What the 0-100 index means vs Unit Sales
 * - How to interpret Brand Mindshare vs Product Demand
 * - Strategic Merchandising Action Matrix
 */
function DataJustificationGuide({ entityType }: { entityType: "brands" | "products" | "mixed" }) {
  const [openTab, setOpenTab] = useState<"index" | "entities" | "actions">("index");
  const [isExpanded, setIsExpanded] = useState(true);

  return (
    <GlassCard className="p-5 border-teal-500/20 bg-teal-950/10 space-y-4">
      <div className="flex items-center justify-between cursor-pointer select-none" onClick={() => setIsExpanded(!isExpanded)}>
        <div className="flex items-center gap-2.5">
          <div className="p-1.5 rounded-lg bg-teal-500/20 text-teal-400">
            <HelpCircle className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-white flex items-center gap-2">
              How to Justify & Interpret this Data
              <span className="text-[11px] font-normal text-teal-300/80 bg-teal-500/10 px-2 py-0.5 rounded-full border border-teal-500/20">
                Methodology Guide
              </span>
            </h3>
            <p className="text-xs text-white/50">
              Clear statistical justification for executives, buyers, and merchandisers.
            </p>
          </div>
        </div>
        <button
          type="button"
          aria-label={isExpanded ? "Collapse data justification guide" : "Expand data justification guide"}
          className="text-white/40 hover:text-white p-1 rounded-lg"
        >
          {isExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>
      </div>

      {isExpanded && (
        <div className="space-y-4 pt-2 border-t border-white/[0.06]">
          {/* Tabs */}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setOpenTab("index")}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                openTab === "index"
                  ? "bg-teal-500/20 text-teal-200 border border-teal-500/40"
                  : "bg-white/[0.04] text-white/60 hover:text-white border border-white/[0.06]"
              }`}
            >
              📊 0–100 Index vs. Sales Volume
            </button>
            <button
              type="button"
              onClick={() => setOpenTab("entities")}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                openTab === "entities"
                  ? "bg-teal-500/20 text-teal-200 border border-teal-500/40"
                  : "bg-white/[0.04] text-white/60 hover:text-white border border-white/[0.06]"
              }`}
            >
              🏷️ Brand Mindshare vs. Product Demand
            </button>
            <button
              type="button"
              onClick={() => setOpenTab("actions")}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                openTab === "actions"
                  ? "bg-teal-500/20 text-teal-200 border border-teal-500/40"
                  : "bg-white/[0.04] text-white/60 hover:text-white border border-white/[0.06]"
              }`}
            >
              🎯 Strategic Merchandising Actions
            </button>
          </div>

          {/* Tab 1: Index vs Sales */}
          {openTab === "index" && (
            <div className="space-y-2.5 text-xs text-white/70 leading-relaxed bg-black/20 p-4 rounded-xl border border-white/[0.04]">
              <div className="font-semibold text-white flex items-center gap-1.5">
                <BarChart3 className="h-3.5 w-3.5 text-teal-400" />
                Why Google Trends Uses a 0–100 Relative Index (Not Raw Unit Sales)
              </div>
              <p>
                <strong>What 100 means:</strong> A value of 100 denotes the peak search popularity observed across all
                searched terms and time points in the specified region. A value of 50 indicates half that peak popularity.
              </p>
              <p>
                <strong>Why search volume is a leading indicator:</strong> Competitor sales reports are confidential,
                lagging by months, and heavily distorted by stock-outs. Search interest is real-time and unvarnished;
                econometric research demonstrates consumer search spikes lead retail sales velocity by <strong>2 to 6 weeks</strong>.
              </p>
              <p className="text-white/50">
                <em>How to justify to leadership:</em> When search index rises from 30 to 90, customer search acquisition
                volume has tripled. This proves surging commercial purchase intent before inventory sells out.
              </p>
            </div>
          )}

          {/* Tab 2: Brand vs Product */}
          {openTab === "entities" && (
            <div className="space-y-2.5 text-xs text-white/70 leading-relaxed bg-black/20 p-4 rounded-xl border border-white/[0.04]">
              <div className="font-semibold text-white flex items-center gap-1.5">
                <Tag className="h-3.5 w-3.5 text-indigo-400" />
                Brand Mindshare (Share of Search) vs. Organic Product Demand
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                <div className="p-3 rounded-lg bg-indigo-950/20 border border-indigo-500/20">
                  <div className="font-semibold text-indigo-300 mb-1 flex items-center gap-1">
                    <span>🏷️ Brand Entities</span>
                    <span className="text-[10px] text-indigo-200/60 font-mono">(e.g. Nike, Puma, Reebok)</span>
                  </div>
                  <p className="text-white/60 text-[11px]">
                    Measures <strong>Share of Search (Mindshare)</strong>. Evaluates brand recall, viral marketing impact,
                    and competitive brand dominance. When Brand A consistently stays at index 80 while Brand B sits at 20,
                    Brand A captures ~80% of top-of-funnel consideration.
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-teal-950/20 border border-teal-500/20">
                  <div className="font-semibold text-teal-300 mb-1 flex items-center gap-1">
                    <span>👟 Product Entities</span>
                    <span className="text-[10px] text-teal-200/60 font-mono">(e.g. Running shoes, Slide sandals)</span>
                  </div>
                  <p className="text-white/60 text-[11px]">
                    Measures <strong>Category Consumer Demand</strong>. Reveals real-world shopper problem solving,
                    seasonal purchasing spikes (e.g. slide sandals peaking in summer), and structural category shifts
                    (e.g. trail running shoes taking share from standard sneakers).
                  </p>
                </div>
              </div>
              {entityType === "brands" && (
                <p className="text-indigo-300/80 text-[11px] pt-1">
                  ✓ Current Search: Detected as Brand Mindshare Comparison. Use this to benchmark competitive share of voice.
                </p>
              )}
              {entityType === "products" && (
                <p className="text-teal-300/80 text-[11px] pt-1">
                  ✓ Current Search: Detected as Product Category Demand. Use this to guide inventory purchasing and assortment planning.
                </p>
              )}
            </div>
          )}

          {/* Tab 3: Actions */}
          {openTab === "actions" && (
            <div className="space-y-2 text-xs text-white/70 bg-black/20 p-4 rounded-xl border border-white/[0.04]">
              <div className="font-semibold text-white mb-1 flex items-center gap-1.5">
                <ArrowUpRight className="h-3.5 w-3.5 text-emerald-400" />
                Strategic Merchandising Playbook based on Direction Signals
              </div>
              <div className="space-y-2">
                <div className="flex items-start gap-2">
                  <StatusBadge label="rising" variant="emerald" size="sm" />
                  <div>
                    <span className="text-white font-medium">Accelerating Demand:</span> Prioritize supplier orders,
                    expand SKU colorways, increase PPC bidding, and feature in storefront hero banners.
                  </div>
                </div>
                <div className="flex items-start gap-2">
                  <StatusBadge label="steady" variant="neutral" size="sm" />
                  <div>
                    <span className="text-white font-medium">Evergreen Baseline:</span> Maintain stable safety stock,
                    negotiate bulk volume discounts, and focus on bundling and margin retention.
                  </div>
                </div>
                <div className="flex items-start gap-2">
                  <StatusBadge label="falling" variant="rose" size="sm" />
                  <div>
                    <span className="text-white font-medium">Contracting Demand:</span> Avoid deep forward purchase
                    commitments. Run promotional markdowns early before holding costs erode gross margins.
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </GlassCard>
  );
}

function ReportView({ result }: { result: ResearchReport }) {
  const { report } = result;
  const colorOf = (kw: string) => COLORS[report.keywords.indexOf(kw) % COLORS.length];

  const entityClassification = useMemo(() => classifyReportEntities(report.keywords), [report.keywords]);

  // Compute Share of Search across keywords when multiple terms are compared
  const totalAverage = useMemo(() => {
    return report.summary.reduce((acc, s) => acc + (s.average || 0), 0);
  }, [report.summary]);

  const shareOfSearch = useMemo(() => {
    return report.summary.map((s) => ({
      keyword: s.keyword,
      average: s.average,
      sharePercent: totalAverage > 0 ? Math.round(((s.average || 0) / totalAverage) * 1000) / 10 : 0,
    }));
  }, [report.summary, totalAverage]);

  return (
    <div className="space-y-6">
      {/* Classification banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl border border-white/[0.08] bg-white/[0.02]">
        <div className="flex items-center gap-2.5">
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              entityClassification.type === "brands"
                ? "bg-indigo-400"
                : entityClassification.type === "mixed"
                ? "bg-amber-400"
                : "bg-teal-400"
            }`}
          />
          <span className="text-sm font-semibold text-white">{entityClassification.label}</span>
        </div>
        <p className="text-xs text-white/50 max-w-2xl">{entityClassification.description}</p>
      </div>

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {report.summary.map((s) => {
          const itemShare = shareOfSearch.find((item) => item.keyword === s.keyword)?.sharePercent;
          return (
            <GlassCard key={s.keyword} className="p-5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2 text-sm font-semibold text-white">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: colorOf(s.keyword) }} />
                  {s.keyword}
                </span>
                <StatusBadge label={s.direction} variant={DIRECTION_VARIANT[s.direction]} size="sm" />
              </div>
              <p className="text-xs text-white/60">{s.headline}</p>

              <div className="grid grid-cols-3 gap-2 text-xs font-mono pt-1">
                <div>
                  <span className="text-white/30 block text-[10px]">Now (0–100)</span>
                  <span className="text-white font-semibold">{s.latest}</span>
                </div>
                <div>
                  <span className="text-white/30 block text-[10px]">Avg Interest</span>
                  <span className="text-white/70">{s.average}</span>
                </div>
                <div>
                  <span className="text-white/30 block text-[10px]">Peak Value</span>
                  <span className="text-white/70">{s.peak_value}</span>
                </div>
              </div>

              {report.keywords.length > 1 && itemShare !== undefined && (
                <div className="pt-2 border-t border-white/[0.06] flex items-center justify-between text-xs">
                  <span className="text-white/40">Share of Search:</span>
                  <span className="font-mono font-semibold text-teal-300">{itemShare}%</span>
                </div>
              )}
            </GlassCard>
          );
        })}
      </div>

      {/* Share of Search breakdown for multi-keyword comparisons */}
      {report.keywords.length > 1 && totalAverage > 0 && (
        <GlassCard className="p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                <span>Share of Search (Relative Market Mindshare)</span>
                <span className="text-[10px] font-mono text-white/40 px-2 py-0.5 rounded bg-white/[0.05]">
                  Sum of Averages = {totalAverage}
                </span>
              </h3>
              <p className="text-xs text-white/50">
                Proportion of total search interest captured by each entity across this timeframe.
              </p>
            </div>
          </div>

          {/* Proportional multi-segment bar */}
          <div className="h-3 w-full rounded-full bg-white/[0.06] overflow-hidden flex">
            {shareOfSearch.map((item) => (
              <div
                key={item.keyword}
                title={`${item.keyword}: ${item.sharePercent}%`}
                style={{
                  width: `${item.sharePercent}%`,
                  background: colorOf(item.keyword),
                }}
                className="h-full transition-all duration-500 first:rounded-l-full last:rounded-r-full"
              />
            ))}
          </div>

          {/* Legend chips with share % */}
          <div className="flex flex-wrap items-center gap-3 pt-1">
            {shareOfSearch.map((item) => (
              <div key={item.keyword} className="flex items-center gap-2 text-xs">
                <span className="h-2 w-2 rounded-full" style={{ background: colorOf(item.keyword) }} />
                <span className="text-white/80">{item.keyword}:</span>
                <span className="font-mono font-bold text-white">{item.sharePercent}%</span>
              </div>
            ))}
          </div>
        </GlassCard>
      )}

      {/* Main Trends Chart */}
      <ChartCard
        title="Interest over time"
        subtitle="Google Trends index: 100 is the most popular point across everything you searched in this period"
        height={320}
      >
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={report.series}>
            <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
            <XAxis dataKey="date" tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 11 }} minTickGap={48} />
            <YAxis domain={[0, 100]} tick={{ fill: "rgba(255,255,255,0.4)", fontSize: 11 }} width={32} />
            <Tooltip
              contentStyle={{ background: "#0d1117", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 12 }}
            />
            {report.keywords.length > 1 && <Legend />}
            {report.keywords.map((kw) => (
              <Line
                key={kw}
                name={kw}
                dataKey={(row: ResearchReport["report"]["series"][number]) => row.values[kw]}
                stroke={colorOf(kw)}
                strokeWidth={2}
                dot={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </ChartCard>

      {/* Methodology & Data Justification Guide */}
      <DataJustificationGuide entityType={entityClassification.type} />

      {/* Regional interest & Related queries */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <GlassCard className="p-6">
          <h3 className="text-base font-semibold text-white mb-1">Where interest is strongest</h3>
          <p className="text-xs text-white/40 mb-4">Top regions, index 0–100 relative to the strongest region</p>
          <div className="space-y-3">
            {report.regions.length === 0 && <div className="text-xs text-white/30">No regional data.</div>}
            {report.regions.map((r) => (
              <div key={r.region} className="space-y-1">
                <div className="text-sm text-white/80">{r.region}</div>
                {report.keywords.map((kw) => (
                  <div key={kw} className="flex items-center gap-2">
                    <div
                      className="h-2 rounded-full"
                      style={{ width: `${r.values[kw] ?? 0}%`, background: colorOf(kw), minWidth: 2 }}
                    />
                    <span className="font-mono text-[11px] text-white/40">{r.values[kw] ?? 0}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </GlassCard>

        <div className="space-y-6">
          <RelatedList title="Related searches" data={report.related_queries} />
          <RelatedList title="Related topics" data={report.related_topics} />
          {report.keywords.length > 1 && (
            <GlassCard variant="subtle" className="p-5 text-xs text-white/50">
              Related searches and topics are shown when you research one keyword at a time.
            </GlassCard>
          )}
        </div>
      </div>

      <p className="text-xs text-white/40">
        {result.cached ? "Saved report" : "Fresh report"} from {formatRelativeTime(result.created_at)}. Repeating the
        same search within a day re-opens it instead of fetching again.
      </p>
    </div>
  );
}

function ResearchScreen() {
  const { session, ready } = useRequireSession();
  const prefill = useSearchParams().get("q");

  const [keywords, setKeywords] = useState<string[]>(() => (prefill ? [prefill.slice(0, 100)] : []));
  const [draft, setDraft] = useState("");
  const [location, setLocation] = useState<ResearchLocation>(MARKET.code);
  const [range, setRange] = useState<ResearchRange>("past_12_months");
  const [result, setResult] = useState<ResearchReport | null>(null);
  const [recent, setRecent] = useState<ResearchReportSummary[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showIndustryStarters, setShowIndustryStarters] = useState(true);

  const token = session?.accessToken;
  const refreshRecent = useCallback(async () => {
    if (token) setRecent(await listResearchReports(token).catch(() => []));
  }, [token]);

  useEffect(() => {
    if (ready) void refreshRecent();
  }, [ready, refreshRecent]);

  // Interpret natural language or typos in draft or keywords
  const promptInterpretation = useMemo(() => {
    const textToCheck = draft.trim() || (keywords.length === 1 ? keywords[0] : "");
    return interpretSearchPrompt(textToCheck);
  }, [draft, keywords]);

  if (!ready) return null;

  // Comma or Enter adds a keyword; API trims and caps
  const add = (text: string) => {
    const words = text.split(",").map((w) => w.trim()).filter(Boolean);
    setKeywords((prev) => [...new Set([...prev, ...words])].slice(0, MAX_KEYWORDS));
    setDraft("");
  };

  const applySuggestions = (suggested: string[]) => {
    setKeywords(suggested.slice(0, MAX_KEYWORDS));
    setDraft("");
  };

  const applySingleSuggestion = (word: string) => {
    if (!keywords.includes(word) && keywords.length < MAX_KEYWORDS) {
      setKeywords((prev) => [...prev, word]);
    }
    setDraft("");
  };

  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    const all = [...new Set([...keywords, ...draft.split(",").map((w) => w.trim()).filter(Boolean)])].slice(0, MAX_KEYWORDS);
    if (all.length === 0) return;
    setKeywords(all);
    setDraft("");
    setRunning(true);
    setError(null);
    setResult(null); // clean slate for fresh run
    try {
      setResult(await createResearchReport(token, { keywords: all, location, time_range: range }));
      void refreshRecent();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "We could not reach the server to run this search. Check your connection and try again; if it keeps happening, try fewer keywords or a shorter time range.",
      );
    } finally {
      setRunning(false);
    }
  };

  const open = async (item: ResearchReportSummary) => {
    if (!token) return;
    setError(null);
    try {
      const saved = await getResearchReport(token, item.id);
      setKeywords(saved.keywords);
      setLocation(saved.location);
      setRange(saved.time_range);
      setResult(saved);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not open that report.");
    }
  };

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <TrendingUp className="h-3.5 w-3.5" />
            <span>MARKET RESEARCH</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Research a product or market</h1>
          <p className="text-xs text-white/50 max-w-3xl">
            See how search interest in a product or brand has moved, whether it is seasonal, where it is strongest and what
            people search alongside it. Add up to {MAX_KEYWORDS} keywords to compare share of search or category demand.
          </p>
        </div>

        {/* Search Input & Controls */}
        <GlassCard className="p-5 space-y-4">
          <form onSubmit={run} className="space-y-4">
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2">
              {keywords.map((kw) => (
                <span key={kw} className="flex items-center gap-1.5 rounded-lg bg-teal-500/15 px-2 py-1 text-xs text-teal-200">
                  {kw}
                  <button type="button" aria-label={`Remove ${kw}`} onClick={() => setKeywords(keywords.filter((k) => k !== kw))}>
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
              {keywords.length < MAX_KEYWORDS && (
                <input
                  className="min-w-[14rem] flex-1 bg-transparent text-sm text-white placeholder:text-white/30 focus:outline-none"
                  placeholder={keywords.length ? "Add another keyword…" : "e.g. running shoes, or ask 'trending footwear'"}
                  value={draft}
                  maxLength={100}
                  onChange={(e) => (e.target.value.includes(",") ? add(e.target.value) : setDraft(e.target.value))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && draft.trim()) {
                      e.preventDefault();
                      add(draft);
                    }
                  }}
                />
              )}
            </div>

            {/* Smart Natural Language Assistant Banner */}
            {promptInterpretation && (
              <div className="p-4 rounded-xl border border-teal-500/30 bg-teal-950/20 space-y-3 animate-fade-in">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2 text-teal-300 text-xs font-semibold">
                    <Sparkles className="h-4 w-4 shrink-0 text-teal-400" />
                    <span>
                      Natural Language Assistant: Detected topic &ldquo;{promptInterpretation.detectedTopic}&rdquo;
                      {promptInterpretation.isTypo && " (Corrected spelling)"}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => applySuggestions(promptInterpretation.suggestions)}
                    className="text-xs font-bold text-teal-300 hover:text-teal-100 bg-teal-500/20 hover:bg-teal-500/30 px-3 py-1 rounded-lg border border-teal-500/40 transition-colors"
                  >
                    Apply All Recommendations
                  </button>
                </div>
                <p className="text-xs text-white/70 leading-relaxed">
                  {promptInterpretation.explanation}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] text-white/40">Suggested keywords:</span>
                  {promptInterpretation.suggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      onClick={() => applySingleSuggestion(suggestion)}
                      className="text-xs px-2.5 py-1 rounded-lg bg-white/[0.06] hover:bg-teal-500/20 text-white/80 hover:text-teal-200 border border-white/[0.08] hover:border-teal-500/30 transition-colors flex items-center gap-1"
                    >
                      <span>+ {suggestion}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3">
              <select className={inputClass} value={location} onChange={(e) => setLocation(e.target.value as ResearchLocation)} aria-label="Country">
                {LOCATIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <select className={inputClass} value={range} onChange={(e) => setRange(e.target.value as ResearchRange)} aria-label="Time range">
                {RANGES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <button
                type="submit"
                disabled={running || (keywords.length === 0 && !draft.trim())}
                className="flex items-center gap-2 rounded-xl bg-teal-400 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-teal-300 disabled:opacity-50 transition-colors"
              >
                {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
                <span>Run research</span>
              </button>
              {running && <span className="text-xs text-white/40">Fetching from Google Trends, this can take up to a minute…</span>}
            </div>
          </form>

          {/* Industry Starters Section for Laymen */}
          <div className="pt-2 border-t border-white/[0.06] space-y-3">
            <div
              className="flex items-center justify-between cursor-pointer select-none text-xs text-white/60 hover:text-white"
              onClick={() => setShowIndustryStarters(!showIndustryStarters)}
            >
              <div className="flex items-center gap-2 font-medium">
                <Lightbulb className="h-3.5 w-3.5 text-amber-400" />
                <span>Not sure what exact products or brands to search? Explore by Industry:</span>
              </div>
              <div className="flex items-center gap-1 text-[11px] text-white/40">
                <span>{showIndustryStarters ? "Hide" : "Show"} starters</span>
                {showIndustryStarters ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </div>
            </div>

            {showIndustryStarters && (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5 pt-1">
                {INDUSTRY_PRESETS.map((preset) => (
                  <div
                    key={preset.id}
                    className="p-3 rounded-xl bg-white/[0.02] border border-white/[0.06] hover:border-teal-500/30 transition-colors flex flex-col justify-between gap-2"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-1 mb-1">
                        <span className="text-xs font-semibold text-white flex items-center gap-1.5">
                          <span>{preset.icon}</span>
                          <span>{preset.name}</span>
                        </span>
                        <button
                          type="button"
                          onClick={() => applySuggestions(preset.keywords)}
                          className="text-[10px] font-medium text-teal-400 hover:text-teal-200 bg-teal-500/10 px-2 py-0.5 rounded border border-teal-500/20"
                        >
                          Compare All
                        </button>
                      </div>
                      <p className="text-[11px] text-white/40 line-clamp-1">{preset.description}</p>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {preset.keywords.slice(0, 3).map((kw) => (
                        <button
                          key={kw}
                          type="button"
                          onClick={() => applySingleSuggestion(kw)}
                          className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.04] text-white/60 hover:text-teal-300 hover:bg-teal-500/15"
                        >
                          + {kw}
                        </button>
                      ))}
                      {preset.keywords.length > 3 && (
                        <span className="text-[10px] text-white/30 self-center">
                          +{preset.keywords.length - 3} more
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </GlassCard>

        {error && (
          <div className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {result && <ReportView result={result} />}

        {recent.length > 0 && (
          <GlassCard className="p-5">
            <h3 className="text-sm font-semibold text-white mb-3">Recent research</h3>
            <div className="flex flex-wrap gap-2">
              {recent.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => void open(item)}
                  className="rounded-xl border border-white/[0.1] px-3 py-1.5 text-xs text-white/70 hover:text-white"
                >
                  {item.keywords.join(" vs ")}
                  <span className="ml-2 text-white/30">{formatRelativeTime(item.created_at)}</span>
                </button>
              ))}
            </div>
          </GlassCard>
        )}
      </div>
    </AppShell>
  );
}

export default function ResearchPage() {
  return (
    <Suspense fallback={null}>
      <ResearchScreen />
    </Suspense>
  );
}
