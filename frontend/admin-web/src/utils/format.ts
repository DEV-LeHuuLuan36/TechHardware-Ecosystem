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

export default formatVND;