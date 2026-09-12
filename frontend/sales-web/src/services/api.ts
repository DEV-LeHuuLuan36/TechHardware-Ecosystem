import axios from 'axios';

const API_BASE_URL = (import.meta as any).env?.VITE_API_URL || 'http://127.0.0.1:8000';

export const api = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('th_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

export const authAPI = {
  login: (data: { username: string; password: string }) => api.post('/auth/login', data),
  register: (data: any) => api.post('/auth/register', data),
  getMe: () => api.get('/auth/me'),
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
  check: (product_ids: string[]) => api.post('/compatibility/check', { product_ids }),
  getCompatibleParts: (params: { target_category_id: string; cpu_product_id?: string; motherboard_product_id?: string }) =>
    api.get('/compatibility/compatible-parts', { params }),
};

export const ordersAPI = {
  create: (data: any) => api.post('/orders/', data),
  list: () => api.get('/orders/'),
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
