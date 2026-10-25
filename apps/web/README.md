# Nexsys Trend Intelligence — web app (`apps/web`)

The client app and the admin console of the **Nexsys Trend Intelligence** platform: Next.js 16.4 (React 19, Tailwind CSS 4,
Clerk sign-in, TanStack Query, Recharts), deployed on Vercel from `main` (app.trendintel.org). Tests: Vitest and Testing Library
(`npm test`), plus `npm run typecheck` and `npm run lint`, all run in CI. Updated 2026-10-25; the old feature list here described an
earlier standalone UI (Next.js 15, Framer Motion, admin ingestion/targets/quarantine/agents screens that no longer exist).

## Pages

The menu is defined in `lib/nav.ts`; `Ctrl+K` / `⌘K` opens a command palette (`components/CommandPalette.tsx`).

- **This week**: Dashboard (`/`), Buy List (`/buy-list`), Opportunities (`/opportunities`).
- **Market**: Trends (`/trends`, with Product Opportunities `/trends/relevant` and Market Research `/research` as tabs), Discover
  (`/discover`, with E-commerce News `/news`), Keywords (`/keywords`).
- **Your business**: Product Catalog (`/catalog`, product pages `/products/[id]`), Sales Data (`/sales`), Pricing (`/pricing`, with
  Deals `/deals`), Team (`/team`).
- **Reports & alerts**: Intelligence Reports (`/reports`), Alert Rules (`/alerts`).
- Sign-in `/login`, sign-up `/signup`, onboarding `/onboarding`, Shopify connection `/integrations`.
- **Platform admin** (separate menu): Overview (`/admin`), Organizations, Trend Review Queue, Sources, Creators, Scoring & Forecast
  Rules, Data Sufficiency, Pilot Metrics, Telemetry & Jobs (`/admin/...`).

## Getting Started

### Prerequisites
- Node.js 20+
- npm
- The API running locally (`npm run dev` forwards `/backend-api` to it, `next.config.ts`)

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
