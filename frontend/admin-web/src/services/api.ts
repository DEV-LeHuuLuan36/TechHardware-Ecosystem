import axios, { AxiosError } from 'axios';
import { ROLES, Role } from '../roles';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

export { ROLES };
export type { Role };

export const TOKEN_KEY = 'th_admin_token';
export const USER_KEY = 'th_admin_user';
export const REMEMBER_FLAG_KEY = 'th_admin_remember';
export const REMEMBER_USERNAME_KEY = 'th_admin_remember_username';

export interface AdminUser {
  id: string;
  username: string;
  email: string;
  full_name?: string;
  role: Role;
  is_active: boolean;
  created_at?: string;
}

export interface DocumentResponse {
  id: string;
  title: string;
  /** Optional human label — Cẩm nang / Chính sách / Khác. Backend
   *  populates this on the per-version record; older shapes (no `kind`)
   *  fall back to "Khác" on the FE. */
  kind?: string;
  scope?: string | null;
  docx_session_id?: string | null;
  docx_session_no?: number | null;
  file_type: string;
  group_id: string | null;
  created_at: string;
  latest_version_no: number;
  latest_status: string;
}

export interface DocumentVersionResponse {
  id: string;
  document_id: string;
  version_no: number;
  token_count: number;
  status: string;
  created_by: string;
  created_at: string;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejection_note: string | null;
}

export interface DocumentVersionWithContent extends DocumentVersionResponse {
  content_text: string;
  file_path: string | null;
  file_size: number;
}

export interface VersionDiffResponse {
  document_id: string;
  v1_no: number;
  v2_no: number;
  v1_status: string;
  v2_status: string;
  added_lines: number;
  removed_lines: number;
  diff: string;
}

export interface ApprovalRecordResponse {
  id: string;
  document_id: string;
  version_id: string;
  version_no: number;
  action: string;
  actor_username: string;
  actor_role: string;
  note: string | null;
  created_at: string;
}

export interface AuditLogResponse {
  id: string;
  actor_username: string;
  actor_role: string;
  action: string;
  target_type: string;
  target_id: string;
  details: Record<string, unknown>;
  created_at: string;
}

export const api = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  const token =
    localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

                                           
api.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
                                                                            
      window.dispatchEvent(new CustomEvent('th:auth:401'));
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(USER_KEY);
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(USER_KEY);
    }
    return Promise.reject(error);
  }
);

                                                         
export interface ApiErrorEnvelope {
  code: string;
  message: string;
  detail: unknown;
}

export function getErrorMessage(err: unknown, fallback = 'Đã xảy ra lỗi'): string {
  if (!err || typeof err !== 'object') return fallback;
  const ax = err as AxiosError<{ error?: ApiErrorEnvelope }>;
  const env = ax.response?.data?.error;
  if (env?.message) return env.message;
  if (typeof ax.message === 'string' && ax.message) return ax.message;
  return fallback;
}

export function getErrorCode(err: unknown): string | null {
  if (!err || typeof err !== 'object') return null;
  const ax = err as AxiosError<{ error?: ApiErrorEnvelope }>;
  return ax.response?.data?.error?.code ?? null;
}

export function getErrorDetail<T = unknown>(err: unknown): T | null {
  if (!err || typeof err !== 'object') return null;
  const ax = err as AxiosError<{ error?: ApiErrorEnvelope }>;
  const d = ax.response?.data?.error?.detail;
  return (d ?? null) as T | null;
}

/**
 * Categorize a thrown API error for UI rendering.
 * Returns one of:
 *   'auth'      — 401 (no/invalid session)
 *   'forbidden' — 403 (role / permission)
 *   'network'   — no response (server unreachable, CORS, offline)
 *   'server'    — 5xx (backend error)
 *   'client'    — 4xx other (validation, not found, conflict)
 *   'unknown'   — anything else
 */
export type ApiErrorCategory =
  | 'auth'
  | 'forbidden'
  | 'network'
  | 'server'
  | 'client'
  | 'unknown';

export function getErrorCategory(err: unknown): ApiErrorCategory {
  if (!err || typeof err !== 'object') return 'unknown';
  const ax = err as AxiosError<{ error?: ApiErrorEnvelope }>;
  if (!ax.response) {
    return 'network';
  }
  const status = ax.response.status;
  if (status === 401) return 'auth';
  if (status === 403) return 'forbidden';
  if (status >= 500 && status < 600) return 'server';
  if (status >= 400 && status < 500) return 'client';
  return 'unknown';
}

