# Nexsys Trend Intelligence — Frontend Architecture

## 1. Executive Summary & Design Philosophy

The Nexsys P1 Frontend is built with **Next.js 15 (App Router)**, **TypeScript**, **Tailwind CSS v4**, **Framer Motion**, and **Recharts**. It is engineered as a **hyper-modern, premium dark-mode SaaS intelligence platform** that combines financial-terminal precision with consumer-grade aesthetics.

### Core Aesthetic Pillars:
1. **Curated Dark Obsidian Palette**: Deep charcoal and space obsidian (`#06080f` base, `#0d1117` raised, `#161b22` overlay) avoiding flat blacks.
2. **Dynamic Glassmorphism**: Multi-layered backdrop-blur (`backdrop-blur-xl`), hairline translucent borders (`rgba(255,255,255,0.08)`), and gradient rim-lighting on interactive cards.
3. **Harmonic Accent Gradients**: High-chroma Teal (`#2dd4bf`) to Electric Indigo (`#6366f1`) for primary actions and active states, balanced with Emerald (`#10b981`), Amber (`#f59e0b`), and Rose (`#f43f5e`) for state indicators.
4. **Fluid Motion & Micro-Interactions**: Page transition springs, card hover elevation, animated KPI numerical increments, and pulsing live status badges.
5. **Information Density with Breathing Room**: Tight typographic scale using Inter and JetBrains Mono for monetary values, timestamps, and confidence scores.

---

## 2. System Architecture & Component Hierarchy

```mermaid
flowchart TD
    subgraph Core["Next.js App Router (/app)"]
        RootLayout["RootLayout (Inter & JetBrains Mono)"]
        QueryProvider["TanStack Query Client Provider"]
        AuthBoundary["Session & Role Gate"]
    end

    subgraph Shell["Shell Layer (/components/AppShell)"]
        Sidebar["Collapsible Neon Sidebar"]
        Header["Glass Header + Org Switcher + Profile"]
        CmdK["Command Palette (⌘K)"]
        Breadcrumbs["Contextual Navigation"]
    end

    subgraph DesignSystem["Design System Atoms (/components/ui)"]
        GlassCard["GlassCard (Glow / Tilt / Hover)"]
        KPICard["KPICard (Animated Sparklines + Trend Diff)"]
        StatusBadge["StatusBadge (Pills with Pulse Rings)"]
        DataTable["DataTable (Sorting / Filtering / Pagination)"]
        ChartCard["ChartCard (Recharts Area / Bar / Radar)"]
        Timeline["TimelineItem (Agent Decision Trails)"]
        ConfirmDialog["ConfirmDialog (Modal with Backdrop Blur)"]
        Skeleton["Skeleton Shimmers"]
    end

    subgraph FeaturePages["Feature Pages"]
        Dashboard["Dashboard (/)"]
        Trends["Trends Explorer (/trends)"]
        TrendDetail["Trend Detail (/trends/[id])"]
        Catalog["Product Catalog (/catalog)"]
        Opportunities["Opportunities Kanban (/opportunities)"]
        Alerts["Alerts Engine (/alerts)"]
        Reports["Reports Hub (/reports)"]
        AdminIngest["Ingestion Dashboard (/admin/ingestion)"]
        AdminTargets["Target Registry (/admin/targets)"]
        AdminQuarantine["Quarantine Review (/admin/quarantine)"]
        AdminAgents["Agent Decision Logs (/admin/agents)"]
    end

    RootLayout --> QueryProvider --> AuthBoundary --> Shell
    Shell --> FeaturePages
    FeaturePages --> DesignSystem
```

---

## 3. Directory Layout

