import axios, { AxiosError } from 'axios';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

// RBAC roles matching backend ``core/rbac.py::Role``.
export const ROLES = {
  SALES: 'SALES',
  PRODUCT_ADMIN: 'PRODUCT_ADMIN',
  SALES_MANAGER: 'SALES_MANAGER',
  SYSTEM_ADMIN: 'SYSTEM_ADMIN',
} as const;

export type Role = typeof ROLES[keyof typeof ROLES];

export const TOKEN_KEY = 'th_admin_token';
export const USER_KEY = 'th_admin_user';

export interface AdminUser {
  id: string;
  username: string;
  email: string;
  full_name?: string;
  role: Role;
  is_active: boolean;
  created_at?: string;
}

// T1.2 Document Lifecycle response types.
export interface DocumentResponse {
  id: string;
  title: string;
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
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// T1.1 checklist 5: JWT expired/invalid -> 401 -> clear session and bounce
// to /login. The actual redirect is handled by the React AuthContext so that
// tests can verify it without a real DOM.
api.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      // Notify subscribers (AuthProvider) before clearing state, so it can
      // redirect using react-router (which is not available here).
      window.dispatchEvent(new CustomEvent('th:auth:401'));
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(USER_KEY);
    }
    return Promise.reject(error);
  }
);

// T5.3: every backend error now follows the unified envelope
//   { error: { code: str, message: str, detail: any } }
// — see backend/app/main.py::exception handlers. Old code read
// `error.response.data.detail`; that key no longer exists at the top
// level. Use this helper everywhere instead of rolling the path
// by hand, so future shape changes only need one edit.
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

export const authAPI = {
  login: (data: { username: string; password: string }) => api.post('/auth/login', data),
  getMe: () => api.get('/auth/me'),
  changePassword: (data: { current_password: string; new_password: string }) =>
    api.post('/auth/change-password', data),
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
  // T1.3: now backed by /policies/discount-policies (deprecated /pricing/policies returns 410)
  listPolicies: () => api.get('/policies/discount-policies'),
  createPolicy: (data: any) => api.post('/policies/discount-policies', data),
};

// T1.3 — Pricing & Discount Policy types + full CRUD + Rule Engine API.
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
  effective_from: string;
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
  effective_from: string;
  effective_to: string | null;
  status: string;
  created_by: string;
  created_at: string;
  submitted_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejection_note: string | null;
  _type?: 'price_list' | 'discount_policy';  // set by /pending endpoint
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
  // PriceList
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

  // DiscountPolicy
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

  // Rule Engine
  getActivePolicy: (productId: string, qty: number, categoryId?: string) =>
    api.get<ActivePolicyResponse>('/policies/active', {
      params: { product_id: productId, qty, ...(categoryId ? { category_id: categoryId } : {}) },
    }),

  // Approval queue
  listPending: () => api.get<DiscountPolicy[]>('/policies/pending'),
};

export const ordersAPI = {
  list: () => api.get('/orders/'),
  updateStatus: (id: string, status: string) => api.put(`/orders/${id}/status?new_status=${status}`),
};

export const knowledgeAPI = {
  listGroups: () => api.get('/knowledge/groups'),
  createGroup: (data: any) => api.post('/knowledge/groups', data),
  listPrompts: () => api.get('/knowledge/prompts'),
  createPrompt: (data: any) => api.post('/knowledge/prompts', data),
  getMatrix: (groupId: string) => api.get(`/knowledge/matrix/${groupId}`),
  generateKnowledge: (groupId: string) => api.post(`/knowledge/generate/${groupId}`),
  getExcelExportUrl: (groupId: string) => `${API_BASE_URL}/api/v1/knowledge/matrix/${groupId}/export/excel`,
};

export const documentsAPI = {
  list: (groupId?: string) => api.get('/documents/', { params: groupId ? { group_id: groupId } : {} }),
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
  // T1.1 UC-A04
  create: (data: {
    username: string;
    email: string;
    password: string;
    full_name?: string;
    role: Role;
    is_active?: boolean;
  }) => api.post('/users/', data),
  // T1.1 UC-A05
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
  }) => api.post('/ai/chat', data),
};

// T1.2b — Multi-format ingestion. Mirrors backend/api/v1/ingestion.py.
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

// T5.2 — Quality Dashboard API (UC-L03, UC-L04).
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
  citation_rate: number;
  positive_feedback_rate: number;
  total_with_feedback: number;
  no_data_rate: number;
  corrected_rate: number;
}

export interface PerformanceMetrics {
  latency_p50_ms: number;
  latency_p95_ms: number;
  ttft_available: boolean;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
  context_utilisation: number;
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
  edit_rate: number;
  by_content_type: Array<{
    content_type: string;
    total: number;
    edited_count: number;
    edit_rate: number;
  }>;
}

export interface QualityDashboardData {
  period: DashboardPeriod;
  usage: UsageMetrics;
  quality: QualityMetrics;
  performance: PerformanceMetrics;
  data_quality: DataQualityMetrics;
  ai_edit: AIEditMetrics;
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
};