/**
 * Localized short label for an error category. Use this to render a
 * top-of-card banner title for error states (network, server, etc.).
 */
export function getErrorCategoryLabel(
  category: ApiErrorCategory,
  t: (key: string, fallback?: string) => string,
): string {
  switch (category) {
    case 'auth':
      return t('errors.forbiddenTitle', '403 - Không có quyền truy cập');
    case 'forbidden':
      return t('errors.forbiddenTitle', '403 - Không có quyền truy cập');
    case 'network':
      return t('errors.networkErrorTitle', 'Không kết nối được máy chủ');
    case 'server':
      return t('errors.serverErrorTitle', 'Máy chủ gặp lỗi');
    case 'client':
      return t('errors.serverErrorTitle', 'Máy chủ gặp lỗi');
    default:
      return t('errors.serverErrorTitle', 'Máy chủ gặp lỗi');
  }
}

const _USERNAME_TRIM_RE = /[\s\u00a0\u200b\u200c\u200d\u2060\ufeff]/g;

export function normalizeUsername(value: string | null | undefined): string {
  if (!value) return '';
  return String(value).replace(_USERNAME_TRIM_RE, '').toLowerCase();
}

export function normalizePassword(value: string | null | undefined): string {
  if (!value) return '';
  return String(value).replace(/^[\s\u00a0\u200b\u200c\u200d\u2060\ufeff]+|[\s\u00a0\u200b\u200c\u200d\u2060\ufeff]+$/g, '');
}

export const authAPI = {
  login: (data: { username: string; password: string; remember?: boolean }) =>
    api.post('/auth/login', {
      username: normalizeUsername(data.username),
      password: normalizePassword(data.password),
      remember: data.remember === true,
    }),
  getMe: () => api.get('/auth/me'),
  changePassword: (data: { current_password: string; new_password: string }) =>
    api.post('/auth/change-password', {
      current_password: normalizePassword(data.current_password),
      new_password: normalizePassword(data.new_password),
    }),
};

export const productsAPI = {
  list: (params?: any) => api.get('/products/', { params }),
  create: (data: any) => api.post('/products/', data),
  update: (id: string, data: any) => api.put(`/products/${id}`, data),
  delete: (id: string) => api.delete(`/products/${id}`),
};

export const categoriesAPI = {
  list: () => api.get('/categories/'),
  create: (data: any) => api.post('/categories/', data),
  update: (id: string, data: any) => api.put(`/categories/${id}`, data),
  delete: (id: string) => api.delete(`/categories/${id}`),
};

export const specificationsAPI = {
  getStandards: () => api.get('/specifications/'),
};

export const pricingAPI = {
  listPolicies: () => api.get('/policies/discount-policies'),
  createPolicy: (data: any) => api.post('/policies/discount-policies', data),
};

export interface DiscountTier {
  min_qty: number;
  max_qty: number | null;
  percent: number;
}

export interface PriceList {
  id: string;
  title: string;
  product_id: string;
  list_price: number;
  /** Null when the session's DOCX had no promo-date column. */
  effective_from: string | null;
  effective_to: string | null;
  notes: string | null;
  status: string;
  created_by: string;
  created_at: string;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejection_note: string | null;
}

export interface DiscountPolicy {
  id: string;
  title: string;
  product_ids: string[];
  category_ids: string[];
  tiers: DiscountTier[];
  /** Null when the session's DOCX had no promo-date column. */
  effective_from: string | null;
  effective_to: string | null;
  status: string;
  created_by: string;
  created_at: string;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejection_note: string | null;
  _type?: 'price_list' | 'discount_policy';
}

export interface ActivePolicyResponse {
  product_id: string;
  qty: number;
  as_of: string;
  price_list: PriceList | null;
  discount_policy_id: string | null;
  discount_policy_title: string | null;
  selected_tier: DiscountTier | null;
  unit_price_before_discount: number;
  discount_percent: number;
  unit_price_after_discount: number;
  total_price: number;
}

