import axios, { AxiosError } from 'axios';

const API_BASE_URL = (import.meta as any).env?.VITE_API_URL || 'http://127.0.0.1:8000';

export const TOKEN_KEY = 'th_token';
export const USER_KEY = 'th_user';
export const REMEMBER_FLAG_KEY = 'th_remember';
export const REMEMBER_USERNAME_KEY = 'th_remember_username';

export const api = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  // Read from both stores: a "remembered" login lives in localStorage;
  // a tab-scoped one lives in sessionStorage. Either must satisfy an
  // authenticated request.
  const token =
    localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      // Wipe BOTH stores so a stale token from the other mode can
      // never self-restore on the next request.
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(USER_KEY);
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(USER_KEY);
      window.dispatchEvent(new Event('th:auth:401'));
    }
    return Promise.reject(error);
  }
);

// every backend error follows the unified envelope
                                                         
// — see backend/app/main.py::exception handlers. Old code read
// `error.response.data.detail`; that key no longer exists at the top
// level. Use these helpers everywhere instead of rolling the path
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

/**
 * Seconds the server asked us to wait before retrying.
 *
 * 429 responses carry the wait in the standard ``Retry-After`` header
 * and, for the assistant rate limit, in the error detail. Returns
 * null for any other status so callers can tell "throttled" apart
 * from "broken".
 */
export function getRetryAfterSeconds(err: unknown): number | null {
  if (!err || typeof err !== 'object') return null;
  const ax = err as AxiosError<{
    error?: ApiErrorEnvelope & { detail?: { retry_after_seconds?: number } };
  }>;
  if (ax.response?.status !== 429) return null;
  const header = ax.response.headers?.['retry-after'];
  const raw = Array.isArray(header) ? header[0] : header;
  const byHeader = Number.parseInt(String(raw ?? ''), 10);
  if (Number.isFinite(byHeader) && byHeader >= 0) return byHeader;
  const byBody = getErrorDetail<{ retry_after_seconds?: number }>(err);
  if (typeof byBody?.retry_after_seconds === 'number') {
    return byBody.retry_after_seconds;
  }
  return null;
}

