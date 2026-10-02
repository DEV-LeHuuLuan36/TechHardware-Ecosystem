/** Vietnamese Dong formatter.
 *  `3500000` -> "3.500.000 ₫" (locale-aware grouping, no fractional digits).
 *  Falls back to em-dash for null/undefined/NaN. */
export function formatVND(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  try {
    return `${new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 }).format(value)} ₫`;
  } catch {
    return `${value.toLocaleString('vi-VN')} ₫`;
  }
}

/** Convenience parser for the variant_price number input.
 *  Accepts digits and a single "." or "," as the decimal separator. */
export function parseVNDInput(raw: string): number {
  if (!raw) return 0;
  const normalized = raw.replace(/[^0-9.,-]/g, '').replace(',', '.');
  const num = Number(normalized);
  return Number.isFinite(num) ? num : 0;
}

const API_BASE_URL =
  (import.meta as any).env?.VITE_API_URL || 'http://127.0.0.1:8000';

/** Build a fully qualified URL for a product image stored on the backend.
 *
 * The backend serves images under
 *   /api/v1/uploads/products/<sku>/<filename>
 * without authentication (see backend/app/main.py::
 * public_product_image). Storing only the relative path in MongoDB
 * means the same row works in dev (admin-web on 5174) and prod — but
 * a bare relative path resolves against the FE's own origin, so the
 * browser fetches 127.0.0.1:5174/api/v1/... which 404s. Always go
 * through this helper so the URL points at the API host. */
export function productImageUrl(path: string | null | undefined): string {
  if (!path) return '';
  if (/^https?:\/\//i.test(path)) return path;
  const cleaned = path.replace(/^uploads\//, '');
  const prefix = cleaned.startsWith('/') ? cleaned : `/${cleaned}`;
  if (prefix.startsWith('/api/v1/')) return `${API_BASE_URL}${prefix}`;
  return `${API_BASE_URL}/api/v1/uploads/${prefix.replace(/^\/+/, '')}`;
}

export default formatVND;