export const policiesAPI = {
  listPriceLists: () => api.get<PriceList[]>('/policies/price-lists'),
  getPriceList: (id: string) => api.get<PriceList>(`/policies/price-lists/${id}`),
  createPriceList: (payload: Omit<PriceList, 'id' | 'status' | 'created_by' | 'created_at' | 'submitted_at' | 'approved_by' | 'approved_at' | 'rejection_note'>) =>
    api.post<PriceList>('/policies/price-lists', payload),
  updatePriceList: (id: string, payload: Omit<PriceList, 'id' | 'status' | 'created_by' | 'created_at' | 'submitted_at' | 'approved_by' | 'approved_at' | 'rejection_note'>) =>
    api.put<PriceList>(`/policies/price-lists/${id}`, payload),
  deletePriceList: (id: string) => api.delete(`/policies/price-lists/${id}`),
  submitPriceList: (id: string) => api.post<PriceList>(`/policies/price-lists/${id}/submit`),
  decidePriceList: (id: string, payload: { decision: 'approve' | 'reject'; note?: string }) =>
    api.post<PriceList>(`/policies/price-lists/${id}/approve`, payload),
  expirePriceList: (id: string, payload: { note?: string }) =>
    api.post<PriceList>(`/policies/price-lists/${id}/expire`, payload),

  listDiscountPolicies: () => api.get<DiscountPolicy[]>('/policies/discount-policies'),
  getDiscountPolicy: (id: string) => api.get<DiscountPolicy>(`/policies/discount-policies/${id}`),
  createDiscountPolicy: (payload: Omit<DiscountPolicy, 'id' | 'status' | 'created_by' | 'created_at' | 'submitted_at' | 'approved_by' | 'approved_at' | 'rejection_note' | '_type'>) =>
    api.post<DiscountPolicy>('/policies/discount-policies', payload),
  updateDiscountPolicy: (id: string, payload: Omit<DiscountPolicy, 'id' | 'status' | 'created_by' | 'created_at' | 'submitted_at' | 'approved_by' | 'approved_at' | 'rejection_note' | '_type'>) =>
    api.put<DiscountPolicy>(`/policies/discount-policies/${id}`, payload),
  deleteDiscountPolicy: (id: string) => api.delete(`/policies/discount-policies/${id}`),
  submitDiscountPolicy: (id: string) =>
    api.post<DiscountPolicy>(`/policies/discount-policies/${id}/submit`),
  decideDiscountPolicy: (id: string, payload: { decision: 'approve' | 'reject'; note?: string }) =>
    api.post<DiscountPolicy>(`/policies/discount-policies/${id}/approve`, payload),
  expireDiscountPolicy: (id: string, payload: { note?: string }) =>
    api.post<DiscountPolicy>(`/policies/discount-policies/${id}/expire`, payload),

  getActivePolicy: (productId: string, qty: number, categoryId?: string) =>
    api.get<ActivePolicyResponse>('/policies/active', {
      params: { product_id: productId, qty, ...(categoryId ? { category_id: categoryId } : {}) },
    }),

  listPending: () => api.get<DiscountPolicy[]>('/policies/pending'),
};

export interface PolicyImportRow {
  title: string;
  product_id?: string | null;
  product_ids?: string[] | null;
  category_ids?: string[] | null;
  list_price?: number | null;
  effective_from: string;
  effective_to?: string | null;
  tiers?: Array<{ min_qty: number; max_qty?: number | null; percent: number }> | null;
  notes?: string | null;
}

export interface PolicyPreviewRow {
  title?: string;
  product_id?: string;
  category_id?: string;
  list_price?: number;
  effective_from?: string;
  effective_to?: string;
  tiers?: Array<{ min_qty: number; max_qty?: number | null; percent: number }>;
  notes?: string;
  product_ids?: string[];
  category_ids?: string[];
}

export interface PolicyPreviewResponse {
  kind: 'price_list' | 'discount_policy';
  filename: string;
  file_size_bytes: number;
  sha256: string;
  row_count: number;
  preview_rows: PolicyPreviewRow[];
  row_errors: Array<{ row: string; column: string; message: string }>;
  detected_columns: string[];
  file_path?: string | null;
}

export interface PolicyImportResponse {
  created: number;
  ids: string[];
  detail: Array<{ row_title?: string; ok: boolean; reason?: string; id?: string }>;
}

