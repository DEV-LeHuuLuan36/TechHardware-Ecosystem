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
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(USER_KEY);
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(USER_KEY);
      window.dispatchEvent(new Event('th:auth:401'));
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

                                                        
/**
 * Milliseconds without a single byte before the assistant stream is
 * treated as dead.
 *
 * The server sends a heartbeat every 15s while Ollama is generating, so a
 * 60s silence means the connection is broken — not merely slow. Without
 * this watchdog the fetch promise never settles and the composer stays
 * locked on "Dừng" forever.
 */
export const ASSISTANT_STREAM_STALL_MS = 60_000;

export const assistantAPI = {
  ask: (data: {
    query: string;
    qty?: number;
    product_keywords?: string[];
    mode?: 'assistant' | 'qa';
    tone?: 'friendly' | 'formal' | 'concise';
    conversation_id?: string | null;
    request_id?: string | null;
  }, options?: { signal?: AbortSignal }) => api.post('/assistant/ask', data, options),
  askStream: async (
    data: {
      query: string;
      qty?: number;
      product_keywords?: string[];
      mode?: 'assistant' | 'qa';
      tone?: 'friendly' | 'formal' | 'concise';
      conversation_id?: string | null;
      request_id?: string | null;
      clarification_id?: string | null;
      option_id?: string | null;
      selected_variant_sku?: string | null;
      selected_storage?: string | null;
      selected_color?: string | null;
      selected_product_id?: string | null;
      is_skip?: boolean;
      custom_input?: string | null;
    },
    options?: {
      signal?: AbortSignal;
      onCitations?: (items: unknown[]) => void;
      onStatus?: (phase: string) => void;
      onDelta?: (delta: string) => void;
      onStreamMeta?: (meta: { mode?: string; branch?: string; first_delta_ms?: number | null; ollama_done_ms?: number | null; emitted_chars?: number }) => void;
    },
  ): Promise<any> => {
    const token =
      localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY);
    const request_id =
      data.request_id || Math.random().toString(16).slice(2) + Date.now().toString(16);
    const controller = new AbortController();
    if (options?.signal) {
      if (options.signal.aborted) controller.abort();
      else options.signal.addEventListener('abort', () => controller.abort());
    }
    // The request can hang before any header arrives (the backend holds the
    // call behind the global Ollama lock). Bound that wait too, otherwise
    // the fetch promise never settles and the slot stays locked.
    const openTimer = setTimeout(() => {
      controller.abort();
    }, ASSISTANT_STREAM_STALL_MS);
    let res: Response;
    try {
      res = await fetch(`${API_BASE_URL}/api/v1/assistant/ask/stream`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          Accept: 'text/event-stream',
        },
        body: JSON.stringify({ ...data, request_id }),
        signal: controller.signal,
      });
    } catch (e: any) {
      clearTimeout(openTimer);
      if (e?.name === 'AbortError' && !options?.signal?.aborted) {
        const err: any = new Error('Assistant stream stalled.');
        err.code = 'ERR_STREAM_STALLED';
        err.retryable = true;
        throw err;
      }
      throw e;
    }
    clearTimeout(openTimer);
    if (!res.ok || !res.body) {
      let detail: unknown = null;
      try {
        detail = await res.json();
      } catch {
      }
      const retryAfter = res.headers.get('retry-after');
      const err: any = new Error(
        (detail as any)?.error?.message || `Request failed with status ${res.status}`,
      );
      err.response = {
        status: res.status,
        data: detail ?? { error: { message: err.message } },
        headers: { 'retry-after': retryAfter },
      };
      err.code = res.status === 429 ? 'ERR_RATE_LIMITED' : 'ERR_BAD_RESPONSE';
      throw err;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let finalResponse: any = null;
    // Watchdog: the server heartbeats every 15s, so a longer silence means
    // the connection is dead. The timer is re-armed on every byte so a slow
    // but healthy stream never trips it.
    let stalled = false;
    let stallTimer: ReturnType<typeof setTimeout> | null = null;
    const clearStall = () => {
      if (stallTimer != null) {
        clearTimeout(stallTimer);
        stallTimer = null;
      }
    };
    const armStall = () => {
      clearStall();
      stallTimer = setTimeout(() => {
        stalled = true;
        // cancel() rejects when the body is already errored; swallow it
        // so the aborted turn never surfaces as an unhandled rejection.
        reader.cancel().catch(() => {});
        // Abort as well: cancelling the reader alone can leave the
        // connection half-open, so the backend would keep holding the
        // Ollama lock and the user's queue slot for the old turn.
        try {
          controller.abort();
        } catch {
          // Already aborted — nothing to release.
        }
      }, ASSISTANT_STREAM_STALL_MS);
    };
    const handleBlock = (block: string) => {
      if (!block.trim() || block.startsWith(':')) return;
      let event = '';
      const dataLines: string[] = [];
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim();
        else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
      }
      if (!event || !dataLines.length) return;
      let payload: any = null;
      try {
        payload = JSON.parse(dataLines.join('\n'));
      } catch {
        return;
      }
      if (event === 'citations') {
        options?.onCitations?.(payload.items || []);
      } else if (event === 'status') {
        options?.onStatus?.(payload.phase || event);
      } else if (event === 'delta') {
        if (typeof payload.delta === 'string' && payload.delta) {
          options?.onDelta?.(payload.delta);
        } else if (typeof (payload as any).text === 'string' && (payload as any).text) {
          options?.onDelta?.((payload as any).text);
        }
      } else if (event === 'stream_meta') {
        options?.onStreamMeta?.(payload || {});
      } else if (event === 'final') {
        finalResponse = payload.response || payload;
      } else if (event === 'error') {
        const err: any = new Error(payload.message || 'Assistant stream failed.');
        const retryable = payload.retryable === true;
        const status = payload.code === 'ALREADY_RUNNING' ? 429 : 500;
        err.response = {
          status,
          data: { error: { code: payload.code, message: payload.message, detail: payload } },
          headers: {},
        };
        err.code = payload.code || 'ERR_STREAM';
        err.retryable = retryable;
        throw err;
      }
    };
    const pump = async (): Promise<any> => {
      armStall();
      for (;;) {
        const { done, value } = await reader.read();
        if (value) {
          armStall();
          buf += decoder.decode(value, { stream: !done });
        }
        let idx: number;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          handleBlock(block);
        }
        if (done) break;
        if (finalResponse) break;
      }
      // A final frame split across the last TCP chunk has no trailing
      // blank line; parse the tail instead of dropping it.
      if (buf.trim() && !finalResponse) handleBlock(buf);
      return finalResponse;
    };
    try {
      let out: any = null;
      try {
        out = await pump();
      } catch (err: any) {
        // Cancelling the reader may surface as a rejection instead of a
        // clean end-of-stream; report it as a stall either way.
        if (!stalled) throw err;
      }
      // A complete answer wins over the watchdog: if the final frame
      // landed in the same tick the timer fired, the turn is done.
      if (out) return out;
      if (stalled) {
        const err: any = new Error('Assistant stream stalled.');
        err.code = 'ERR_STREAM_STALLED';
        err.retryable = true;
        throw err;
      }
      throw new Error('Assistant stream closed without a final response.');
    } finally {
      clearStall();
      reader.cancel().catch(() => {});
    }
  },
  getCitations: (messageId: string) =>
    api.get(`/assistant/messages/${messageId}/citations`),
  sendFeedback: (
    messageId: string,
    data: { rating: 'up' | 'down' | null; comment?: string },
  ) => api.post(`/assistant/messages/${messageId}/feedback`, data),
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

                                                      
export const historyAPI = {
  list: (limit = 50) =>
    api.get('/conversations', { params: { limit } }),
  detail: (messageId: string) =>
    api.get(`/history/${messageId}`),
  getTrace: (messageId: string) =>
    api.get(`/messages/${messageId}/trace`),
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
    product_id?: string;
    topic?: string;
    previous_content?: string;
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
    infer_content_type?: boolean;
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
  sendFeedback: (
    draftId: string,
    data: { rating: 'up' | 'down' | null; comment?: string },
  ) => api.post(`/content/consult/${draftId}/feedback`, data),
};

export const marketingAPI = {
  listTargetProducts: () => api.get('/content/products'),
};

export const quoteAPI = {
  compute: (data: { query: string; qty: number; variant_sku?: string | null }) =>
    api.post('/sales-tools/quote/compute', data),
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

export const productPickerAPI = {
  list: (limit = 200) =>
    api.get('/products/', { params: { limit, in_stock_only: false } }),
};
