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