export const policyImportAPI = {
  preview: (kind: 'price_list' | 'discount_policy', file: File) => {
    const form = new FormData();
    form.append('kind', kind);
    form.append('file', file);
    return api.post<PolicyPreviewResponse>('/ingestion/policy/preview', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  commit: (kind: 'price_list' | 'discount_policy', rows: PolicyImportRow[]) =>
    api.post<PolicyImportResponse>('/ingestion/policy/commit', { kind, rows }),
  sampleExcel: (kind: 'price_list' | 'discount_policy') => {
    const headers = kind === 'price_list'
      ? ['title', 'product_id', 'list_price', 'effective_from', 'effective_to', 'notes']
      : ['title', 'product_id', 'category_id', 'tiers', 'effective_from', 'effective_to'];
    const lines: string[] = [headers.join(',')];
    if (kind === 'price_list') {
      lines.push('Demo Price List,APPLE-IP18P,30000000,2026-01-01,,Sample note');
    } else {
      lines.push('Demo Discount Policy,,,1-9:0;10-19:5;20-49:9;50-:13,2026-01-01,');
    }
    return new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  },
  templateUrl: (kind: 'price_list' | 'discount_policy', format: 'xlsx' | 'docx') =>
    `${API_BASE_URL}/api/v1/ingestion/policy/template?kind=${kind}&format=${format}`,
};

export const knowledgeAPI = {
  listGroups: () => api.get('/knowledge/groups'),
};

export const historyAPI = {
  list: (limit = 100) => api.get('/conversations', { params: { limit } }),
  detail: (messageId: string) => api.get(`/history/${messageId}`),
  getTrace: (messageId: string) => api.get(`/messages/${messageId}/trace`),
};

export const feedbackAPI = {
  submit: (messageId: string, payload: { rating: 'up' | 'down' | null; comment?: string | null; suggested_answer?: string | null; expected_version?: number | null }) =>
    api.post(`/assistant/messages/${messageId}/feedback`, payload),
  history: (messageId: string) => api.get(`/assistant/messages/${messageId}/feedback/history`),
};

export const contextAPI = {
  forMessage: (messageId: string) =>
    api.get(`/context/for-message/${messageId}`),
};

export const documentsAPI = {
  list: (params?: { group_id?: string; session_id?: string; session_filter?: string }) =>
    api.get('/documents/', { params: params || {} }),
  get: (id: string) => api.get(`/documents/${id}`),
  create: (formData: FormData) => api.post('/documents/', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  }),
  upload: (formData: FormData) => api.post('/documents/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  }),
  delete: (id: string) => api.delete(`/documents/${id}`),
};

export const documentVersionsAPI = {
  list: (docId: string) => api.get(`/documents/${docId}/versions`),
  get: (docId: string, versionId: string) =>
    api.get(`/documents/${docId}/versions/${versionId}`),
  diff: (docId: string, v1: number, v2: number) =>
    api.get(`/documents/${docId}/versions/${v1}/diff/${v2}`),
  submit: (docId: string, versionId: string) =>
    api.post(`/documents/${docId}/versions/${versionId}/submit`),
  decide: (
    docId: string,
    versionId: string,
    payload: { decision: 'approve' | 'reject'; note?: string }
  ) => api.post(`/documents/${docId}/versions/${versionId}/approve`, payload),
  expire: (docId: string, versionId: string, payload: { note?: string }) =>
    api.post(`/documents/${docId}/versions/${versionId}/expire`, payload),
  createNewVersion: (docId: string, formData: FormData) =>
    api.post(`/documents/${docId}/versions`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    }),
  approvalRecords: (docId: string) =>
    api.get(`/documents/${docId}/approval-records`),
};

export const auditLogsAPI = {
  list: (params?: { target_type?: string; target_id?: string; limit?: number }) =>
    api.get('/audit-logs/', { params }),
};

export const usersAPI = {
  list: () => api.get('/users/'),
            
  create: (data: {
    username: string;
    email: string;
    password: string;
    full_name?: string;
    role: Role;
    is_active?: boolean;
  }) => api.post('/users/', data),
            
  updateRole: (id: string, payload: { role: Role; is_active?: boolean }) =>
    api.put(`/users/${id}/role`, payload),
  delete: (id: string) => api.delete(`/users/${id}`),
};

export const aiAPI = {
  getConfig: () => api.get('/ai/config'),
  refreshContext: () => api.post('/ai/refresh-context'),
  chat: (data: {
    message?: string;
    messages?: Array<{ role: string; content: string }>;
    mode?: 'qa' | 'customer_reply' | 'sales_script' | 'marketing_content';
    context_type?: string;
    selected_product_ids?: string[];
  }, options?: { signal?: AbortSignal }) => api.post('/ai/chat', data, options),
  suggestions: (
    mode: string = 'qa',
    limit: number = 3,
    userId?: string,
  ) => {
    const params: Record<string, string | number> = { mode, limit };
    if (userId) params.user_id = userId;
    return api.get('/assistant/suggestions', { params });
  },
};

export const ingestionAPI = {
  preview: (formData: FormData) => api.post('/ingestion/preview', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  }),
  commit: (data: any) => api.post('/ingestion/commit', data),
  uploadDocuments: (formData: FormData) => api.post('/ingestion/upload-document', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  }),
  uploadImages: (formData: FormData) => api.post('/ingestion/upload-images', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  }),
};

                                           
export interface DashboardPeriod {
  from: string;
  to: string;
  include_test: boolean;
}

