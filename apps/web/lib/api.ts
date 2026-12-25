/**
 * Thin fetch wrapper for the FastAPI backend (apps/api). Every call site
 * gets a consistent error shape (ApiError, with the FastAPI `detail`
 * string surfaced) instead of each page re-parsing failed responses.
 */

import { clearSession } from "@/lib/session";

// In local development, proxy through Next so the browser only needs access
// to the web origin; next.config.ts forwards these requests to the API.
const API_URL = process.env.NODE_ENV === "development"
  ? "/backend-api"
  : process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
// Start of the API's SUSPENDED_DETAIL and REMOVED_DETAIL (apps/api/app/org_status.py).
const SUSPENDED_MESSAGE = "This organization is suspended";
const REMOVED_MESSAGE = "This account was removed";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

interface RequestOptions {
  method?: string;
  token?: string;
  json?: unknown;
  formData?: FormData;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.json !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(`${API_URL}${path}`, {
    method: options.method ?? (options.json || options.formData ? "POST" : "GET"),
    headers,
    body: options.formData ?? (options.json !== undefined ? JSON.stringify(options.json) : undefined),
  });

  return handleResponse<T>(res);
}

// Query-string params for GET filters (§27.8/27.9's Filters rows) —
// undefined/empty values are dropped rather than sent as literal "undefined".
function query(params: Record<string, string | number | boolean | undefined>): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {
      // body wasn't JSON — fall back to statusText above
    }
    // An admin suspended this organization, or removed this member from it, while the user was signed in: end the session
    // and go to sign-in, which shows the same message when Clerk signs them straight back in.
    if (res.status === 403 && typeof detail === "string" && (detail.startsWith(SUSPENDED_MESSAGE) || detail.startsWith(REMOVED_MESSAGE))
        && typeof window !== "undefined") {
      clearSession();
      // A full reload on purpose (this module has no router): it resets every page's state.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.href = "/login";
    }
    throw new ApiError(res.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// --- auth --------------------------------------------------------------

export interface AuthSession {
  access_token: string;
  organization_id: string;
  role: string;
}

/** A new organisation (`organizationName`), or joining one through an invite link (`inviteToken`, no name needed). */
export function signup(identityToken: string, organizationName: string | null, email?: string, inviteToken?: string) {
  return request<AuthSession>("/auth/signup", {
    token: identityToken,
    json: { organization_name: organizationName, email: email ?? null, invite_token: inviteToken ?? null },
  });
}

// --- team (apps/api app/routers/team.py) ---

export interface TeamMember { id: string; email: string; role: string; status: string; joined_at: string; you: boolean } // status: active | removed
export interface TeamInvite { id: string; email: string; role: string; created_at: string; expires_at: string }
export interface Team { members: TeamMember[]; invites: TeamInvite[] }
export interface InviteCreated extends TeamInvite { link: string; emailed: boolean } // the link is shown once

export function getTeam(token: string) {
  return request<Team>("/team", { token });
}

export function createInvite(token: string, email: string, role: string) {
  return request<InviteCreated>("/team/invites", { method: "POST", token, json: { email, role } });
}

export function revokeInvite(token: string, id: string) {
  return request<void>(`/team/invites/${id}`, { method: "DELETE", token });
}

export function changeMemberRole(token: string, id: string, role: string) {
  return request<TeamMember>(`/team/members/${id}`, { method: "PATCH", token, json: { role } });
}

export function removeMember(token: string, id: string) {
  return request<TeamMember>(`/team/members/${id}`, { method: "DELETE", token });
}

export function restoreMember(token: string, id: string) {
  return request<TeamMember>(`/team/members/${id}/restore`, { method: "POST", token });
}

// --- billing (apps/api app/routers/billing.py; plans and limits in app/plans.py) ---

export interface BillingUsage { used: number; limit: number }
export interface BillingPlan { key: string; name: string; products: number; price_tracked: number; users: number; purchasable: boolean }
export interface Billing {
  plan: string;
  plan_name: string;
  billing_status: "none" | "active" | "past_due" | "canceled";
  access: "active" | "grace" | "lapsed";
  provider: "stripe" | "razorpay";
  trial_ends_at: string | null;
  current_period_end: string | null;
  can_manage: boolean;
  products: BillingUsage;
  price_tracked: BillingUsage;
  users: BillingUsage;
  plans: BillingPlan[];
}

export function getBilling(token: string) {
  return request<Billing>("/billing", { token });
}

/** The provider's payment page (Stripe Checkout or Razorpay) to send the browser to. */
export function startCheckout(token: string, plan: string) {
  return request<{ url: string }>("/billing/checkout", { method: "POST", token, json: { plan } });
}

/** Stripe's Customer Portal: change card or plan, cancel, invoices. */
export function openBillingPortal(token: string) {
  return request<{ url: string }>("/billing/portal", { method: "POST", token });
}

export function login(identityToken: string) {
  return request<AuthSession>("/auth/login", { method: "POST", token: identityToken });
}

// --- organizations -------------------------------------------------------

export interface Organization {
  id: string;
  name: string;
  industry: string | null;
  industries: string[];
  primary_market: string | null;
  price_position: string | null;
  website_domain?: string | null; // the client's own site for the Google rank tracker
  status: string;
}

export function getMyOrganization(token: string) {
  return request<Organization>("/organizations/me", { token });
}

export function updateMyOrganization(
  token: string,
  payload: Partial<Pick<Organization, "name" | "industries" | "primary_market" | "price_position" | "website_domain">>,
) {
  return request<Organization>("/organizations/me", { method: "PATCH", token, json: payload });
}

// --- business profile ----------------------------------------------------

export interface BusinessProfile {
  organization_id: string;
  audience_description: string | null;
  geography: string[] | null;
  price_position: string | null;
  brand_constraints: string[] | null;
  competitors: string[] | null;
}

export function getBusinessProfile(token: string, orgId: string) {
  return request<BusinessProfile>(`/business-profiles/${orgId}`, { token });
}

export function updateBusinessProfile(
  token: string,
  orgId: string,
  payload: Partial<Omit<BusinessProfile, "organization_id">>,
) {
  return request<BusinessProfile>(`/business-profiles/${orgId}`, { method: "PUT", token, json: payload });
}

// --- products / catalog ---------------------------------------------------

export interface Product {
  id: string;
  name: string;
  description: string | null;
  category: string | null;
  tags: string[] | null;
  attributes: Record<string, unknown> | null;
  source: string;
  status: string;
  sku: string | null;
  image_url: string | null;
  price: number | null;
  launch_date: string | null; // YYYY-MM-DD: when it went (or goes) on sale; lines similar products up for a launch forecast
  flipkart_fsn?: string | null; // the client's own Flipkart listing (FSN, 16 letters and digits): India rank, listing gaps, velocity
  search_phrase: string | null; // what the collectors search (Google, Amazon, Flipkart): the AI's 2-3 words, or the client's own
}

export function listProducts(token: string) {
  return request<Product[]>("/products", { token });
}

export function createProduct(
  token: string,
  payload: {
    name: string;
    description?: string;
    sku?: string;
    image_url?: string;
    price?: number;
    launch_date?: string;
    current_stock?: number;
    avg_weekly_sell_through?: number;
    lead_time_days?: number;
    moq?: number;
    unit_cost?: number;
  },
) {
  return request<Product>("/products", { method: "POST", token, json: payload });
}

export function updateProduct(token: string, productId: string, payload: Partial<Product>) {
  return request<Product>(`/products/${productId}`, { method: "PATCH", token, json: payload });
}

export function deleteProduct(token: string, productId: string) {
  return request<void>(`/products/${productId}`, { method: "DELETE", token });
}

/** Deletes every product in the catalog (not market ideas); returns how many. */
export function deleteCatalog(token: string) {
  return request<{ deleted: number }>("/products", { method: "DELETE", token });
}

export interface CatalogUpload {
  id: string;
  filename: string;
  status: "pending" | "processing" | "completed" | "failed";
  total_rows: number | null;
  success_count: number;
  error_count: number;
  errors: { row: number; severity: "error" | "warning" | "info"; message: string }[] | null;
}

export function uploadCatalog(token: string, file: File) {
  const formData = new FormData();
  formData.append("file", file);
  return request<CatalogUpload>("/products/catalog/upload", { method: "POST", token, formData });
}

export function getCatalogUpload(token: string, uploadId: string) {
  return request<CatalogUpload>(`/products/catalog/uploads/${uploadId}`, { token });
}

// --- sales history (feeds forecasting) -------------------------------------------

export type SalesUpload = CatalogUpload;

export interface SalesSummary {
  days_recorded: number;
  first_date: string | null;
  last_date: string | null;
  weeks_of_history: number;
  forecasting_ready: boolean;
  weeks_until_ready: number;
  skus: number;
  matched_skus: number;
  unmatched_skus: string[];
  unmatched_sku_count: number;
  units_last_30_days: number;
  recent_uploads: {
    id: string;
    filename: string;
    status: string;
    success_count: number;
    error_count: number;
    created_at: string | null;
  }[];
}

export function uploadSales(token: string, file: File) {
  const formData = new FormData();
  formData.append("file", file);
  return request<SalesUpload>("/sales/upload", { method: "POST", token, formData });
}

export function getSalesUpload(token: string, uploadId: string) {
  return request<SalesUpload>(`/sales/uploads/${uploadId}`, { token });
}

export function getSalesSummary(token: string) {
  return request<SalesSummary>("/sales/summary", { token });
}

// --- Shopify connection (per client) ---------------------------------------------

export interface ShopifyStatus {
  available: boolean;
  connected: boolean;
  shop_domain: string | null;
  status: "active" | "error" | "revoked" | null;
  last_synced_at: string | null;
  last_error: string | null;
  connected_at: string | null;
}

export function getShopifyStatus(token: string) {
  return request<ShopifyStatus>("/integrations/shopify", { token });
}

export function startShopifyInstall(token: string, shop: string) {
  return request<{ authorize_url: string }>("/integrations/shopify/install", { method: "POST", token, json: { shop } });
}

export function completeShopifyInstall(token: string, params: Record<string, string>) {
  return request<ShopifyStatus>("/integrations/shopify/callback", { method: "POST", token, json: { params } });
}

export function syncShopifyNow(token: string) {
  return request<{ queued: boolean }>("/integrations/shopify/sync", { method: "POST", token });
}

export function disconnectShopify(token: string) {
  return request<void>("/integrations/shopify", { method: "DELETE", token });
}

export function getProduct(token: string, productId: string) {
  return request<Product>(`/products/${productId}`, { token });
}

export interface ProductTrend {
  trend_id: string;
  trend_name: string;
  match_score: number;
  // null until score_trend_relevance/score_opportunities has run for this
  // (trend, org) pair — see app/routers/products.py's ProductTrendResponse.
  opportunity: number | null;
  action: string | null;
}

export function getProductTrends(token: string, productId: string) {
  return request<ProductTrend[]>(`/products/${productId}/trends`, { token });
}

// --- inventory / purchase recommendations (Addendum §42) -------------------

export interface ProductInventory {
  product_id: string;
  current_stock: number | null;
  avg_weekly_sell_through: number | null;
  lead_time_days: number | null;
  safety_stock_days: number;
  moq: number;
  supplier: string | null;
  /** What one unit costs the client to buy, in the organization's currency; null = not known. */
  unit_cost: number | null;
}

export function getProductInventory(token: string, productId: string) {
  return request<ProductInventory>(`/products/${productId}/inventory`, { token });
}

export function updateProductInventory(
  token: string,
  productId: string,
  payload: Partial<Omit<ProductInventory, "product_id">>,
) {
  return request<ProductInventory>(`/products/${productId}/inventory`, { method: "PATCH", token, json: payload });
}

export interface PurchaseRecommendation {
  product_id: string;
  trend_id: string | null;
  // null on the opportunity-scoped endpoint below, which doesn't join it in.
  trend_name?: string | null;
  demand_uplift_multiplier: number;
  projected_demand_units: number;
  safety_stock_units: number;
  recommended_qty: number;
  risk_level: "CRITICAL" | "WARNING" | "OK";
  trend_driven: boolean;
  computed_at: string;
}

export function getProductPurchaseRecommendations(token: string, productId: string) {
  return request<PurchaseRecommendation[]>(`/products/${productId}/purchase-recommendation`, { token });
}

export function getOpportunityPurchaseRecommendation(token: string, opportunityId: string) {
  return request<PurchaseRecommendation | null>(`/opportunities/${opportunityId}/purchase-recommendation`, { token });
}

// --- demand signal (Sprint 12, docs/FORECASTING_ENGINE_PLAN.md §3.2) -------

export interface ProductDemandSignal {
  product_id: string;
  trend_id: string | null;
  trend_name: string | null;
  demand_signal: number;
  // The §2 cold-start fallback tier that actually produced this row —
  // label it honestly rather than presenting a category-level estimate
  // as product-specific.
  signal_level: "product" | "category" | "neutral_prior";
  opportunity_contribution: number | null;
  search_volume_contribution: number | null;
  category_contribution: number | null;
  lifecycle_contribution: number | null;
  confidence: number | null;
  forecast_rules_version: string;
  computed_at: string;
}

export function getProductDemandSignal(token: string, productId: string) {
  return request<ProductDemandSignal[]>(`/products/${productId}/demand-signal`, { token });
}

// --- trends ----------------------------------------------------------------

export interface Trend {
  id: string;
  name: string;
  status: string;
  trend_type: string[] | null;
  category: string[] | null;
  classification_confidence: number | null;
  classification_needs_review: boolean;
  lifecycle_stage: string | null;
  source_count: number;
  signal_count: number;
  total_engagement: number;
  merged_into_id: string | null;
  // §27.8's "Relevant?" column — a TrendRelevanceScore exists for the
  // caller's own org (app/routers/trends.py).
  relevant: boolean;
  // This org's most recently computed TrendStrength; null until
  // score_trend_relevance has run for this (trend, org) pair.
  trend_strength: number | null;
  // Explicit organization links. Industry ideas are not products the client sells.
  matched_catalog_products: string[];
  suggested_products: string[];
}

export interface TrendSignal {
  id: string;
  source: string;
  raw_text: string;
  language: string | null;
  engagement: number | null;
  // Evidence (migration 0037) — null where the source doesn't provide it.
  url: string | null;
  published_at: string | null;
  ingested_at: string | null;
  query: string | null;
  metrics: Record<string, number> | null;
}

export interface MappedProduct {
  product_id: string;
  product_name: string;
  match_score: number;
  in_catalogue: boolean; // false = a market idea from the client's industries, not a product they sell
}

export interface TrendDetail extends Trend {
  signals: TrendSignal[];
  aliases: string[];
  mapped_products: MappedProduct[];
}

export function listTrends(
  token: string,
  filters: { trend_type?: string; category?: string; lifecycle_stage?: string; search?: string } = {},
) {
  return request<Trend[]>(`/trends${query(filters)}`, { token });
}

export function getTrend(token: string, trendId: string) {
  return request<TrendDetail>(`/trends/${trendId}`, { token });
}

export interface RelevantTrend {
  trend_id: string;
  trend_name: string;
  trend_type: string[] | null;
  lifecycle_stage: string | null;
  trend_strength: number;
  client_relevance: number;
  opportunity: number | null;
  confidence: number | null;
  action: string;
  opportunity_status: string;
  opportunity_id: string;
  matched_catalog_products?: string[];
  suggested_products?: string[];
}

export function getRelevantTrends(token: string, filters: { action?: string; lifecycle_stage?: string } = {}) {
  return request<RelevantTrend[]>(`/trends/relevant${query(filters)}`, { token });
}

// --- opportunities -----------------------------------------------------------

export interface OpportunitySummary {
  id: string;
  trend_id: string;
  trend_name: string;
  action: string;
  status: string;
  opportunity: number | null;
  confidence: number | null;
  lifecycle_stage: string | null;
  created_at: string;
}

export interface OpportunityExplanation {
  why_matched: string;
  evidence_links: string[];
  affected_products: string[];
  lifecycle: string;
  confidence: number;
  risks: string[];
  suggested_next_step: string;
}

export interface OpportunityDetail extends OpportunitySummary {
  explanation: OpportunityExplanation | null;
}

export function listOpportunities(token: string, opts: { top?: boolean; limit?: number } = {}) {
  return request<OpportunitySummary[]>(`/opportunities${query(opts)}`, { token });
}

export function getOpportunity(token: string, opportunityId: string) {
  return request<OpportunityDetail>(`/opportunities/${opportunityId}`, { token });
}

export function actOnOpportunity(token: string, opportunityId: string) {
  return request<OpportunitySummary>(`/opportunities/${opportunityId}/act`, { method: "POST", token });
}

export function dismissOpportunity(token: string, opportunityId: string) {
  return request<OpportunitySummary>(`/opportunities/${opportunityId}/dismiss`, { method: "POST", token });
}

export interface OpportunityFeedback {
  opportunity_id: string;
  rating: "accurate" | "inaccurate";
  note: string | null;
  submitted_at: string;
}

export function getOpportunityFeedback(token: string, opportunityId: string) {
  return request<OpportunityFeedback | null>(`/opportunities/${opportunityId}/feedback`, { token });
}

export function submitOpportunityFeedback(
  token: string,
  opportunityId: string,
  rating: "accurate" | "inaccurate",
  note?: string
) {
  return request<OpportunityFeedback>(`/opportunities/${opportunityId}/feedback`, {
    method: "POST",
    token,
    json: { rating, note: note || null },
  });
}

// --- alerts ------------------------------------------------------------------

export interface AlertRule {
  id: string;
  name: string;
  rule_json: Record<string, unknown>;
  channel: string;
  webhook_url: string | null;
  active: boolean;
  created_at: string;
}

/** Which organization emails the signed-in user gets: each user chooses for themselves. */
export interface EmailChoices {
  email_alerts: boolean;
  email_reports: boolean;
}

export function getMyEmailChoices(token: string) {
  return request<EmailChoices>("/auth/me/emails", { token });
}

export function setMyEmailChoices(token: string, payload: Partial<EmailChoices>) {
  return request<EmailChoices>("/auth/me/emails", { method: "PATCH", token, json: payload });
}

export function listAlertRules(token: string) {
  return request<AlertRule[]>("/alerts", { token });
}

export function createAlertRule(
  token: string,
  payload: { name: string; rule_json: Record<string, unknown>; channel: string; webhook_url?: string },
) {
  return request<AlertRule>("/alerts", { method: "POST", token, json: payload });
}

export function updateAlertRule(token: string, ruleId: string, payload: Partial<Omit<AlertRule, "id" | "created_at">>) {
  return request<AlertRule>(`/alerts/${ruleId}`, { method: "PUT", token, json: payload });
}

export function deleteAlertRule(token: string, ruleId: string) {
  return request<void>(`/alerts/${ruleId}`, { method: "DELETE", token });
}

export interface AlertHistoryItem {
  id: string;
  alert_rule_id: string;
  opportunity_id: string;
  message: string;
  channel: string;
  status: string;
  dispatched_at: string;
}

export function listAlertHistory(token: string) {
  return request<AlertHistoryItem[]>("/alerts/history", { token });
}

// --- reports (§27.14) ---------------------------------------------------------

export interface ReportSchedule {
  id: string;
  cadence: string;
  day_of_week: number;
  hour: number;
  active: boolean;
  last_sent_at: string | null;
}

export interface GeneratedReportSummary {
  id: string;
  period_start: string;
  period_end: string;
  format: string;
  email_status: string;
  /** Per Slack/WhatsApp destination, whether the brief went out; null when there was none (or the report was made on demand). */
  channel_status?: DeliveryOutcome[] | null;
  generated_at: string;
}

export type DigestDestinationKind = "slack" | "whatsapp";

/** A Slack webhook or WhatsApp number the weekly brief also goes to; only its masked hint ever leaves the server. */
export interface DigestDestination {
  id: string;
  kind: DigestDestinationKind;
  hint: string;
  created_at: string;
  /** A WhatsApp number of the signed-in user's own: only its owner sees, tests or removes it. */
  mine: boolean;
}

export interface DeliveryOutcome {
  kind: DigestDestinationKind;
  hint: string;
  status: "sent" | "failed";
  error: string | null;
}

export interface GeneratedReportDetail extends GeneratedReportSummary {
  content: string;
}

export interface ReportsOverview {
  schedule: ReportSchedule | null;
  past_reports: GeneratedReportSummary[];
}

export function getReportsOverview(token: string) {
  return request<ReportsOverview>("/reports", { token });
}

export function scheduleReport(token: string, payload: { day_of_week: number; hour: number }) {
  return request<ReportSchedule>("/reports/schedule", { method: "POST", token, json: payload });
}

export function updateReportSchedule(token: string, scheduleId: string, active: boolean) {
  return request<ReportSchedule>(`/reports/schedule/${scheduleId}${query({ active })}`, { method: "PUT", token });
}

export function generateReportNow(token: string) {
  return request<GeneratedReportDetail>("/reports/generate", { method: "POST", token });
}

export function getReport(token: string, reportId: string) {
  return request<GeneratedReportDetail>(`/reports/${reportId}`, { token });
}

export function listDigestDestinations(token: string) {
  return request<DigestDestination[]>("/reports/destinations", { token });
}

export function addDigestDestination(token: string, payload: { kind: DigestDestinationKind; target: string; consent?: boolean }) {
  return request<DigestDestination>("/reports/destinations", { method: "POST", token, json: payload });
}

export function removeDigestDestination(token: string, destinationId: string) {
  return request<void>(`/reports/destinations/${destinationId}`, { method: "DELETE", token });
}

export function testDigestDestination(token: string, destinationId: string) {
  return request<DeliveryOutcome>(`/reports/destinations/${destinationId}/test`, { method: "POST", token });
}

// --- admin (§26/§27.18-27.23) --------------------------------------------------

export interface AdminOverview {
  active_clients: number;
  trends_tracked: number;
  trends_multi_source: number; // of them, backed by 2+ distinct sources
  jobs_failing: number;
  avg_score_latency_seconds: number | null;
  signal_volume_last_7d: { day: string; count: number }[];
}

export function getAdminOverview(token: string) {
  return request<AdminOverview>("/admin/overview", { token });
}

export interface AdminOrganization {
  id: string;
  name: string;
  status: string;
  product_count: number;
  onboarded: boolean;
  health: string;
  created_at: string;
  plan: string; // pilot | starter | growth | scale | enterprise
  billing_status: string; // none | active | past_due | canceled
  trial_ends_at: string | null; // a pilot's end; null = no end
}

export function listAdminOrganizations(token: string) {
  return request<AdminOrganization[]>("/admin/organizations", { token });
}

export function updateAdminOrganization(token: string, orgId: string, orgStatus: string) {
  return request<AdminOrganization>(`/admin/organizations/${orgId}`, { method: "PUT", token, json: { status: orgStatus } });
}

/** Grant a plan without a payment (a pilot, or an enterprise deal invoiced by hand); trialEndsAt only applies to a pilot. */
export function updateAdminOrganizationPlan(token: string, orgId: string, plan: string, trialEndsAt: string | null) {
  return request<AdminOrganization>(`/admin/organizations/${orgId}/plan`, { method: "PUT", token, json: { plan, trial_ends_at: trialEndsAt } });
}

export interface ReviewQueueItem {
  id: string;
  trend_id: string;
  trend_name: string;
  candidate_trend_id: string;
  candidate_trend_name: string;
  similarity: number;
  reason: string;
  status: string;
  created_at: string;
}

export function getReviewQueue(token: string) {
  return request<ReviewQueueItem[]>("/admin/trends/review-queue", { token });
}

export function mergeReviewItem(token: string, itemId: string) {
  return request<ReviewQueueItem>(`/admin/trends/review-queue/${itemId}/merge`, { method: "POST", token });
}

export function keepSeparateReviewItem(token: string, itemId: string) {
  return request<ReviewQueueItem>(`/admin/trends/review-queue/${itemId}/keep-separate`, { method: "POST", token });
}

export interface AdminSource {
  id: string;
  name: string;
  category: string;
  status: string;
  enabled: boolean;
  last_success_at: string | null;
  error_rate: number | null;
  consecutive_failures: number;
  legal_basis: string | null;
  toggleable: boolean;
}

export function listAdminSources(token: string) {
  return request<AdminSource[]>("/admin/sources", { token });
}

export function updateAdminSource(token: string, sourceId: string, enabled: boolean) {
  return request<AdminSource>(`/admin/sources/${sourceId}`, { method: "PUT", token, json: { enabled } });
}

export function retryAdminSource(token: string, sourceId: string) {
  return request<AdminSource>(`/admin/sources/${sourceId}/retry`, { method: "POST", token });
}

// --- platform switches (apps/api/app/routers/admin_switches.py) ---

export interface PlatformSwitch {
  name: string;
  label: string;
  enabled: boolean;
  updated_at: string | null;
}

export function listAdminSwitches(token: string) {
  return request<PlatformSwitch[]>("/admin/switches", { token });
}

export function setAdminSwitch(token: string, name: string, enabled: boolean) {
  return request<PlatformSwitch>(`/admin/switches/${name}`, { method: "PUT", token, json: { enabled } });
}

// --- ingestion engine ---------------------------------------------------

export interface IngestionSourceSummary {
  name: string;
  status: string;
  enabled: boolean;
  last_success_at: string | null;
  staged_pending: number;
  signals_ingested_24h: number;
}

export interface StagedSignalRow {
  id: string;
  source: string;
  raw_text: string;
  engagement: number | null;
  scraped_at: string;
  processed_at: string | null;
}

export interface IngestionOverview {
  sources: IngestionSourceSummary[];
  recent_staged_signals: StagedSignalRow[];
}

export function getIngestionOverview(token: string) {
  return request<IngestionOverview>("/admin/ingestion", { token });
}

export interface AdminScoringRule {
  id: string;
  version: string;
  // Two levels deep in practice — some groups' values are themselves
  // {sub_key: number} lookup tables (e.g. opportunity.timing_multiplier),
  // not a flat number like every other weight.
  params_json: Record<string, Record<string, number | Record<string, number>>>;
  active: boolean;
  published_at: string | null;
  created_at: string;
  created_by: string | null;
}

export function listScoringRules(token: string) {
  return request<AdminScoringRule[]>("/admin/scoring-rules", { token });
}

export function createScoringRuleDraft(token: string, payload: { version: string; params_json: Record<string, unknown> }) {
  return request<AdminScoringRule>("/admin/scoring-rules", { method: "POST", token, json: payload });
}

export interface SimulateRow {
  trend_id: string;
  trend_name: string;
  organization_id: string;
  current_trend_strength: number;
  simulated_trend_strength: number;
  current_client_relevance: number;
  simulated_client_relevance: number;
}

export function simulateScoringRule(token: string, version: string) {
  return request<SimulateRow[]>(`/admin/scoring-rules/${encodeURIComponent(version)}/simulate`, { method: "POST", token });
}

export function publishScoringRule(token: string, version: string) {
  return request<AdminScoringRule>(`/admin/scoring-rules/${encodeURIComponent(version)}/publish`, { method: "POST", token });
}

export function rollbackScoringRule(token: string, version: string) {
  return request<AdminScoringRule>("/admin/scoring-rules/rollback", { method: "POST", token, json: { version } });
}

export interface AdminJobStatus {
  job_name: string;
  last_run_id: string | null;
  started_at: string | null;
  finished_at: string | null;
  status: string | null;
  duration_seconds: number | null;
  expected: string | null; // how often it should run ("every 6 hours"); null for jobs started on demand
  overdue: boolean; // it has not started for longer than that allows
}

export function listAdminJobs(token: string) {
  return request<AdminJobStatus[]>("/admin/jobs", { token });
}

// --- batch job alerts for the platform admins (apps/api/app/routers/admin_alerts.py) ---

export interface AdminAlert {
  id: string;
  kind: "job_failed" | "job_missed" | "paid_skipped" | "daily_summary";
  job_name: string | null;
  message: string;
  count: number; // runs that showed this problem
  first_seen_at: string;
  last_seen_at: string;
  emailed: boolean;
  state: "open" | "acknowledged" | "resolved" | "info";
  details: Record<string, unknown> | null;
}

export function listAdminAlerts(token: string) {
  return request<{ open: AdminAlert[]; recent: AdminAlert[] }>("/admin/alerts", { token });
}

export function acknowledgeAdminAlert(token: string, id: string) {
  return request<AdminAlert>(`/admin/alerts/${id}/acknowledge`, { method: "POST", token });
}

export function acknowledgeAllAdminAlerts(token: string) {
  return request<{ acknowledged: number }>("/admin/alerts/acknowledge-all", { method: "POST", token });
}

export interface AdminLogEntry {
  id: string;
  job_name: string;
  started_at: string;
  error_message: string | null;
}

export function listAdminLogs(token: string) {
  return request<AdminLogEntry[]>("/admin/jobs/logs", { token });
}

export function retryAdminJob(token: string, jobName: string) {
  return request<{ dispatched: string }>(`/admin/jobs/${jobName}/retry`, { method: "POST", token });
}

// Sprint 10 — §37 NFR "Audit logging". Immutable (migration 0015 revokes
// UPDATE/DELETE from app_user on this table) — there's no edit/delete
// action here for that reason, this is read-only by design.
export interface AdminAuditLog {
  id: string;
  actor_user_id: string | null;
  organization_id: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  details_json: Record<string, unknown> | null;
  created_at: string;
}

export function listAuditLogs(token: string) {
  return request<AdminAuditLog[]>("/admin/audit-logs", { token });
}

// --- forecast rules (Sprint 14, docs/FORECASTING_ENGINE_PLAN.md) ----------
// Same versioned-formula shape as AdminScoringRule above, but
// params_json's own shape differs: a nested "demand_signal" weight group
// (itself containing a further-nested "lifecycle_multiplier" lookup, same
// as scoring_rules' own timing_multiplier), plus a bare top-level number
// ("confidence_gate") and a second flat group
// ("purchase_recommendation_external_adjustment") — not the uniform
// "every top-level key is a weight group" shape AdminScoringRule's editor
// assumes, which is why this gets its own (simpler, shape-specific)
// editor component rather than reusing that one's generic renderer.
export interface AdminForecastRule {
  id: string;
  version: string;
  params_json: {
    demand_signal: {
      opportunity_weight: number;
      search_volume_growth_weight: number;
      category_popularity_weight: number;
      lifecycle_weight: number;
      lifecycle_multiplier: Record<string, number>;
    };
    confidence_gate: number;
    purchase_recommendation_external_adjustment: {
      weight: number;
      min_multiplier: number;
      max_multiplier: number;
    };
  };
  active: boolean;
  published_at: string | null;
  created_at: string;
  created_by: string | null;
}

export function listForecastRules(token: string) {
  return request<AdminForecastRule[]>("/admin/forecast-rules", { token });
}

export function createForecastRuleDraft(token: string, payload: { version: string; params_json: AdminForecastRule["params_json"] }) {
  return request<AdminForecastRule>("/admin/forecast-rules", { method: "POST", token, json: payload });
}

export interface ForecastSimulateRow {
  product_id: string;
  trend_id: string | null;
  organization_id: string;
  current_demand_signal: number;
  simulated_demand_signal: number;
}

export function simulateForecastRule(token: string, version: string) {
  return request<ForecastSimulateRow[]>(`/admin/forecast-rules/${encodeURIComponent(version)}/simulate`, { method: "POST", token });
}

export function publishForecastRule(token: string, version: string) {
  return request<AdminForecastRule>(`/admin/forecast-rules/${encodeURIComponent(version)}/publish`, { method: "POST", token });
}

export function rollbackForecastRule(token: string, version: string) {
  return request<AdminForecastRule>("/admin/forecast-rules/rollback", { method: "POST", token, json: { version } });
}

// --- data sufficiency by org (Sprint 14) -----------------------------------

export interface AdminDataSufficiencyRow {
  organization_id: string;
  organization_name: string;
  weeks_of_history: number;
  sufficient: boolean;
  forecast_outcomes_active: boolean;
}

export function listDataSufficiency(token: string) {
  return request<AdminDataSufficiencyRow[]>("/admin/data-sufficiency", { token });
}

// --- admin pilot metrics (Precision@10, adoption) --------------------------------

export interface AdminPilotMetricsRow {
  organization_id: string;
  organization_name: string;
  surfaced: number;
  acted: number;
  adoption_rate: number | null;
  top10_rated: number;
  top10_accurate: number;
  precision_at_10: number | null;
  meets_precision_target: boolean | null;
  meets_adoption_target: boolean | null;
}

export interface AdminPilotMetrics {
  window_days: number;
  precision_target: number;
  adoption_target: number;
  organizations: AdminPilotMetricsRow[];
}

export function getPilotMetrics(token: string, days = 14) {
  return request<AdminPilotMetrics>(`/admin/pilot-metrics?days=${days}`, { token });
}

/** What each client did in the window, counted from the records their actions leave (apps/api/app/routers/admin_pilot_metrics.py). */
export interface AdminPilotActivityRow {
  organization_id: string;
  organization_name: string;
  joined_at: string;
  products: number;
  first_value_minutes: number | null;
  analysis_runs: number;
  followed_prices: number;
  price_changes: number;
  demand_signals: number;
  actions: number;
  last_activity_at: string | null;
}

export interface AdminPilotActivity {
  window_days: number;
  organizations: AdminPilotActivityRow[];
}

/** The pooled, anonymous accuracy record across every client (apps/api app/outcomes.py accuracy_record): shares only once ready. */
export interface AccuracyRecord {
  ready: boolean;
  weeks: number;
  clients: number;
  judged: number;
  right_sized: number;
  too_little: number;
  too_much: number;
  unclear: number;
  min_weeks: number;
  min_judged: number;
  tolerance_pct: number;
  pct_right: number | null; // a fraction, 0.79 = 79%
  forecast_wmape: number | null;
  naive_wmape: number | null;
  improvement_pct: number | null;
}

export function getAccuracyRecord(token: string) {
  return request<AccuracyRecord>("/admin/pilot-metrics/accuracy", { token });
}

export function getPilotActivity(token: string, days = 14) {
  return request<AdminPilotActivity>(`/admin/pilot-metrics/activity?days=${days}`, { token });
}

// --- product enrichment (Google Shopping via DataForSEO Merchant API) ---------------

export interface EnrichmentCandidate {
  listing_id: string;
  title: string;
  price: number | null;
  currency: string | null;
  seller: string | null;
  rating: { value: number; votes: number | null; max: number | null } | null;
  image_url: string | null;
  shopping_url: string | null;
}

export interface EnrichmentDetails {
  listing_id: string;
  title: string | null;
  description: string | null;
  images: string[];
  features: string[];
  specifications: { group: string | null; name: string; value: string }[];
  sellers: { name: string | null; url: string | null; price: number | null; currency: string | null; availability: string | null }[];
  price_min: number | null;
  price_max: number | null;
  currency: string | null;
}

export interface ProductEnrichment {
  id: string;
  product_id: string;
  status: "searching" | "candidates_ready" | "fetching_details" | "done" | "dismissed" | "failed";
  search_keyword: string;
  candidates: EnrichmentCandidate[] | null;
  selected_listing_id: string | null;
  details: EnrichmentDetails | null;
  error: string | null;
  cost_usd: number;
  created_at: string | null;
}

export function getProductEnrichment(token: string, productId: string) {
  return request<ProductEnrichment | null>(`/products/${productId}/enrichment`, { token });
}

export function startProductEnrichment(token: string, productId: string, keyword?: string) {
  return request<ProductEnrichment>(`/products/${productId}/enrichment`, {
    method: "POST",
    token,
    json: { keyword: keyword || null },
  });
}

export function selectEnrichmentListing(token: string, productId: string, listingId: string) {
  return request<ProductEnrichment>(`/products/${productId}/enrichment/select`, {
    method: "POST",
    token,
    json: { listing_id: listingId },
  });
}

export function dismissProductEnrichment(token: string, productId: string) {
  return request<ProductEnrichment>(`/products/${productId}/enrichment/dismiss`, { method: "POST", token });
}

export function startEnrichmentBatch(token: string, limit = 10) {
  return request<ProductEnrichment[]>("/products/enrichment/batch", { method: "POST", token, json: { limit } });
}


// --- market research (Google Trends via DataForSEO; apps/api/app/routers/research.py) ---

export type ResearchLocation = "worldwide" | "US" | "GB" | "CA" | "AU" | "IN" | "DE";
export type ResearchRange = "past_90_days" | "past_12_months" | "past_5_years";

export interface ResearchKeywordSummary {
  keyword: string;
  latest: number;
  change_pct: number | null;
  direction: "rising" | "steady" | "falling";
  average: number;
  peak_date: string;
  peak_value: number;
  peak_month: string | null;
  headline: string;
}

export interface ResearchRelatedItem {
  name: string;
  kind?: string;
  value: number;
}

export interface ResearchRelated {
  top: ResearchRelatedItem[];
  rising: ResearchRelatedItem[];
}

export interface ResearchReportData {
  keywords: string[];
  series: { date: string; values: Record<string, number> }[];
  summary: ResearchKeywordSummary[];
  regions: { region: string; values: Record<string, number> }[];
  // Only present when a single keyword was researched.
  related_queries: ResearchRelated | null;
  related_topics: ResearchRelated | null;
  check_url: string | null;
}

export interface ResearchReportSummary {
  id: string;
  keywords: string[];
  location: ResearchLocation;
  time_range: ResearchRange;
  created_at: string;
}

export interface ResearchReport extends ResearchReportSummary {
  report: ResearchReportData;
  cached: boolean;
}

export function createResearchReport(
  token: string,
  payload: { keywords: string[]; location: ResearchLocation; time_range: ResearchRange },
) {
  return request<ResearchReport>("/research/reports", { method: "POST", token, json: payload });
}

export function listResearchReports(token: string) {
  return request<ResearchReportSummary[]>("/research/reports", { token });
}

export function getResearchReport(token: string, reportId: string) {
  return request<ResearchReport>(`/research/reports/${reportId}`, { token });
}

// --- news (e-commerce headlines from publishers' RSS feeds; apps/api/app/routers/news.py) ---

export interface NewsArticle {
  id: string;
  source: string; // the publisher
  title: string;
  url: string;
  summary: string | null; // the feed's own short excerpt
  published_at: string;
  categories: string[]; // product categories the article is about (keys of CATEGORY_TAXONOMY); empty when none or not tagged yet
  mentions: string[]; // this client's product phrases found in the headline or excerpt
  matched_categories: string[]; // the article's categories that this client has products in
  for_you: boolean; // mentions or matched_categories
}

export function listNews(token: string) {
  return request<NewsArticle[]>("/news", { token });
}

// --- Ask (questions answered from the platform's own data; apps/api/app/routers/ask.py, docs/RAG_PLAN.md) ---

export type AskStatus = "answered" | "no_answer" | "not_enough_data" | "limit_reached" | "unavailable";

export interface AskSource {
  number: number; // what the answer's sentences cite
  id: string;
  source_type: "trend" | "news" | "bestseller" | "product";
  title: string;
  snippet: string;
  url: string | null; // an app path (/trends/..., /products/...) or a news article's own address; none for a best-seller list
  published_at: string | null;
  similarity: number;
}

export interface AskResponse {
  id: string;
  status: AskStatus;
  answer: { text: string; sources: number[] }[]; // empty unless answered
  sources: AskSource[];
  asks_left: number; // answers left for the organization today
}

export function askQuestion(token: string, question: string) {
  return request<AskResponse>("/ask", { token, json: { question } });
}

export function sendAskFeedback(token: string, askId: string, helpful: boolean) {
  return request<void>(`/ask/${askId}/feedback`, { token, json: { helpful } });
}

export interface AdminAskQuestion {
  created_at: string;
  organization_name: string;
  question: string;
  status: AskStatus;
  helpful: boolean | null; // the client's thumbs up/down; null when not rated
  latency_ms: number;
  answer: string | null; // the cited sentences joined
}

export interface AdminAskReport {
  window_days: number;
  questions: number;
  answered: number;
  not_enough_data: number;
  no_answer: number;
  limit_reached: number;
  unavailable: number;
  refusal_rate: number | null; // (not_enough_data + no_answer) / questions
  rated: number;
  thumbs_down: number;
  thumbs_down_rate: number | null;
  p95_latency_ms: number | null;
  recent: AdminAskQuestion[]; // newest first, at most 50
}

/** Platform admins: Ask questions, refusals and ratings across this market's clients (apps/api/app/routers/admin_ask.py). */
export function getAdminAsk(token: string, days: number) {
  return request<AdminAskReport>(`/admin/ask${query({ days })}`, { token });
}

// --- discovery (searches rising next to the client's phrases; apps/api/app/routers/discovery.py) ---

export interface RisingSearch {
  query: string;
  growth_pct: number; // Google's own measure on the newest day it was seen; 5000 means "5,000% or more"
  days_seen: number;
  new_words: string[]; // what the search adds to the phrase
  in_catalogue: boolean; // the added words all appear in the names or descriptions of this client's products under the phrase
  shares_words: boolean; // false: no word in common with the phrase, which is almost always a brand, store or model
}

export interface FastSeller {
  image_url?: string | null; // the product's image on the seller's own server; ProductImage falls back to a placeholder
  asin: string;
  title: string;
  price: number | null;
  reviews: number;
  bought_past_month: number; // Amazon's own figure, rounded
  bought_before: number | null; // the same listing's figure at least 5 days earlier, when we have it
  url: string; // the listing on Amazon US
}

export interface MarketplaceProduct {
  image_url?: string | null; // the product's image on the seller's own server; ProductImage falls back to a placeholder
  asin: string;
  title: string;
  rank: number | null;
  price: number | null;
  reviews: number | null;
  bought_past_month: number | null;
  best_seller: boolean;
  amazon_choice: boolean;
  fast_seller: boolean;
  url: string;
}

export interface Buyers {
  reading: string; // Mostly positive | Mixed | Mostly negative | Not enough reviews yet
  reviews_read: number; // reviews about the product that were counted
  positive_pct: number | null; // null under 30 reviews
  negative_pct: number | null;
  recent_stars: number | null; // average stars of those recent reviews: often far from the listing's overall rating
  praise: string[];
  complaints: string[];
  measured_on: string;
  url: string; // the Amazon listing whose reviews were read
}

export interface DiscoveryPhrase {
  phrase: string;
  kind: "product" | "idea"; // idea: a market idea for the client's industries, not in their catalogue
  products: string[];
  searches: RisingSearch[]; // may be empty when the phrase is listed for its fast sellers
  marketplace_products: MarketplaceProduct[]; // latest Amazon US results for this catalog-linked search
  fast_sellers: FastSeller[]; // Amazon listings selling at least as much as the typical one for this search, fewest reviews for it first
  amazon_checked: string | null; // date of the Amazon snapshot the fast sellers come from
  amazon_rating: number | null; // review-weighted stars of the listings in that snapshot: how buyers rate this kind of product
  buyers: Buyers | null; // what the reviews of the phrase's best seller say, once an admin has switched the Amazon reviews read on
}

export interface Discovery {
  tracked: number; // phrases looked at, including those with nothing rising yet
  phrases: DiscoveryPhrase[];
}

export function getDiscovery(token: string) {
  return request<Discovery>("/discovery", { token });
}

export interface CreatorPost {
  platform: "TikTok" | "YouTube";
  creator: string;
  creator_key: string;
  followed: boolean;
  handle: string | null;
  profile_url: string | null;
  post_url: string | null;
  post_text: string;
  niche: string | null;
  products: string[];
  followers: number | null;
  views: number | null;
  engagement: number | null;
  posts_seen: number;
  published_at: string | null;
  seen_at: string | null;
}

export interface CreatorDiscovery {
  tracked_phrases: number;
  creators: CreatorPost[];
  product_leads: CreatorProductLead[];
}

export interface CreatorProductEvidence {
  platform: "TikTok" | "YouTube";
  creator: string;
  search_query: string | null;
  post_url: string;
  post_text: string;
  views: number | null;
  engagement: number | null;
  followers: number | null;
  seen_at: string | null;
}

export interface CreatorProductLead {
  product_phrase: string;
  mentions: number;
  evidence: CreatorProductEvidence[];
}

export interface ViralProduct {
  phrase: string;
  kind: "product" | "idea";
  products: string[];
  views_per_day: number | null; // median views a day of the fastest recent videos
  videos: number;
  reach_rank: number | null; // where views a day ranks among every phrase with videos
  reach_of: number | null;
  vs_size: number | null; // views a day against what a topic of this many searches usually gets
  social_growth_pct: Record<string, number>; // weekly change in hashtag posts, per platform
  next_count_on: string | null; // one count so far: when growth can first be measured
  amazon: FastSeller | null; // the fast seller whose monthly sales grew most (only when they grew)
}

export function getViralProducts(token: string) {
  return request<{ tracked: number; products: ViralProduct[] }>("/discovery/viral", { token });
}

export function getCreatorDiscovery(token: string) {
  return request<CreatorDiscovery>("/discovery/creators", { token });
}

export function followCreator(token: string, creator: Pick<CreatorPost, "platform" | "creator_key" | "creator" | "profile_url">) {
  return request<{ platform: string; creator_key: string; creator_name: string; profile_url: string | null }>(
    "/discovery/creators/follow", { method: "PUT", token, json: {
      platform: creator.platform, creator_key: creator.creator_key,
      creator_name: creator.creator, profile_url: creator.profile_url,
    } },
  );
}

export function unfollowCreator(token: string, creator: Pick<CreatorPost, "platform" | "creator_key">) {
  const query = new URLSearchParams({ platform: creator.platform, creator_key: creator.creator_key });
  return request<void>(`/discovery/creators/follow?${query.toString()}`, { method: "DELETE", token });
}

// --- market trend (Google Trends reading per product; apps/api/app/market_trend.py) ---

export interface MarketTrend {
  keyword: string; // what was looked up on Google Trends
  status: "ok" | "broader" | "no_data" | "failed"; // broader: too little data for `keyword`, so this is the closest wider search (metrics.read_as)
  score: number | null; // 0-100, 50 = flat
  direction: "rising" | "steady" | "falling" | null;
  source: "dataforseo" | "pytrends" | null;
  metrics: { momentum_4w: number | null; momentum_12w: number | null; yoy: number | null; read_as?: string | null } | null;
  series: [string, number][] | null; // weekly [iso date, interest 0-100]
  fetched_at: string;
}

export function getProductMarketTrend(token: string, productId: string) {
  return request<MarketTrend | null>(`/products/${productId}/market-trend`, { token });
}

// --- live marketplace data (on-demand scrape of the product's phrase; apps/api/app/scrape_jobs.py) ---

export interface LiveListing {
  marketplace: string; // amazon, walmart, flipkart, ...
  rank: number;
  title: string;
  brand: string | null;
  price: number;
  mrp: number | null;
  currency: string;
  rating: number | null;
  rating_count: number | null;
  in_stock: boolean | null;
  url: string;
  image_url: string | null;
}

export interface LiveData {
  phrase: string | null;
  market: string;
  status: "collecting" | "ready" | "failed" | "none";
  captured_on: string | null;
  job_status: string | null;
  job_error: string | null;
  listings: LiveListing[]; // the latest day's search results, by marketplace then rank
}

export function getProductLiveData(token: string, productId: string) {
  return request<LiveData>(`/products/${productId}/live-data`, { token });
}

// --- marketplace momentum (the scraper's Amazon chart and search signals per product; apps/api/app/marketplace_momentum.py) ---

export interface MarketplaceMovement {
  metric: "rank_climb" | "new_on_chart" | "review_velocity";
  value: number; // places gained (negative = fell) | rank now | new reviews a day
  rank: number | null; // the listing's rank at the newest reading
  day: string; // ISO date of the newest reading
  source: "scrape_amazon_charts" | "scrape_search";
  listing: string; // the chart ("bestsellers/kitchen") or the search phrase
  url: string | null;
}

export interface MarketplaceMomentum {
  asin: string | null; // null: the product has no ASIN, so nothing can be matched
  window_days: number;
  movements: MarketplaceMovement[]; // newest per listing and metric, newest first
  factor: number; // -1..+1, used by opportunity scoring only under a rule version that sets its weight
}

export function getMarketplaceMomentum(token: string, productId: string) {
  return request<MarketplaceMomentum>(`/products/${productId}/marketplace-momentum`, { token });
}

// --- competitor pricing (similar offers on Google Shopping; apps/api/app/routers/pricing.py) ---

export interface PriceBand {
  currency: string;
  offers_total: number;
  offers_used: number; // after dropping outliers
  excluded_outliers: number;
  sellers: number;
  min: number;
  p25: number;
  median: number;
  p75: number;
  max: number;
  cheapest_seller: string | null;
  confidence: "high" | "medium" | "low";
}

export interface PriceOffer {
  title: string;
  price: number;
  currency: string | null;
  seller: string | null;
  url: string | null;
  match?: number; // closest matches only: share of the product's words found in the title, 0-1
}

export interface PricePosition {
  state: "unavailable" | "not_tracked" | "waiting" | "failed" | "insufficient" | "ready";
  country: string;
  currency: string;
  keyword: string | null;
  message: string | null;
  tracked: boolean;
  tracked_count: number;
  tracked_limit: number;
  checked_at: string | null;
  market: PriceBand | null;
  own: {
    price: number;
    index: number; // price / market median
    cheaper_than_pct: number;
    position: "low" | "typical" | "high"; // against the 25th-75th percentile band
    gap_to_cheapest: number;
  } | null;
  own_note: "no_price" | "currency_mismatch" | null;
  closest_matches: PriceOffer[];
  cheapest_offers: PriceOffer[];
  history: { at: string; median: number; offers_used: number }[];
  change_30d: { pct: number; since: string } | null;
  change_90d: { pct: number; since: string } | null;
}

export function getPricePosition(token: string, productId: string) {
  return request<PricePosition>(`/products/${productId}/price-position`, { token });
}

export function startPriceTracking(token: string, productId: string) {
  return request<PricePosition>(`/products/${productId}/price-tracking`, { method: "POST", token });
}

export function stopPriceTracking(token: string, productId: string) {
  return request<void>(`/products/${productId}/price-tracking`, { method: "DELETE", token });
}

// --- the client's own products with their Google Trends reading (apps/api/app/routers/trends.py) ---



// --- demand forecast, accuracy and the buy list (apps/api/app/routers/forecasting.py) ---

export interface ForecastPoint {
  week_start: string;
  units: number;
  low: number;
  high: number;
}

export interface ForecastAccuracy {
  wmape: number | null; // the typical miss as a share of sales, 0.12 = 12%
  mape: number | null;
  bias_pct: number | null; // + means it forecast too high, - too low
  naive_wmape: number | null; // the same for a plain average of the last 4 weeks
  improvement_pct: number; // how much better than the plain average
  test_weeks: number;
  forecasts_checked: number;
}

export interface ProductForecast {
  product_id: string;
  state: "ready" | "insufficient" | "stale";
  weeks_of_history: number;
  min_weeks: number;
  weeks_needed: number | null;
  age_days: number | null;
  data_through: string | null;
  method: string | null;
  baseline_weekly: number | null;
  forecast: ForecastPoint[];
  history: { week_start: string; units: number; clean: number }[];
  accuracy: ForecastAccuracy | null;
  quality: { stockout_weeks_adjusted: number; promo_weeks_adjusted: number; promo_uplift_pct: number | null; returned_units: number } | null;
  trend_adjustment: { multiplier: number; trend_name: string | null; trend_driven: boolean } | null;
  restock: { rate_source: "typed" | "sales"; weekly_rate: number | null; recommended_qty: number; risk_level: string } | null;
  typed_weekly_rate: number | null;
  stockouts: { id: string; start_date: string; end_date: string | null; note: string | null }[];
  early: EarlyRead | null; // 3-11 weeks of sales: a rough look ahead from the product's own recent weeks
  lookalikes: Lookalike[]; // the client's similar products, shown beside an early read
  stockout_suggestions: StockoutSuggestion[]; // stretches with no sales that look like out-of-stock periods
  launch?: LaunchForecast | null; // a launch date and too few weeks of its own: forecast from similar products' launches
}

export interface LaunchForecast {
  method: string;
  basis: "launch";
  launch_date: string;
  forecast: (ForecastPoint & { week_of_launch: number })[];
  total: { units: number; low: number; high: number; weeks: number };
  analogs: { product_id: string; name: string; similarity: number; launch_date: string; launch_source: "given" | "first_sale" }[];
}

export interface EarlyRead {
  method: string;
  basis: string;
  baseline_weekly: number;
  weeks_used: number;
  forecast: ForecastPoint[];
  history: { week_start: string; units: number; clean: number }[];
}

export interface Lookalike {
  product_id: string;
  name: string;
  similarity: number;
  weekly: number;
  weeks_of_history: number;
}

export interface StockoutSuggestion {
  start_date: string;
  end_date: string;
  days: number;
  normal_per_week: number;
  reason: string;
}

export function dismissStockoutSuggestion(token: string, productId: string, body: { start_date: string; end_date: string }) {
  return request<{ dismissed: boolean }>(`/products/${productId}/stockout-suggestions/dismiss`, { method: "POST", token, json: body });
}

export function getProductForecast(token: string, productId: string) {
  return request<ProductForecast>(`/products/${productId}/forecast`, { token });
}

export function addStockout(token: string, productId: string, body: { start_date: string; end_date?: string | null; note?: string | null }) {
  return request<{ id: string; start_date: string; end_date: string | null; note: string | null }>(`/products/${productId}/stockouts`, { method: "POST", token, json: body });
}

export function deleteStockout(token: string, productId: string, stockoutId: string) {
  return request<void>(`/products/${productId}/stockouts/${stockoutId}`, { method: "DELETE", token });
}

export interface AccuracyProduct {
  product_id: string;
  product_name: string;
  sku: string | null;
  state: "ready" | "insufficient" | "stale";
  weeks_of_history: number;
  method?: string;
  wmape?: number | null;
  mape?: number | null;
  bias_pct?: number | null;
  naive_wmape?: number | null;
  improvement_pct?: number;
  baseline_weekly?: number;
  weeks_needed?: number;
  data_through?: string;
}

export interface ForecastAccuracyReport {
  portfolio: { products_with_sales: number; ready: number; insufficient: number; stale: number; wmape: number | null; naive_wmape: number | null; bias_pct: number | null; improvement_pct: number };
  products: AccuracyProduct[];
  reconciliation: { weeks: { week_start: string; forecast: number; actual: number; products: number }[]; wmape: number | null; note: string | null; products: number };
}

export function getForecastAccuracy(token: string) {
  return request<ForecastAccuracyReport>("/forecast/accuracy", { token });
}

export type Urgency = "now" | "this_week" | "this_month" | "later" | "none";

export interface BuyListItem {
  product_id: string;
  product_name: string;
  sku: string | null;
  on_hand: number | null;
  /** When the stock count was taken, where it came from (null = before counts were dated), and whether it is over a week old. */
  stock_as_of: string | null;
  stock_source: "csv" | "manual" | "shopify" | null;
  stock_age_days: number | null;
  stock_stale: boolean;
  /** Units already ordered and on the way that the quantity was worked out with (the order is not asked for again). */
  on_order: number;
  /** At the client's unit cost (null when the cost is not known): a unit, this order, the stock on hand, what is on order. */
  unit_cost: number | null;
  order_value: number | null;
  stock_value: number | null;
  on_order_value: number | null;
  weekly_rate: number;
  rate_source: "typed" | "sales";
  trend_multiplier: number;
  adjusted_weekly: number;
  weeks_of_cover: number | null;
  risk_level: "CRITICAL" | "WARNING" | "OK";
  lead_time_days: number | null;
  supplier: string | null;
  /** The supplier's minimum order quantity: the quantity comes in multiples of it. */
  moq: number;
  recommended_qty: number;
  order_qty: number;
  order_by: string | null;
  days_until_order: number | null;
  urgency: Urgency;
  why: string;
  trend_name: string | null;
  trend_driven: boolean;
  override: { qty: number; was: number; reason: string; at: string | null } | null;
}

export interface BuyList {
  generated_on: string;
  items: BuyListItem[];
  counts: { now: number; this_week: number; this_month: number; later: number; total: number };
  /** The organization's currency: every value is in it. */
  currency: string;
  /** The orders listed, and all stock (not only listed products), at cost; the "without cost" counts are not valued. */
  values: {
    orders: number; order_value: number; orders_without_cost: number;
    stock_value: number; on_order_value: number; stock_without_cost: number;
  };
}

export function getBuyList(token: string, includeAll = false) {
  return request<BuyList>(`/buy-list${query({ include_all: includeAll || undefined })}`, { token });
}

/** The Buy List cut down to a budget (apps/api/app/budget_plan.py): most urgent first, a line that does not fit whole is cut
 *  to a multiple of its MOQ, and lines with no unit cost are listed apart (never counted as free). */
export interface BudgetPlan {
  generated_on: string;
  currency: string;
  bought: (BuyListItem & { budget_qty: number; budget_value: number; cut: boolean })[];
  deferred: BuyListItem[];
  unpriced: BuyListItem[];
  totals: { budget: number; spent: number; left: number; deferred_value: number };
}

export function getBudgetPlan(token: string, amount: number) {
  return request<BudgetPlan>(`/buy-list/budget${query({ amount })}`, { token });
}

export function setOverride(token: string, productId: string, body: { qty: number; reason: string }) {
  return request<{ id: string }>(`/buy-list/${productId}/override`, { method: "POST", token, json: body });
}

/** An order the client marked placed on the Buy List. `state` (open orders only): not due yet, late with no newer stock
 *  count (still counted), or due and a stock count since should include it (no longer counted). */
export interface PurchaseOrder {
  id: string;
  product_id: string;
  product_name: string;
  sku: string | null;
  qty: number;
  supplier: string | null;
  placed_on: string;
  expected_on: string;
  status: "open" | "received" | "cancelled";
  received_on: string | null;
  recommended_qty: number | null;
  state: "on_the_way" | "late" | "in_stock_count" | null;
  counted: boolean;
}

export function getPurchaseOrders(token: string, includeClosed = false) {
  return request<PurchaseOrder[]>(`/purchase-orders${query({ include_closed: includeClosed || undefined })}`, { token });
}

export function createPurchaseOrder(token: string, body: { product_id: string; qty: number; expected_on?: string; supplier?: string | null }) {
  return request<PurchaseOrder>("/purchase-orders", { method: "POST", token, json: body });
}

export function receivePurchaseOrder(token: string, id: string) {
  return request<PurchaseOrder>(`/purchase-orders/${id}/receive`, { method: "POST", token, json: {} });
}

export function cancelPurchaseOrder(token: string, id: string) {
  return request<PurchaseOrder>(`/purchase-orders/${id}/cancel`, { method: "POST", token });
}

/** The open orders to send suppliers, as a spreadsheet or a PDF with one purchase order per supplier; `supplier` narrows it to
 *  one ("" = the orders with no supplier set). Fetched and saved from the page, since a plain link cannot send the token. */
export async function downloadPurchaseOrders(token: string, format: "csv" | "pdf", supplier?: string): Promise<void> {
  const res = await fetch(`${API_URL}/purchase-orders/export.${format}${supplier === undefined ? "" : `?${new URLSearchParams({ supplier })}`}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  saveBlob(await res.blob(), `purchase-orders-${fileNamePart(supplier)}${new Date().toISOString().slice(0, 10)}.${format}`);
}

export interface OverrideEntry {
  id: string;
  product_id: string;
  product_name: string;
  recommended_qty: number;
  override_qty: number;
  reason: string;
  decided_on: string;
  evaluated_on: string;
  status: "pending" | "evaluated";
  needed: number | null;
  winner: "override" | "recommendation" | "same" | null;
}

export function getOverrides(token: string) {
  return request<{ summary: { total: number; evaluated: number; override_closer: number; recommendation_closer: number; same: number; pending: number }; items: OverrideEntry[] }>("/buy-list/overrides", { token });
}

/** The buy list as a spreadsheet, or one supplier's orders ("" = the orders with no supplier set). A plain link cannot send the
 *  sign-in token, so the file is fetched and saved from the page. */
export async function downloadBuyListCsv(token: string, supplier?: string): Promise<void> {
  const res = await fetch(`${API_URL}/buy-list/export.csv${supplier === undefined ? "" : `?${new URLSearchParams({ supplier })}`}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  saveBlob(await res.blob(), `buy-list-${fileNamePart(supplier)}${new Date().toISOString().slice(0, 10)}.csv`);
}

/** The supplier in a download's file name, letters and digits only; "" for every supplier. */
function fileNamePart(supplier: string | undefined): string {
  return supplier === undefined ? "" : `${supplier.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "no-supplier"}-`;
}

function saveBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  a.click();
  URL.revokeObjectURL(url);
}

// --- the scorecard: what we actually said, scored (apps/api/app/outcomes.py) ---

export interface ScorecardGroup {
  scored: number;
  wmape: number | null;
  naive_wmape: number | null;
  range_coverage: number | null;
  weeks_ahead?: number;
  method?: string;
  month?: string;
}

export interface ForecastScorecard {
  scored_weeks: number;
  products: number;
  wmape: number | null;
  naive_wmape: number | null;
  improvement_pct: number;
  bias_pct: number | null;
  range_coverage: number | null;
  range_target: number;
  by_weeks_ahead: ScorecardGroup[];
  by_method: ScorecardGroup[];
  over_time: ScorecardGroup[];
}

export interface RecommendationScorecard {
  scored: number;
  right_sized: number;
  too_little: number;
  too_much: number;
  unclear: number;
  pct_right: number | null;
  units_over: number;
  units_short: number;
  by_rate_source: { rate_source: string; scored: number; right_sized: number; pct_right: number | null }[];
  by_trend_driven: { trend_driven: boolean; scored: number; right_sized: number; pct_right: number | null }[];
  /** Did the uplift come true: the lift we predicted against the lift sales showed over the rate, trend-driven vs routine orders. */
  uplift_check?: { trend_driven: boolean; orders: number; predicted_lift_pct: number | null; actual_lift_pct: number | null }[];
}

export interface Scorecard {
  forecasts: ForecastScorecard;
  recommendations: RecommendationScorecard;
  waiting: {
    forecast_weeks: number;
    first_forecast_week_to_score: string | null;
    recommendations: number;
    next_recommendation_verdict_on: string | null;
  };
  /** Per warning kind: raised in the last 26 weeks, how many can be judged yet, and how many came true. */
  warnings: { kind: DemandEventKind; raised: number; judged: number; came_true: number; pct_true: number | null }[];
}

export function getScorecard(token: string) {
  return request<Scorecard>("/outcomes/scorecard", { token });
}

// --- the client's results, month by month (apps/api/app/results.py) ---

/** One month the warnings were raised in. A warning counts only once its verdict is known (`*_judged`). */
export interface MonthlyResult {
  month: string; // YYYY-MM
  stockout_warnings: number;
  stockout_warnings_judged: number;
  /** Warned it would run out, an order was placed within the lead time, and it did not run out. */
  stockouts_avoided: number;
  ran_out: number;
  overstock_warnings: number;
  overstock_warnings_judged: number;
  /** Warned of too much stock, no new order in the weeks named, and at least half the extra sold. */
  dead_stock_reduced: number;
  /** At cost, in the response's currency; null while none of them had a unit cost. */
  dead_stock_value: number | null;
  dead_stock_unvalued: number;
}

export interface MonthlyResults {
  currency: string;
  months: MonthlyResult[];
}

export function getMonthlyResults(token: string) {
  return request<MonthlyResults>("/results/monthly", { token });
}

// --- demand-sensing events on the client's own products ---

export type DemandEventKind = "sales_surge" | "search_surge" | "trend_surge" | "stockout_risk" | "overstock_risk";

export interface DemandEvent {
  id: string;
  product_id: string;
  product_name: string;
  kind: DemandEventKind;
  headline: string;
  details: Record<string, unknown>;
  created_at: string;
  acknowledged: boolean;
}

export function getDemandEvents(token: string, productId?: string) {
  return request<DemandEvent[]>(`/demand-events${query({ product_id: productId })}`, { token });
}

export function acknowledgeDemandEvent(token: string, eventId: string) {
  return request<void>(`/demand-events/${eventId}/acknowledge`, { method: "POST", token });
}

// --- admin: how forecasts and recommendations have done across all clients ---

export interface AdminOutcomesOrg {
  organization_id: string;
  organization_name: string;
  forecast_weeks_scored: number;
  wmape: number | null;
  naive_wmape: number | null;
  improvement_pct: number;
  range_coverage: number | null;
  recommendations_scored: number;
  pct_right: number | null;
}

export interface AdminOutcomes {
  window_weeks: number;
  forecasts: ForecastScorecard;
  recommendations: RecommendationScorecard;
  by_engine_version: { engine_version: string; scored: number; wmape: number | null; naive_wmape: number | null; range_coverage: number | null }[];
  by_rules_version: { rules_version: string; scored: number; pct_right: number | null; units_over: number; units_short: number }[];
  organizations: AdminOutcomesOrg[];
}

export function getAdminOutcomes(token: string, weeks = 26) {
  return request<AdminOutcomes>(`/admin/outcomes?weeks=${weeks}`, { token });
}

// --- The analysis that runs after a catalog upload (apps/api app/pipeline.py, app/insights.py) ---

export interface PipelineStep {
  key: string;
  label: string;
  status: "pending" | "running" | "done" | "skipped" | "failed";
  detail: string;
  cost_usd: number;
}

export interface PipelineRun {
  id: string;
  trigger: "catalog_upload" | "manual";
  status: "running" | "completed" | "failed";
  steps: PipelineStep[];
  product_count: number;
  budget_usd: number;
  spent_usd: number;
  created_at: string;
  finished_at: string | null;
  error: string | null;
}

export interface ProductInsight {
  product_id: string;
  name: string;
  sku: string | null;
  category: string | null;
  keyword: string | null;
  image_url?: string | null;
  market: { score: number; direction: "rising" | "steady" | "falling" | null; momentum_4w: number | null; yoy: number | null; read_as: string | null; curve: number[]; fetched_at?: string } | null;
  volume: { monthly: number | null; growth_pct: number | null; read_as: string | null } | null; // read_as: the broader phrase the number is for
  // The seasonal pattern: how the next three months compared with the last three in each of the last two years. A pattern, not a forecast of sales.
  // both_years_pct is the smaller of the two changes for a ramp (it rose at least this much in each year) and the smaller fall for a dip.
  seasonal: {
    signal: "ramp" | "dip" | "none";
    as_of: string; // "2026-08": the newest month of searches the read is based on
    stretch: string; // "Sep–Nov": the three months it is about
    versus: string; // "Jun–Aug": the three months before, which they are measured against
    last_year_pct: number;
    two_years_ago_pct: number;
    both_years_pct: number | null;
    read_as: string | null;
  } | null;
  // Social attention: measured, no score and no label. Reach is views a day of the topic's newest videos and its rank among the products
  // we track; momentum is the weekly change in a hashtag's posts. Whether either predicts demand is still being measured.
  social: {
    reach: {
      views_per_day: number | null;
      videos: number;
      response_rate_pct: number | null;
      measured_on: string | null; // the day the videos were collected
      rank: number | null; // 1 = the most views a day of the products we track
      of: number; // how many products we track
      vs_size: { times: number; phrases: number } | null; // views a day against what a topic of its search size usually gets (1 = as expected); null until 10+ tracked phrases have both
      tiktok_views: number | null;
      tiktok_posts: number | null;
      instagram_posts: number | null;
    };
    momentum: {
      growth_pct: Record<string, number>; // per platform, weekly
      primary: string | null; // the platform with the biggest count
      next_count_on: string | null; // while there is one count: the day growth can first be measured
    };
  } | null;
  price: { state: string; median: number | null; currency: string; own_price: number | null; position: "low" | "typical" | "high" | null; checked_at?: string | null } | null;
  forecast: { state: string; basis: "own" | "early" | null; weekly: number | null; weeks_of_history: number };
  opportunity: { matched_trends: number; best_action: string | null; top_trend: string | null };
  restock: { recommended_qty: number; risk_level: string; trend_driven: boolean } | null;
  // Ad spend guidance from demand, stock and price (apps/api app/ad_guidance.py); no ad data, so no return on ad spend. null = nothing known.
  ads?: { action: "scale_up" | "hold" | "pull_back"; reasons: string[] } | null;
}

export function getLatestPipelineRun(token: string) {
  return request<PipelineRun | null>("/pipeline/latest", { token });
}

export function getPipelineState(token: string) {
  return request<{ paused: boolean }>("/pipeline/state", { token }); // paused: an admin (or the environment) has switched the analysis off
}

export function startPipelineRun(token: string) {
  return request<PipelineRun>("/pipeline/run", { method: "POST", token });
}

export function getPipelineInsights(token: string) {
  return request<{ generated_at: string; products: ProductInsight[] }>("/pipeline/insights", { token });
}

// --- competitor pricing across the catalogue (apps/api/app/routers/pricing_overview.py) ---

export type PricePositionName = "low" | "typical" | "high";

export interface PricingRow {
  product_id: string;
  name: string;
  sku: string | null;
  keyword: string;
  own_price: number | null;
  currency: string;
  state: "ready" | "waiting" | "failed" | "insufficient";
  message: string | null;
  checked_at: string | null;
  low: number | null;
  p25: number | null;
  median: number | null;
  p75: number | null;
  high: number | null;
  index: number | null; // your price / the typical price
  position: PricePositionName | null; // against the middle half of the offers
  cheaper_than_pct: number | null; // share of the offers that cost more than yours
  own_note: "no_price" | "currency_mismatch" | null;
  confidence: "high" | "medium" | "low" | null;
  offers_used: number | null;
  sellers: number | null;
  cheapest_seller: string | null;
  cheapest_price: number | null;
  change_30d_pct: number | null; // the typical price over the last 30 days
  new_events: number; // changes not yet acknowledged
}

export interface PricingOverview {
  available: boolean; // the client's market has price comparison switched on
  country: string;
  currency: string;
  message: string | null;
  tracked: number;
  tracked_limit: number;
  not_followed: number;
  not_followed_products?: { product_id: string; name: string }[];
  rows: PricingRow[];
}

export type PriceEventKind = "undercut" | "market_moved" | "cheapest_gone" | "market_lost" | "competitor_out_of_stock" | "competitor_discount"
  | "competitor_price_drop" | "competitor_back_in_stock" | "new_competitor_product";

export interface PriceEvent {
  id: string;
  product_id: string;
  product_name: string;
  kind: PriceEventKind;
  headline: string;
  details: Record<string, unknown>;
  created_at: string;
  acknowledged: boolean;
}

export function getPricingOverview(token: string, params: { position?: PricePositionName; sort?: "gap" | "name" | "change" } = {}) {
  return request<PricingOverview>(`/pricing/overview${query(params)}`, { token });
}

/** The same table as a spreadsheet. A plain link cannot send the sign-in token, so the file is fetched and saved from the page. */
export async function downloadPricingCsv(token: string): Promise<void> {
  const res = await fetch(`${API_URL}/pricing/overview.csv`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = `price-position-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

// --- Admin -> Market data: what the product scraper and our collectors stored (apps/api app/routers/admin_market_data.py) ---

export interface MarketCapture {
  marketplace: string;
  country: string;
  source: "scraper" | "collector" | "apify" | "upload"; // upload: the manual CSV of India v1, removed 2026-11-08
  captured_on: string;
  queries: number;
  rows: number;
}

export function listMarketCaptures(token: string) {
  return request<MarketCapture[]>("/admin/market-data", { token });
}

// --- Admin -> Creators: e-commerce creators tracked weekly (apps/api app/routers/admin_creators.py) ---

export type CreatorPlatform = "TikTok" | "Instagram" | "YouTube";
export type CreatorStatus = "pending" | "approved" | "rejected";

export interface TrackedCreator {
  id: string;
  platform: CreatorPlatform;
  handle: string;
  name: string;
  followers: number | null;
  profile_url: string;
  selling_signals: string[];
  status: CreatorStatus;
  source: "discovery" | "admin";
  added_at: string;
  last_tracked_on: string | null;
}

export function listTrackedCreators(token: string, filters: { status?: CreatorStatus; platform?: CreatorPlatform } = {}) {
  return request<{ counts: Record<CreatorStatus, number>; creators: TrackedCreator[] }>(`/admin/creators${query(filters)}`, { token });
}

export function addTrackedCreator(token: string, body: { platform: CreatorPlatform; profile: string; name?: string }) {
  return request<TrackedCreator>("/admin/creators", { method: "POST", token, json: body });
}

export function setTrackedCreatorStatus(token: string, id: string, status: CreatorStatus) {
  return request<TrackedCreator>(`/admin/creators/${id}`, { method: "PATCH", token, json: { status } });
}

// --- competitor stores read through Firecrawl, client side (apps/api app/competitor_stores.py) ---

export interface StoreMatch {
  domain: string;
  title: string | null;
  url: string | null;
  price: number | null;
  compare_at_price: number | null;
  currency: string | null; // null for a Shopify store: its product list carries no currency
  availability: string | null;
  image_url: string | null;
  captured_on: string;
  previous_price: number | null;
  previous_availability: string | null;
  previous_on: string | null;
  match: number;
}

export interface StoreWeekItem {
  domain: string;
  product_key: string;
  url: string | null;
  title: string | null;
  price: number | null;
  currency: string | null;
  availability: string | null;
  captured_on: string;
  previous_price: number | null;
  previous_on: string | null;
  change_pct?: number;
}

export interface StoreWeek {
  stores: string[];
  new_products: { domain: string; url: string | null; title: string; price: string | null; seen_on: string }[];
  price_moves: StoreWeekItem[];
  stockouts: StoreWeekItem[];
}

export function getStoreMatches(token: string, productId: string) {
  return request<StoreMatch[]>(`/products/${productId}/store-matches`, { token });
}

export function getCompetitorStoreWeek(token: string) {
  return request<StoreWeek>("/pricing/competitor-stores", { token });
}

// --- Admin -> Stores: competitor stores read through Firecrawl (apps/api app/routers/admin_stores.py) ---

export type StoreStatus = "pending" | "approved" | "rejected";

export interface CompetitorStore {
  id: string;
  domain: string;
  kind: "unknown" | "shopify" | "generic";
  status: StoreStatus;
  source: "client" | "admin" | "auto";
  allow_stealth: boolean;
  use_llm: boolean; // read its product pages by Firecrawl's AI extraction (5 credits a page)
  product_url_pattern: string | null;
  locale_path: string | null;
  suggested_name: string | null;
  notes: string | null;
  robots_allows: boolean | null;
  robots_checked_at: string | null;
  last_crawled_at: string | null;
  product_count: number | null;
  consecutive_failures: number;
  last_error: string | null;
  blocked_at: string | null;
  unfinished: boolean;
  credits_30d: number;
}

export interface CompetitorStores {
  counts: Record<StoreStatus | "blocked", number>;
  credits_30d: number;
  credits_this_month: number;
  budget_stops: { this_month: number; last_month: number }; // days the month credit budget stopped Firecrawl calls
  stores: CompetitorStore[];
  competitor_names: string[];
}

export type StoreUpdate = Partial<Pick<CompetitorStore, "status" | "allow_stealth" | "use_llm" | "product_url_pattern" | "locale_path" | "notes">> & { unblock?: boolean };

export function listCompetitorStores(token: string, filters: { status?: StoreStatus } = {}) {
  return request<CompetitorStores>(`/admin/stores${query(filters)}`, { token });
}

export function addCompetitorStore(token: string, body: { domain: string; notes?: string }) {
  return request<CompetitorStore>("/admin/stores", { method: "POST", token, json: body });
}

export function updateCompetitorStore(token: string, id: string, body: StoreUpdate) {
  return request<CompetitorStore>(`/admin/stores/${id}`, { method: "PATCH", token, json: body });
}

// --- products with upside in the client's industries (apps/api app/upside.py) ---

export interface UpsideItem {
  image_url?: string | null; // the product's image on the seller's own server; ProductImage falls back to a placeholder
  asin: string; // the listing's id: an ASIN on Amazon, "<marketplace>:<product id>" elsewhere
  marketplace?: string; // "amazon", "walmart", "flipkart", ... (apps/api/app/marketplace_candidates.py)
  title: string;
  url: string;
  price: number | null;
  chart: string | null; // the Best Sellers chart or marketplace list page it is on (its best place)
  chart_rank: number | null;
  chart_change: number | null; // places climbed since the chart's previous snapshot
  new_on_chart: boolean;
  phrase: string | null; // the market idea it was found under
  social_phrase: string | null; // the phrase its virality is read for (a chart product: the client's phrase its title contains)
  bought_past_month: number | null; // Amazon's rounded figure
  bought_before: number | null; // the same figure at least 5 days earlier
  reviews: number | null;
  reviews_per_day: number | null;
  social_growth_pct: Record<string, number>;
  views_per_day: number | null;
  creator_mentions: number | null; // tracked creators who posted about its phrase in the last 14 days; null = no phrase or no tracking yet
  mentioned_by: string[]; // their handles (up to 5)
  supplier_cost: number | null;
  referral_fee: number | null;
  fulfilment_fee: number | null;
  unit_margin: number | null;
  monthly_upside: number | null;
  sales_speed: number | null; // 0-100 percentile among this client's candidates; null = no data
  virality: number | null;
  returns: number | null;
  score: number;
  parts_used: number;
  breakdown: UpsideMeasurement[]; // every measurement behind the three parts
  stage: "New" | "Rising" | "Peaking" | "Steady" | "Fading" | "Not enough data";
  stage_reason: string;
  ad_pressure?: AdPressure | null; // sponsored share of its phrase's newest Amazon search: shown, not scored
  meta_ads?: MetaAds | null; // brands running Meta ads for its phrase now: shown, not scored
}

/** A brand running Meta ads for a phrase, linked to its ads in Meta's Ad Library (apps/api/app/meta_ads.py). */
export interface MetaBrand {
  name: string;
  ads: number;
  url: string | null;
}

/** The brands running Facebook and Instagram ads for a phrase in the market, from its newest Ad Library search (apps/api/app/meta_ads.py). */
export interface MetaAds {
  phrase: string;
  country: string;
  captured_on: string;
  ads: number; // active ads read: one page, ordered by reach
  reported_total: number | null;
  advertisers: number;
  new_advertisers: number; // brands whose first ad in the search started in the 7 days before it
  top: MetaBrand[];
  brands_searched?: boolean; // false: only our scraper's count is known, the brand search has not run for this phrase yet
  active_ads?: number | null; // our scraper's count of active ads in the market (free, daily for the top keywords)
  active_ads_on?: string | null;
}

/** How much of a search is bought with ads (apps/api/app/ad_pressure.py): sponsored listings over all listings on the newest search. */
export interface AdPressure {
  phrase: string; // the search phrase, or the list page's name
  marketplace?: string; // "amazon" when absent
  captured_on: string;
  sponsored: number;
  results: number; // sponsored + organic
  share: number; // 0-1
}

export interface UpsideChecks {
  checked: number; // picks compared with Amazon 28+ days later (no-data ones not counted)
  rose: number;
  held: number;
  fell: number;
  gone: number; // no longer on the chart
  top_rose_pct: number | null; // top third by score: share that rose
  bottom_rose_pct: number | null;
  enough: boolean; // 30+ checked: the score is no longer "not yet checked"
}

export interface UpsideMeasurement {
  part: "sales_speed" | "virality" | "returns";
  name: string;
  value: number | null; // null = no data
  percentile: number | null; // its rank among this client's products, 0-100 (sales speed, returns)
  weight?: number | null; // its weight in the virality formula (virality inputs, value 0-1)
  basis?: string | null; // what it was read from (velocity, volatility: a platform's own count)
}

export interface Upside {
  industries: string[];
  candidates: number;
  items: UpsideItem[];
  checks: UpsideChecks;
}

export function getUpside(token: string) {
  return request<Upside>("/upside", { token });
}

/** A product category the client chose to explore (apps/api/app/market_discovery.py). */
export interface DiscoveryCategory {
  id: string;
  phrase: string;
  first_searched_on: string | null; // null = waiting for the next collector run
  meta_ads?: MetaAds | null; // null = not searched in the Meta Ad Library yet
}

export interface DiscoveryCategories {
  categories: DiscoveryCategory[];
  limit: number;
}

export function getDiscoveryCategories(token: string) {
  return request<DiscoveryCategories>("/market-discovery/categories", { token });
}

export function addDiscoveryCategory(token: string, phrase: string) {
  return request<DiscoveryCategory>("/market-discovery/categories", { token, json: { phrase } });
}

export function removeDiscoveryCategory(token: string, id: string) {
  return request<void>(`/market-discovery/categories/${id}`, { token, method: "DELETE" });
}

/** An Amazon department with chart readings in this market (apps/api/app/category_charts.py). */
export interface ChartCategory {
  path: string; // the chart code without its list: "kitchen", "fashion/1040658"
  label: string;
  latest_on: string;
  readings: number; // Best Sellers readings so far; movement needs two a week apart
  has_best_sellers: boolean;
  has_new_releases: boolean;
  sites: string[]; // other marketplaces with a best-selling list of this department: "flipkart", "target", ...
}

/** One product on a department's chart, with its movement and velocity against the reading a week or more older. */
export interface TrendingItem {
  rank: number;
  asin: string;
  title: string;
  price: number | null;
  currency: string;
  rating: number | null;
  reviews: number | null;
  url: string;
  image_url: string | null;
  previous_rank: number | null;
  rank_change: number | null; // places climbed (negative = fell); null when not on the chart then
  places_per_week: number | null;
  reviews_per_day: number | null;
  new_on_chart: boolean;
  bought_past_month: number | null; // Amazon's rounded figure: the product page's (Best Sellers' top 10), else a search snapshot's
  // From the product page, Best Sellers only (the scraper reads the top 10 of each chart's page daily):
  bsr: number | null; // Best Sellers Rank in the main category
  bsr_category: string | null;
  bsr_change: number | null; // places gained in that rank against the page reading a week or more older; null until there is one
  mrp: number | null;
  seller: string | null;
}

export interface CategoryTrending {
  path: string;
  label: string;
  captured_on: string | null;
  previous_on: string | null; // null until a reading a week older exists
  best_sellers: TrendingItem[];
  new_releases: TrendingItem[];
  new_releases_on: string | null;
  new_releases_previous_on: string | null;
}

export function getChartCategories(token: string) {
  return request<ChartCategory[]>("/market-discovery/charts", { token });
}

export function getCategoryTrending(token: string, path: string) {
  return request<CategoryTrending>(`/market-discovery/charts/trending?category=${encodeURIComponent(path)}`, { token });
}

/** One marketplace's best-selling list of a department and what it says about the market (apps/api/app/category_market.py).
 * Amazon's is its Best Sellers chart; the other sites' is their own best-selling order, read weekly. `asin` on its items is the
 * product's id on that site. */
export interface SiteBestSellers {
  marketplace: string;
  name: string;
  captured_on: string;
  previous_on: string | null;
  products: number;
  currency: string;
  price_low: number | null; // 25th percentile: half the list sells between price_low and price_high
  price_median: number | null;
  price_high: number | null; // 75th percentile
  rating_median: number | null;
  ratings_median: number | null;
  discounted_share: number | null; // 0-1; null when the site shows no MRP
  discount_median_pct: number | null;
  new_entrants: number | null; // null until there is a reading a week older
  items: TrendingItem[];
}

export interface CategoryMarket {
  path: string;
  label: string;
  sites: SiteBestSellers[];
  findings: string[];
}

export function getCategoryMarket(token: string, path: string) {
  return request<CategoryMarket>(`/market-discovery/charts/market?category=${encodeURIComponent(path)}`, { token });
}

/** A secondary keyword around a client phrase (apps/api/app/routers/keywords.py), on Google or Amazon. */
export interface KeywordRow {
  keyword: string;
  marketplace: "google" | "amazon";
  search_volume: number | null; // monthly searches on that marketplace
  monthly: (number | null)[] | null; // Google's last 12 months, oldest first
  change_pct: number | null; // a percent value (22 = +22%)
  change_basis: string | null; // "3 months" (Google's own) or "since <date>" (Amazon, against the capture before)
  intent: string | null;
  difficulty: number | null; // 0-100
  cpc: number | null;
  clicks: number | null; // clicks on Bing search ads last month: the only per-keyword click count any source offers
  impressions: number | null;
  ctr_pct: number | null;
  surging: boolean;
}

export interface PhraseKeywords {
  phrase: string;
  kind: "product" | "idea";
  products: string[];
  product_ids: string[];
  captured_on: string | null;
  google: KeywordRow[];
  amazon: KeywordRow[];
  ranks: ListingRank[]; // where the client's own Amazon listings rank under this phrase
}

/** One of the client's listings (matched by ASIN) in the newest Amazon search results for a phrase. */
export interface ListingRank {
  product_id: string;
  product: string;
  asin: string;
  captured_on: string;
  rank: number | null; // null: not in that day's results
  depth: number; // how many results that day went down to
  before_on: string | null; // the capture about four weeks earlier
  rank_before: number | null;
  change: number | null; // places moved up (positive) or down (negative)
  organic?: boolean; // the place among organic results (sponsored slots not counted); false on captures from before 2026-11
}

export interface SurgingKeyword extends KeywordRow {
  phrase: string;
}

export interface Keywords {
  tracked: number;
  checked: number;
  surging: SurgingKeyword[];
  phrases: PhraseKeywords[];
}

export function getKeywords(token: string) {
  return request<Keywords>("/keywords", { token });
}

export interface ListingCopy {
  product: string;
  keywords: string[];
  title: string;
  bullets: string[];
  description: string;
  faqs: { question: string; answer: string }[];
}

/** Rank tracker (apps/api app/routers/rank_tracker.py): one phrase a product is tracked under. */
export interface TrackedRank {
  tracked_id: string | null; // null: the product's own phrase, always tracked
  phrase: string;
  tag: string | null;
  status: "ranked" | "not_found" | "not_read" | "no_asin";
  rank: number | null;
  depth: number | null;
  organic: boolean;
  captured_on: string | null;
  rank_before: number | null;
  before_on: string | null;
  change: number | null; // places moved up (positive) since about a week before
  monthly_searches: number | null;
  sponsored_rank?: number | null; // the client's own listing as an ad: its best place on the page
  competitors?: CompetitorRank[];
  above?: { asin: string; title: string | null; rank: number }[]; // listings ranking above the client's own, to pick competitors from
  flipkart?: FlipkartRank | null; // India: the client's Flipkart listing under the same phrase
  google?: GoogleRank | null; // the client's website in Google's results for the phrase, when it set its website
}

/** The client's website in Google's organic results (apps/api app/google_ranks.py): one location per market (the country), desktop. */
export interface GoogleRank {
  status: "ranked" | "not_found";
  captured_on: string;
  rank: number | null; // the place among organic results; null: not in the top `depth`
  position: number | null; // the place on the whole page (AI overviews, shopping blocks and the like counted)
  url: string | null;
  depth: number;
  before_on: string | null;
  rank_before: number | null;
  change: number | null;
  features: string[];
}

export interface GoogleResult {
  rank: number;
  position: number | null;
  domain: string;
  url: string | null;
  title: string | null;
  mine: boolean;
}

export interface GoogleTop {
  phrase: string;
  captured_on: string | null;
  depth: number | null;
  features: string[];
  results: GoogleResult[];
  mine: GoogleResult | null;
}

export function getGoogleTop(token: string, phrase: string) {
  return request<GoogleTop>(`/rank-tracker/google${query({ phrase })}`, { token });
}

/** The client's Flipkart listing on Flipkart's search page (apps/api app/flipkart.py): its page place, ads included. */
export interface FlipkartRank {
  captured_on: string;
  rank: number | null; // null: not in that day's results
  depth: number; // how far down that day's results were read
  held: boolean; // also in the reading before (Flipkart reshuffles page one daily)
  before_on: string | null;
  rank_before: number | null;
  change: number | null; // places moved up since about a week before; only for a held place
}

export interface CompetitorRank {
  asin: string;
  label: string | null;
  rank: number | null; // null: not in the organic results read
  change: number | null;
  sponsored_rank: number | null;
}

export interface RankEvent {
  id: string;
  product_id: string;
  phrase: string;
  kind: "moved_up" | "moved_down" | "entered_top10" | "entered_page1" | "left_top10" | "dropped_out" | "found";
  surface?: "amazon" | "google";
  captured_on: string;
  headline: string;
  notify_status: string | null;
}

export interface ProductRanks {
  product_id: string;
  product: string;
  asin: string | null;
  top10: number;
  top50: number;
  not_found: number;
  not_read: number;
  top10_before: number;
  phrases: TrackedRank[];
  competitors?: { id: string; asin: string; label: string | null }[];
  flipkart_fsn?: string | null;
  tips?: RankTip[]; // ranking suggestions, most useful first (apps/api app/seo_tips.py)
}

export interface RankTip {
  kind: string;
  surface: "amazon" | "google";
  phrase: string;
  priority: number;
  volume: number | null;
  text: string;
}

export interface SearchTerms {
  terms: string;
  words: string[];
  bytes: number;
  phrases: string[];
}

export function getSearchTerms(token: string, productId: string) {
  return request<SearchTerms>(`/rank-tracker/search-terms${query({ product_id: productId })}`, { token });
}

export interface RisingPhrase {
  phrase: string;
  source: "google" | "amazon"; // surging on Google (weekly keyword read) | Amazon's own related searches
  search_volume: number | null;
  change_pct: number | null;
}

export interface RankTracker {
  products: ProductRanks[];
  rising?: Record<string, RisingPhrase[]>; // product id -> rising phrases it does not track yet
  new_phrases_on?: boolean; // the paid read of phrases beyond the client's own products is switched on
  available_phrases: string[]; // the client's own phrases, read at no extra cost
  tracked: number;
  cap: number;
  refresh_days: number;
  as_of: string | null;
  website?: string | null; // the client's own site, for the Google column
  google_on?: boolean; // the paid Google read is switched on
}

export interface RankPoint {
  captured_on: string;
  rank: number | null; // null: not in the top `depth` that day
  depth: number;
  organic: boolean;
}

export function getRankTracker(token: string) {
  return request<RankTracker>("/rank-tracker", { token });
}

export function getRankHistory(token: string, productId: string, phrase: string) {
  return request<RankPoint[]>(`/rank-tracker/history${query({ product_id: productId, phrase })}`, { token });
}

/** Amazon page 1 (apps/api app/page1.py): the client's listing against the organic page-1 listings of the newest read of a phrase. */
export interface Page1Check {
  key: "title" | "price" | "rating" | "reviews";
  label: string;
  yours: number | null;
  page1: number | null; // the page-1 figure compared with: median price or rating, a quarter of the review counts, or missing title terms
  met: boolean;
  weight: number;
  action: string | null;
}

export interface Page1Report {
  phrase: string;
  captured_on: string | null; // null: the phrase has not been read yet
  rank: number | null;
  depth: number | null;
  on_page1: boolean;
  page1_listings: number;
  score: number | null; // 0-100; null with too few checks to say
  checks: Page1Check[];
  context: string[];
  note: string | null;
}

export type ListingChangeKind = "title" | "price" | "images" | "coupon" | "other";

export interface ListingChange {
  id: string;
  product_id: string;
  changed_on: string;
  what: ListingChangeKind;
  note: string | null;
}

export function getPage1(token: string, productId: string, phrase: string) {
  return request<Page1Report>(`/rank-tracker/page1${query({ product_id: productId, phrase })}`, { token });
}

export function getListingChanges(token: string, productId: string) {
  return request<ListingChange[]>(`/rank-tracker/changes${query({ product_id: productId })}`, { token });
}

export function addListingChange(token: string, productId: string, changedOn: string, what: ListingChangeKind, note?: string) {
  return request<ListingChange>("/rank-tracker/changes", { token, json: { product_id: productId, changed_on: changedOn, what, note: note || null } });
}

export function removeListingChange(token: string, changeId: string) {
  return request<void>(`/rank-tracker/changes/${changeId}`, { token, method: "DELETE" });
}

/** India: one listing on the newest Flipkart search of a phrase (apps/api app/flipkart.py). No unit sales: a pace, not a sales figure. */
export interface FlipkartVelocity {
  fsn: string | null;
  title: string;
  url: string;
  rank: number;
  rank_before: number | null;
  places_per_week: number | null;
  rating_count: number | null;
  ratings_per_day: number | null; // new ratings a day since the comparison read
  price: number;
  mrp: number | null;
  discount_pct: number | null;
  yours: boolean;
}

export interface PhraseVelocity {
  phrase: string;
  captured_on: string | null;
  compared_on: string | null; // the newest read at least 7 days older; null until there is one
  listings: FlipkartVelocity[];
}

export function getFlipkartVelocity(token: string, productId: string) {
  return request<PhraseVelocity[]>(`/rank-tracker/flipkart-velocity${query({ product_id: productId })}`, { token });
}

export function trackPhrase(token: string, productId: string, phrase: string, tag?: string) {
  return request<{ id: string }>("/rank-tracker/keywords", { token, json: { product_id: productId, phrase, tag: tag || null } });
}

export function untrackPhrase(token: string, trackedId: string) {
  return request<void>(`/rank-tracker/keywords/${trackedId}`, { token, method: "DELETE" });
}

export function addCompetitor(token: string, productId: string, asin: string, label?: string) {
  return request<{ id: string }>("/rank-tracker/competitors", { token, json: { product_id: productId, asin, label: label || null } });
}

export function removeCompetitor(token: string, competitorId: string) {
  return request<void>(`/rank-tracker/competitors/${competitorId}`, { token, method: "DELETE" });
}

export function getRankEvents(token: string) {
  return request<RankEvent[]>("/rank-tracker/events", { token });
}

export async function downloadRankCsv(token: string): Promise<void> {
  const res = await fetch(`${API_URL}/rank-tracker/export.csv`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = `rank-tracker-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

/** `keywords`: the client's picks (from the missing keywords), written in first; the rest are the most searched. */
export function writeListingCopy(token: string, productId: string, keywords: string[] = []) {
  return request<ListingCopy>("/keywords/listing-copy", { method: "POST", token, json: { product_id: productId, keywords } });
}

/** Missing keywords (apps/api app/listing_keywords.py): one term the listing title lacks, and the evidence for it. */
export interface KeywordGap {
  term: string;
  missing: string[]; // the words of the term the title does not have
  sources: ("top_listings" | "google" | "amazon" | "related")[];
  in_top_listings: number | null;
  search_volume: number | null;
  change_pct: number | null;
  in_description: boolean;
}

export interface PhraseGaps {
  phrase: string;
  tracked: boolean;
  captured_on: string | null;
  top_listings: number;
  covered: string[];
  gaps: KeywordGap[];
}

export interface ListingGaps {
  product: string;
  asin: string | null;
  title: string;
  title_source: "amazon" | "catalogue";
  phrases: PhraseGaps[];
  flipkart?: FlipkartGaps | null; // India: the same against the top Flipkart listings of each phrase
}

export interface FlipkartGaps {
  fsn: string | null;
  title: string;
  title_source: "flipkart" | "catalogue"; // flipkart: the listing as a Flipkart search last showed it
  phrases: PhraseGaps[];
}

export function getListingGaps(token: string, productId: string) {
  return request<ListingGaps>(`/keywords/gaps?product_id=${encodeURIComponent(productId)}`, { token });
}

/** A competitor offer on a deal (apps/api/app/deals.py): a Google Shopping markdown or cut, or an Amazon coupon, saving, Prime price or cut. */
export interface Deal {
  image_url?: string | null; // the product's image on the seller's own server; ProductImage falls back to a placeholder
  source: "google_shopping" | "amazon" | "best_sellers";
  kind: "marked_down" | "price_cut" | "coupon" | "save" | "prime" | "deal";
  seller: string | null;
  title: string | null;
  url: string | null;
  price: number;
  was_price: number | null;
  deal_price: number | null;
  pct: number | null;
  label: string | null;
  currency: string | null;
  lasting: boolean; // already discounted at the check before
  seen_on: string;
}

export interface ProductDeals {
  product_id: string;
  name: string;
  own_price: number | null;
  deals: Deal[];
  action: string;
}

/** A deal outside the catalogue with demand behind it: a market idea's Amazon result, or a product climbing a Best Sellers chart. */
export interface OutsideDeal extends Deal {
  asin: string;
  where: string;
  demand: string;
  rising: boolean;
  category: string | null; // the client's industry (the chart's, or the market idea's); null: an idea in none of them now
}

export interface Deals {
  currency: string | null;
  followed: number;
  amazon_checked: number;
  products: ProductDeals[];
  ideas_checked: number;
  charts_checked: number;
  outside: OutsideDeal[];
}

export function getDeals(token: string) {
  return request<Deals>("/deals", { token });
}

export async function downloadUpsideCsv(token: string): Promise<void> {
  const res = await fetch(`${API_URL}/upside.csv`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = `products-with-upside-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export function listPriceEvents(token: string) {
  return request<PriceEvent[]>("/pricing/events", { token });
}

export function acknowledgePriceEvent(token: string, eventId: string) {
  return request<void>(`/pricing/events/${eventId}/acknowledge`, { method: "POST", token });
}

// --- admin: what competitor price data cost (apps/api/app/routers/admin_monitoring.py) ---

export interface PriceDataSpend {
  enabled: boolean;
  searches_today: number;
  daily_cap: number;
  searches_7d: number;
  phrases_7d: number;
  failed_7d: number;
  cost_7d_usd: number;
}

export function getPriceDataSpend(token: string) {
  return request<PriceDataSpend>("/admin/jobs/price-data", { token });
}

// --- supplier offers and followed social accounts (apps/api/app/supplier_offers.py) ---

export interface SupplierOffer {
  site: string;
  title: string;
  url: string;
  image_url: string | null;
  supplier: string | null;
  price: number;
  price_max: number | null;
  currency: string;
  rating: number | null;
  min_order: number | null;
  order_unit: string | null;
  sold_count: number | null;
  supplier_years: number | null;
  supplier_country: string | null;
  reorder_rate_pct: number | null;
  verified_supplier: boolean | null;
  read_on: string;
}

export interface SupplierOffersOut {
  tracked: number;
  phrases: { phrase: string; offers: SupplierOffer[] }[];
}

export interface BrandAccount {
  account: string;
  platform: string;
  handle: string;
  title: string;
  url: string;
  image_url: string | null;
  verified: boolean | null;
  followers: number | null;
  followers_gained: number | null;
  gained_since: string | null;
  read_on: string;
  posts: { title: string; url: string; views: number | null; posted_on: string | null }[];
}

export function getSupplierOffers(token: string) {
  return request<SupplierOffersOut>("/supplier-offers", { token });
}

export function getBrandAccounts(token: string) {
  return request<BrandAccount[]>("/social-accounts", { token });
}
