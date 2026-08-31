/**
 * Thin fetch wrapper for the FastAPI backend (apps/api). Every call site
 * gets a consistent error shape (ApiError, with the FastAPI `detail`
 * string surfaced) instead of each page re-parsing failed responses.
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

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
    throw new ApiError(res.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// --- auth --------------------------------------------------------------

export function devLogin(email: string) {
  return request<{ identity_token: string }>("/auth/dev-login", { json: { email } });
}

export interface AuthSession {
  access_token: string;
  organization_id: string;
  role: string;
}

export function signup(identityToken: string, organizationName: string) {
  return request<AuthSession>("/auth/signup", {
    token: identityToken,
    json: { organization_name: organizationName },
  });
}

export function login(identityToken: string) {
  return request<AuthSession>("/auth/login", { method: "POST", token: identityToken });
}

// --- organizations -------------------------------------------------------

export interface Organization {
  id: string;
  name: string;
  industry: string | null;
  primary_market: string | null;
  price_position: string | null;
  status: string;
}

export function getMyOrganization(token: string) {
  return request<Organization>("/organizations/me", { token });
}

export function updateMyOrganization(
  token: string,
  payload: Partial<Pick<Organization, "name" | "industry" | "primary_market" | "price_position">>,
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
}

export function listProducts(token: string) {
  return request<Product[]>("/products", { token });
}

export function createProduct(token: string, payload: { name: string; description?: string }) {
  return request<Product>("/products", { method: "POST", token, json: payload });
}

export function updateProduct(token: string, productId: string, payload: Partial<Product>) {
  return request<Product>(`/products/${productId}`, { method: "PATCH", token, json: payload });
}

export function deleteProduct(token: string, productId: string) {
  return request<void>(`/products/${productId}`, { method: "DELETE", token });
}

export interface CatalogUpload {
  id: string;
  filename: string;
  status: "pending" | "processing" | "completed" | "failed";
  total_rows: number | null;
  success_count: number;
  error_count: number;
  errors: { row: number; severity: "error" | "warning"; message: string }[] | null;
}

export function uploadCatalog(token: string, file: File) {
  const formData = new FormData();
  formData.append("file", file);
  return request<CatalogUpload>("/products/catalog/upload", { method: "POST", token, formData });
}

export function getCatalogUpload(token: string, uploadId: string) {
  return request<CatalogUpload>(`/products/catalog/uploads/${uploadId}`, { token });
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
}

export interface TrendSignal {
  id: string;
  source: string;
  raw_text: string;
  language: string | null;
  engagement: number | null;
}

export interface MappedProduct {
  product_id: string;
  product_name: string;
  match_score: number;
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