export interface UsageMetrics {
  total_queries: number;
  active_users: number;
  queries_per_day: Array<{ date: string; count: number }>;
}

export interface QualityMetrics {
  citation_rate: number | null;
  positive_feedback_rate: number | null;
  total_with_feedback: number;
  no_data_rate: number | null;
  corrected_rate: number | null;
  fallback_rate: number | null;
  needs_clarification_rate: number | null;
  fallback_count: number;
  needs_clarification_count: number;
  eligible_answers: number;
}

export interface PerformanceMetrics {
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  latency_available: boolean;
  latency_samples: number;
  ttft_available: boolean;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
  ttft_samples: number;
  ttft_definition: string;
  first_sse_excluded: boolean;
  context_utilisation: number | null;
  b_eff: number;
}

export interface DataQualityMetrics {
  pending_approval_docs: number;
  expired_superseded_docs: number;
  top_no_data_queries: Array<{ query: string; count: number }>;
}

export interface AIEditMetrics {
  total_contents: number;
  edited_count: number;
  edit_rate: number | null;
  by_content_type: Array<{
    content_type: string;
    total: number;
    edited_count: number;
    edit_rate: number | null;
  }>;
}

export interface SalesFeedbackMetrics {
  total_ratings: number;
  useful_count: number;
  not_useful_count: number;
  useful_rate: number | null;
}

export interface QualityDashboardData {
  period: DashboardPeriod;
  usage: UsageMetrics;
  quality: QualityMetrics;
  performance: PerformanceMetrics;
  data_quality: DataQualityMetrics;
  ai_edit: AIEditMetrics;
  sales_feedback: SalesFeedbackMetrics;
}

export const dashboardAPI = {
  getQuality: (params?: {
    from_date?: string;
    to_date?: string;
    include_test?: boolean;
  }) => api.get<QualityDashboardData>('/dashboard/quality', { params }),
  exportCsv: (params?: {
    from_date?: string;
    to_date?: string;
    include_test?: boolean;
  }) => {
    const qs = new URLSearchParams();
    if (params?.from_date) qs.set('from_date', params.from_date);
    if (params?.to_date) qs.set('to_date', params.to_date);
    if (params?.include_test) qs.set('include_test', 'true');
    return api.get(`/dashboard/quality/export.csv?${qs.toString()}`, {
      responseType: 'blob',
    });
  },
  exportExcel: (params?: {
    from_date?: string;
    to_date?: string;
    include_test?: boolean;
  }) => {
    const qs = new URLSearchParams();
    if (params?.from_date) qs.set('from_date', params.from_date);
    if (params?.to_date) qs.set('to_date', params.to_date);
    if (params?.include_test) qs.set('include_test', 'true');
    return api.get(`/dashboard/quality/export.xlsx?${qs.toString()}`, {
      responseType: 'blob',
    });
  },
};

export interface DocxSessionSummary {
  id: string;
  code?: string;
  session_no: number;
  session_name: string;
  status: string;
  uploaded_by: string;
  uploaded_by_role: string;
  uploaded_at: string | null;
  approved_by?: string | null;
  approved_at?: string | null;
  rejected_by?: string | null;
  rejection_reason?: string | null;
  snapshot_version: number;
  counts: Record<string, number>;
  filename: string;
  /** Parse errors recorded when the session was uploaded. */
  errors?: Array<{ row: string; column: string; message: string }>;
  /** Soft warnings recorded when the session was uploaded. */
  warnings?: string[];
}

