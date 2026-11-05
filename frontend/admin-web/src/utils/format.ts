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

/** Locale date formatter for API dates that may be null.
 *  A row imported without a promo-date column has no effective date,
 *  so the cell must show an em-dash instead of an invalid date. */
export function formatDate(value: string | null | undefined): string {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString('vi-VN');
}

const API_BASE_URL =
  (import.meta as any).env?.VITE_API_URL || 'http://127.0.0.1:8000';

/** Build a fully qualified URL for a product image stored on the backend.
 *
 * The backend serves images under
 *   /api/v1/uploads/products/<sku>/<filename>
 * without authentication (see backend/app/main.py::
 * public_product_image). Stored values in MongoDB are RELATIVE to
 * ``UPLOAD_DIR`` so the same row works in dev (admin-web on 5174)
 * and prod. Common shapes the API can return:
 *
 *   - ``products/<sku>/<hash>.<ext>``     (newly persisted)
 *   - ``products\<sku>\<hash>.<ext>``     (legacy Windows-path build)
 *   - ``/uploads/products/<sku>/...``     (legacy absolute-from-root)
 *   - ``https:
 *
 * The bare relative path resolves against the FE's own origin (the
 * 5174 admin-web host), which 404s, so the URL must be rewritten to
 * the API host. We always go through this helper.
 */
export function productImageUrl(path: string | null | undefined): string {
  if (!path) return '';
  if (/^https?:\/\//i.test(path)) return path;
  // Strip "uploads/" or "/uploads/" so the path is relative to
  // UPLOAD_DIR; collapse backslashes (legacy Windows-path entries)
  // into forward slashes; collapse any leading slashes.
  let rel = path.replace(/\\/g, '/').replace(/^\/?(uploads\/)?/, '');
  // rel is now something like "products/<sku>/<hash>.<ext>".
  // The public mount lives at /api/v1/uploads/<rel>. If rel is
  // already prefixed with "products/" we keep it; otherwise we
  // still wrap it under /uploads/ as a fallback so legacy data
  // keeps rendering.
  return `${API_BASE_URL}/api/v1/uploads/${rel.replace(/^\/+/, '')}`;
}

export default formatVND;