// ---------------------------------------------------------------------------
// Input normalisation (T45 §3).
//
// Mirrors backend/core/security.py:normalize_username / normalize_password.
// The FE normalises BEFORE posting so the user gets immediate visual
// feedback (the auto-trimmed input) and the server only sees one form.
// ---------------------------------------------------------------------------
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
  register: (data: any) => api.post('/auth/register', {
    ...data,
    username: data?.username ? normalizeUsername(data.username) : data?.username,
    password: data?.password ? normalizePassword(data.password) : data?.password,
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
  getAll: (params?: any) => api.get('/products/', { params }),
  getFeatured: (limit: number = 8) => api.get('/products/featured', { params: { limit } }),
  getById: (id: string) => api.get(`/products/${id}`),
  getBySlug: (slug: string) => api.get(`/products/slug/${slug}`),
};

export const categoriesAPI = {
  list: () => api.get('/categories/'),
  getAll: () => api.get('/categories/'),
};

export const compatibilityAPI = {
    check: (items: Array<{ category: string; product_id: string }>) =>
    api.post('/compatibility/check', { items }),
  getCompatibleParts: (params: { target_category_id: string; model_family?: string }) =>
    api.get('/compatibility/compatible-parts', { params }),
};

export const aiAPI = {
  chat: (data: {
    message?: string;
    messages?: Array<{ role: string; content: string }>;
    mode?: 'qa' | 'customer_reply' | 'sales_script' | 'marketing_content';
    context_type?: string;
    selected_product_ids?: string[];
  }) => api.post('/ai/chat', data),
  generateCustomerReply: (data: { customer_query: string; tone?: string; selected_product_ids?: string[] }) =>
    api.post('/ai/generate-customer-reply', data),
  generateSalesScript: (data: { scenario: string; target_customer?: string; selected_product_ids?: string[] }) =>
    api.post('/ai/generate-sales-script', data),
  generateMarketingContent: (data: { product_or_topic: string; channel?: string; tone?: string; selected_product_ids?: string[] }) =>
    api.post('/ai/generate-marketing-content', data),
  getConfig: () => api.get('/ai/config'),
  refreshContext: () => api.post('/ai/refresh-context'),
};

// Sales Copilot backed by the Context Assembly + LLM Gateway.
// Mirrors ``POST /api/v1/assistant/ask`` and the two new companion
                                                        
export const assistantAPI = {
  ask: (data: {
    query: string;
    qty?: number;
    product_keywords?: string[];
    mode?: 'assistant' | 'qa';
    conversation_id?: string | null;
  }, options?: { signal?: AbortSignal }) => api.post('/assistant/ask', data, options),
  getCitations: (messageId: string) =>
    api.get(`/assistant/messages/${messageId}/citations`),
  sendFeedback: (
    messageId: string,
    data: { rating: 'up' | 'down' | null; comment?: string },
  ) => api.post(`/assistant/messages/${messageId}/feedback`, data),
  // In-context question prompts for the Assistant empty state. The
  // backend computes them from the current catalogue snapshot — the
  // LLM is NOT called on this path. The response shape is
  // { snapshot_version, mode, suggestions: [{id,text,weight,source}] }.
  // ``mode`` selects the template bank; ``user_id`` varies the set
  // between calls (the user id is auto-attached by the backend).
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

                                                      
// Trace is RBAC-gated: SALES_MANAGER and SYSTEM_ADMIN only. The
// caller of ``getTrace`` should check the user's role first.
export const historyAPI = {
  list: (limit = 50) =>
    api.get('/conversations', { params: { limit } }),
  detail: (messageId: string) =>
    api.get(`/history/${messageId}`),
  getTrace: (messageId: string) =>
    api.get(`/messages/${messageId}/trace`),
  // Reopen one chat: ordered turns plus the conversation pointers
  // (active product, confirmed storage/colour, pending clarification)
  // so a follow-up after a reload is still understood.
  restore: (conversationId: string) =>
    api.get(`/conversations/${conversationId}`),
};

                                                      
export const contextAPI = {
  forMessage: (messageId: string) =>
    api.get(`/context/for-message/${messageId}`),
};

                                                    
                                                                   
export const contentAPI = {
  consult: (data: {
    content_type:
      | 'customer_reply'
      | 'quote_email'
      | 'cskh_script'
      | 'marketing_post'
      | 'marketing_description';
    // new simplified marketing shape:
    product_id?: string;
    topic?: string;
    // Article from the previous turn so "rút gọn"/"đổi giọng" edits it
    // instead of writing a new draft from scratch.
    previous_content?: string;
    // legacy shape kept for backward compatibility:
    source_query?: string;
    tone?:
      | 'friendly'
      | 'formal'
      | 'concise'
      | 'persuasive'
      | 'informative'
      | 'playful';
    channel?: 'facebook' | 'website' | 'zalo';
    selected_product_ids?: string[];
    target_product_id?: string;
    context_build_id?: string;
    // "Trả lời khách hàng": let the server read the message and pick
    // customer_reply / quote_email / cskh_script. The response echoes
    // the concrete `content_type` it used.
    infer_content_type?: boolean;
    // T43-S0 §3 — Rule Engine figures for quote_email drafts.
    quote_unit_price_before_discount?: number;
    quote_discount_percent?: number;
    quote_unit_price_after_discount?: number;
    quote_total_price?: number;
    quote_qty?: number;
    quote_selected_tier?: { min_qty: number; max_qty?: number | null; percent: number } | null;
    quote_discount_policy_title?: string | null;
    quote_warranty_months?: number | null;
  }, options?: { signal?: AbortSignal }) => api.post('/content/consult', data, options),
  patch: (id: string, data: { content: string; title?: string }) =>
    api.patch(`/content/consult/${id}`, data),
  list: (limit = 20) => api.get('/content/consult', { params: { limit } }),
  // Feedback for a generated draft (content / marketing). Same
  // contract as assistantAPI.sendFeedback but targets the
  // /content/consult/{id}/feedback endpoint so the rating is
  // persisted on the ``generated_contents`` row.
  sendFeedback: (
    draftId: string,
    data: { rating: 'up' | 'down' | null; comment?: string },
  ) => api.post(`/content/consult/${draftId}/feedback`, data),
};

// Marketing-only target-product picker. Returns Active + in-stock
// products that have at least one Approved document version somewhere
// in the catalog, plus the per-reason exclusion counts.
export const marketingAPI = {
  listTargetProducts: () => api.get('/content/products'),
};

// Sales-portal quote. Used by Content Studio's quote_email flow to
// compute Rule Engine figures and draft the AI intro/outro that
// flanks the deterministic body.
export const quoteAPI = {
  compute: (data: { query: string; qty: number; variant_sku?: string | null }) =>
    api.post('/sales-tools/quote/compute', data),
  // Multi-line bulk quote. The Rule Engine runs once per line and
  // then the server evaluates active combo rules; the LLM is never
  // called on this path.
  computeBulk: (data: {
    lines: Array<{ product_id: string; qty: number; variant_sku?: string | null }>;
  }) => api.post('/sales-tools/quote/compute-bulk', data),
  aiAnswer: (data: {
    query: string;
    qty: number;
    variant_sku?: string | null;
    product_id?: string | null;
    unit_price_before_discount: number;
    discount_percent: number;
    unit_price_after_discount: number;
    total_price: number;
    selected_tier?: { min_qty: number; max_qty?: number | null; percent: number } | null;
    discount_policy_title?: string | null;
    warranty_months?: number | null;
  }) => api.post('/sales-tools/quote/answer', data),
};

// Sales-portal product picker. Returns the same shape as
// /content/products but does NOT require a current session — the FE
// uses it for bulk-quote line editors that work as soon as the
// operator is signed in.
export const productPickerAPI = {
  list: (limit = 200) =>
    api.get('/products/', { params: { limit, in_stock_only: false } }),
};