/** Real added / removed numbers per section, as the diff engine sees them. */
export interface DocxDiffSummary {
  product_count_delta: number;
  products_added: number;
  products_removed: number;
  guides_count_delta: number;
  guides_added: number;
  guides_removed: number;
  policies_count_delta: number;
  policies_added: number;
  policies_removed: number;
  discount_tier_count_delta: number;
  discount_tiers_added_count: number;
  discount_tiers_removed_count: number;
  combos_count_delta: number;
  combos_added_count: number;
  combos_removed_count: number;
  products_changed: Array<{
    product_code: string;
    added_skus: string[];
    removed_skus: string[];
    changed: Array<{ sku: string; fields: string[] }>;
  }>;
  guides_added_titles: string[];
  guides_removed_titles: string[];
  policies_added_titles: string[];
  policies_removed_titles: string[];
}

export interface DocxSessionDiffResponse {
  session_id: string;
  counts: Record<string, number>;
  errors: Array<{ row: string; column: string; message: string }>;
  warnings: string[];
  diff_vs_current: DocxDiffSummary;
}

export interface DocxPreviewResponse {
  ok: boolean;
  filename: string;
  size_bytes: number;
  sha256: string;
  counts: {
    products: number;
    product_groups: number;
    guides: number;
    policies: number;
    discount_tiers: number;
    combos: number;
    others: number;
    images: number;
  };
  errors: Array<{ row: string; column: string; message: string }>;
  warnings: string[];
  diff_vs_current: {
    product_count_delta: number;
    guides_count_delta: number;
    policies_count_delta: number;
    discount_tier_count_delta: number;
    combos_count_delta: number;
  };
  /** Optional supporting files attached to the session (mục 1a). */
  attached_documents?: Array<{
    title: string;
    filename: string;
    size_bytes: number;
    content_text: string;
  }>;
}

export interface KBOverviewResponse {
  current_session: DocxSessionSummary | null;
  pending_session: DocxSessionSummary | null;
  snapshot_version: number;
  snapshot_built_at: string | null;
  total_tokens: number;
  included_documents: Array<{
    version_id: string;
    doc_id: string;
    version_no: number;
    title: string;
    token_count: number;
    kind?: string;
  }>;
  documents_by_kind: { guide?: number; policy?: number; other?: number; [k: string]: number | undefined };
  included_policy_count: number;
  products_by_category: Record<string, { name: string; count: number; in_session?: number; out_of_session?: number }>;
  products_total: number;
  variants_total: number;
  products_in_current_session: number;
  products_out_of_current_session: number;
  images_in_docx?: number;
  images_persisted?: number;
  excluded_documents: Array<{
    version_id: string;
    title: string;
    status: string;
    session_id: string;
    kind: string;
    scope: string;
    version_no: number;
    reason: string;
  }>;
  counts: Record<string, number>;
}

export interface KBCapacityResponse {
  total_tokens: number;
  configured_context_limit: number;
  model_max_tokens: number;
  b_eff: number;
  r_reserve: number;
  ollama_model: string;
  usage_percent: number;
  warning: boolean;
  predicted_mode: string;
}

export interface KBPreviewSegment {
  source_type: string;
  source_id: string;
  version_no: number;
  original_order_index: number;
  token_count: number;
  title: string;
}

export interface KBPreviewContextResponse {
  snapshot_version: number;
  mode: string;
  token_budget: number;
  tokens_used: number;
  segments: KBPreviewSegment[];
}

export interface DocxClassifyFile {
  filename: string;
  size_bytes: number;
  role: 'session' | 'attachment';
  error?: string;
}

