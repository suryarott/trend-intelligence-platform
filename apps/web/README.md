# Nexsys Trend Intelligence — Frontend (`trend-intelligence-ui`)

Enterprise-grade Next.js 15 Web Application for the **Nexsys Trend Intelligence** platform.

## Key Features

- **Hyper-Modern Obsidian Glass Design**: Custom design system built with Tailwind CSS v4, dynamic glassmorphism (`backdrop-blur-xl`), and neon accents.
- **Micro-Animations & Visualizations**: Recharts sparklines, velocity trends, category distributions, and Framer Motion transitions.
- **Fast Navigation & Command Palette**: Press **`⌘K` / `Ctrl+K`** anywhere to search screens, routes, and pipeline tools.
- **Full Route Coverage (22 Routes)**:
  - **Intelligence**: Executive Dashboard (`/`), Trends Explorer (`/trends`), Trend Detail (`/trends/[id]`), Relevant Trends (`/trends/relevant`).
  - **Product Catalog**: Catalog grid/list with CSV upload (`/catalog`), Product Detail (`/products/[id]`).
  - **Workflows**: Opportunities Kanban (`/opportunities`), Opportunity Detail (`/opportunities/[id]`), Alert Rules (`/alerts`), Reports Hub (`/reports`).
  - **P1 Ingestion Console**: Pipeline Health Dashboard (`/admin/ingestion`), Target Registry CRUD (`/admin/targets`), Target Detail (`/admin/targets/[id]`), Quarantine Review Queue (`/admin/quarantine`), Agent Activity Audit Trail (`/admin/agents`).
  - **Platform Admin**: Admin Overview (`/admin`), Organizations (`/admin/clients`), Sources (`/admin/sources`), Scoring Weights Simulator (`/admin/scoring-rules`), Queue Telemetry (`/admin/monitoring`).

## Getting Started

### Prerequisites
- Node.js 20+
- npm

### Development
```bash
npm install
npm run dev
```
Open [http://localhost:3000](http://localhost:3000) to view the application.

### Production Build
```bash
npm run build
npm run start
```

### Architecture Documentation
See [`docs/FRONTEND_ARCHITECTURE.md`](./docs/FRONTEND_ARCHITECTURE.md) and [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) for full architectural blueprints.