```
apps/web/
├── app/
│   ├── globals.css                # Tailwind v4 theme, fonts, neon animations
│   ├── layout.tsx                 # Root layout with providers & fonts
│   ├── page.tsx                   # Main Intelligence Dashboard
│   ├── login/page.tsx             # Animated auth login screen
│   ├── signup/page.tsx            # Animated auth registration
│   ├── onboarding/page.tsx        # Multi-step org configuration wizard
│   ├── trends/
│   │   ├── page.tsx               # Filterable trends explorer table
│   │   ├── [id]/page.tsx          # Deep dive: signal timeline & linked products
│   │   └── relevant/page.tsx      # Prioritized organization match matrix
│   ├── catalog/
│   │   ├── page.tsx               # Product catalog (grid/list + CSV upload)
│   │   └── [id]/page.tsx          # Product unit economics & mapped trends
│   ├── opportunities/
│   │   ├── page.tsx               # High-impact Kanban (ACT NOW / TEST / MONITOR)
│   │   └── [id]/page.tsx          # Strategy analysis, evidence & action planner
│   ├── alerts/page.tsx            # Rule builder, threshold tester & history
│   ├── reports/page.tsx           # Automated intelligence report generator
│   └── admin/
│       ├── page.tsx               # Platform overview & health metrics
│       ├── ingestion/page.tsx     # Pipeline status, token spend & trigger
│       ├── targets/
│       │   ├── page.tsx           # Scrape targets registry CRUD
│       │   └── [id]/page.tsx      # Target router breakdown & logs
│       ├── quarantine/page.tsx    # Failed extraction inspector & resolution
│       ├── agents/page.tsx        # Router/Extraction/QA agent audit trail
│       ├── clients/page.tsx       # Multi-tenant organization manager
│       ├── sources/page.tsx       # Ingestion source toggles & health
│       ├── trends/page.tsx        # Trend merge & review queue
│       ├── scoring-rules/page.tsx # Weight editor & simulation
│       └── monitoring/page.tsx    # Celery queue telemetry & audit logs
├── components/
│   ├── AppShell.tsx               # Primary layout with navigation & user context
│   ├── CommandPalette.tsx         # Quick navigation modal (Ctrl/Cmd + K)
│   ├── KPICard.tsx                # Metric container with delta and micro-chart
│   ├── DataTable.tsx              # Generic data grid with search, sort, filters
│   ├── ChartCard.tsx              # Recharts wrapper with custom tooltips
│   ├── StatusBadge.tsx            # Standardized color-coded status badge
│   ├── GlassCard.tsx              # Base glassmorphic panel container
│   ├── TimelineItem.tsx           # Sequential decision / log entry card
│   └── Providers.tsx              # QueryClient and Toast context wrapper
└── lib/
    ├── api.ts                     # Strongly-typed API client for all endpoints
    ├── session.ts                 # Client session management & auth persistence
    └── utils.ts                   # Formatting helpers, class mergers, colors
```

---

## 4. State Management & API Integration Strategy

### Client-to-API Communication:
- **Base Client (`lib/api.ts`)**: Built atop fetch with standard Bearer token injection, typed error propagation (`ApiError`), query parameter serialization, and response normalization.
- **Session Layer (`lib/session.ts`)**: Manages `access_token`, `organization_id`, and `role` stored in client storage with immediate memory fallback.
- **Data Caching & Invalidation (`@tanstack/react-query`)**:
  - Ingestion metrics poll with 10s intervals when pipeline active.
  - CRUD operations (Targets, Quarantine, Rules) execute optimistic updates or invalidate affected cache keys.
  - Stale-time tuned per entity (Trends: 60s, Dashboard: 30s, Static rules: 5min).

---

## 5. Security & Multi-Tenancy

1. **Role Enforcement**: UI conditionally renders administrative functions based on user role (`platform_admin`, `super_admin`, vs `client_user`).
2. **Tenant Scoping**: All catalog, trend relevance, and opportunity queries pass `organization_id` header or token context.
3. **Sanitization**: Raw HTML snippets in Quarantine Review are displayed inside sanitized monospace inspector views to prevent script execution.