export const docxSessionsAPI = {
  classifyFiles: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f));
    return api.post<{ files: DocxClassifyFile[] }>(
      '/docx-sessions/classify-files',
      fd,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
  },
  preview: (file: File, sessionName?: string, attached?: File[]) => {
    const fd = new FormData();
    fd.append('file', file);
    if (sessionName) fd.append('session_name', sessionName);
    (attached || []).forEach((f) => fd.append('attached_documents', f));
    return api.post<DocxPreviewResponse>('/docx-sessions/preview', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  submit: (file: File, sessionName?: string, attached?: File[]) => {
    const fd = new FormData();
    fd.append('file', file);
    if (sessionName) fd.append('session_name', sessionName);
    (attached || []).forEach((f) => fd.append('attached_documents', f));
    return api.post<{ ok: boolean; session: DocxSessionSummary }>(
      '/docx-sessions',
      fd,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
  },
  list: () => api.get<DocxSessionSummary[]>('/docx-sessions'),
  current: () => api.get<DocxSessionSummary>('/docx-sessions/current'),
  pending: () => api.get<DocxSessionSummary>('/docx-sessions/pending'),
  diff: (id: string) => api.get<DocxSessionDiffResponse>(`/docx-sessions/${id}/diff`),
  approve: (id: string) => api.post<DocxSessionSummary>(`/docx-sessions/${id}/approve`),
  reject: (id: string, reason: string) =>
    api.post<DocxSessionSummary>(`/docx-sessions/${id}/reject`, { reason }),
  resubmit: (id: string) => api.post<DocxSessionSummary>(`/docx-sessions/${id}/resubmit`),
  downloadUrl: (id: string) =>
    `${API_BASE_URL}/api/v1/docx-sessions/${id}/download`,
  downloadCurrentUrl: () =>
    `${API_BASE_URL}/api/v1/docx-sessions/current/download`,
  templateUrl: () => `${API_BASE_URL}/api/v1/docx-sessions/template`,
};

export interface KBSessionListItem {
  id: string;
  session_no: number;
  session_name: string;
  filename: string;
  status: string;
  uploaded_by: string;
  uploaded_at: string | null;
  approved_at: string | null;
  products: number;
  product_groups: number;
  guides: number;
  policies: number;
  others: number;
  images: number;
  images_persisted: number;
}

export interface KBSessionStats {
  session: {
    id: string;
    session_no: number;
    session_name: string;
    status: string;
    filename: string;
    uploaded_by: string;
    uploaded_at: string | null;
    approved_at: string | null;
    counts: Record<string, number>;
  } | null;
  products: number;
  variants: number;
  categories: number;
  documents: number;
  price_lists: number;
  images_in_docx: number;
  images_persisted: number;
}

export const knowledgeBaseAPI = {
  overview: () => api.get<KBOverviewResponse>('/knowledge-base/overview'),
  capacity: () => api.get<KBCapacityResponse>('/knowledge-base/capacity'),
  sessions: () => api.get<KBSessionListItem[]>('/knowledge-base/sessions'),
  sessionStats: (sessionId?: string | null) =>
    api.get<KBSessionStats>('/knowledge-base/session-stats', {
      params: sessionId ? { session_id: sessionId } : {},
    }),
  rebuild: () => api.post<{ snapshot_version: number; total_tokens: number }>(
    '/knowledge-base/rebuild',
  ),
  previewContext: (query: string, qty = 1) =>
    api.post<KBPreviewContextResponse>('/knowledge-base/preview-context', {
      query,
      qty,
    }),
};

function extractFilename(disposition: string | undefined, fallback: string): string {
  if (!disposition) return fallback;
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (utf8 && utf8[1]) {
    try { return decodeURIComponent(utf8[1]); } catch {  }
  }
  const quoted = /filename="([^"]+)"/i.exec(disposition);
  if (quoted && quoted[1]) return quoted[1];
  const bare = /filename=([^;]+)/i.exec(disposition);
  if (bare && bare[1]) return bare[1].trim();
  return fallback;
}

function resolveUrl(url: string): string {
  if (/^https?:\/\//i.test(url)) return url;
  return `${API_BASE_URL}/api/v1${url.startsWith('/') ? url : '/' + url}`;
}

export interface DownloadOptions {
  /** Override the default fallback filename. */
  fallbackName?: string;
  /** Optional error message key passed to the error callback. */
  errorLabel?: string;
}

export async function downloadFile(
  url: string,
  options: DownloadOptions = {},
): Promise<{ ok: boolean; filename?: string; message?: string }> {
  const fullUrl = resolveUrl(url);
  const fallback = options.fallbackName ?? (fullUrl.split('/').pop() || 'download');
  try {
    const res = await api.get<Blob>(fullUrl, { responseType: 'blob' });
    const disposition =
      (res.headers as Record<string, string | undefined>)['content-disposition'] ??
      (res.headers as Record<string, string | undefined>)['Content-Disposition'];
    const filename = extractFilename(disposition, fallback);
    const blob = res.data instanceof Blob ? res.data : new Blob([res.data as ArrayBuffer]);
    const objectUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
    // give the browser a tick to start the download before revoking
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    return { ok: true, filename };
  } catch (e: unknown) {
    const message = getErrorMessage(e, options.errorLabel ?? 'Tải xuống thất bại');
    return { ok: false, message };
  }
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objectUrl;
  a.download = filename;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}
