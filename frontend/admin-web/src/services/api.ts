import axios from 'axios';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

export const api = axios.create({
  baseURL: `${API_BASE_URL}/api/v1`,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('th_admin_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

export const authAPI = {
  login: (data: { username: string; password: string }) => api.post('/auth/login', data),
  getMe: () => api.get('/auth/me'),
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
  listPolicies: () => api.get('/pricing/policies'),
  createPolicy: (data: any) => api.post('/pricing/policies', data),
};

export const warrantyAPI = {
  listPolicies: () => api.get('/warranty/policies'),
  createPolicy: (data: any) => api.post('/warranty/policies', data),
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
  upload: (formData: FormData) => api.post('/documents/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  }),
  delete: (id: string) => api.delete(`/documents/${id}`),
};

export const usersAPI = {
  list: () => api.get('/users/'),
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
