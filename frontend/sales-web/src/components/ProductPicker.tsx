import React, { useEffect, useMemo, useRef, useState } from 'react';

export interface ProductPickerItem {
  id: string;
  name: string;
  brand: string;
  model_family?: string;
  /** Variant-level price (preferred) or list price fallback. */
  list_price?: number;
  /** Variant summary for the row label. */
  variant_label?: string;
  /** When true the product is excluded from the picker. */
  discontinued?: boolean;
}

export interface ProductPickerProps {
  items: ProductPickerItem[];
  value: string;
  onChange: (id: string) => void;
  placeholder?: string;
  emptyText?: string;
  /** Show the variant label (dung lượng, màu) and list price. */
  showVariant?: boolean;
  testId?: string;
  /** aria-label for the input. */
  ariaLabel?: string;
}

const stripDiacritics = (s: string): string =>
  s
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();

const formatVnd = (n: number | undefined | null): string => {
  if (n == null || !Number.isFinite(n)) return '—';
  return `${n.toLocaleString('vi-VN')}đ`;
};

const matches = (item: ProductPickerItem, q: string): boolean => {
  if (!q) return true;
  const norm = stripDiacritics(q);
  const haystack = [
    item.name,
    item.brand,
    item.model_family || '',
    item.variant_label || '',
    item.id,
  ]
    .map(stripDiacritics)
    .join(' ');
  return haystack.includes(norm);
};

/**
 * Dark-theme product combobox.
 * - Type to filter by name / brand / model / SKU, diacritic + case
 *   insensitive.
 * - Arrow up / down to move the highlight, Enter to select, Esc to
 *   close.
 * - Each row shows the variant (dung lượng, màu) and the list price.
 * - Empty state: a single human-readable line, no technical jargon.
 */
export const ProductPicker: React.FC<ProductPickerProps> = ({
  items,
  value,
  onChange,
  placeholder,
  emptyText,
  showVariant = true,
  testId,
  ariaLabel,
}) => {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState<number>(-1);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selected = useMemo(
    () => items.find((it) => it.id === value) || null,
    [items, value],
  );

  // When the value is reset by the parent, clear the local query so
  // the displayed label doesn't go stale.
  useEffect(() => {
    if (!value) setQuery('');
  }, [value]);

  // Close on outside click.
  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener('mousedown', handler);
    return () => window.removeEventListener('mousedown', handler);
  }, [open]);

  const filtered = useMemo(
    () => items.filter((it) => matches(it, query) && !it.discontinued),
    [items, query],
  );

  const displayLabel = selected
    ? `${selected.name}${selected.brand ? ` — ${selected.brand}` : ''}`
    : '';

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setHighlight((h) => Math.min(filtered.length - 1, h + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHighlight((h) => Math.max(0, h - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const pick = filtered[highlight] || filtered[0];
      if (pick) {
        onChange(pick.id);
        setQuery('');
        setOpen(false);
        setHighlight(-1);
      }
    } else if (e.key === 'Escape') {
      setOpen(false);
      setHighlight(-1);
    }
  };

  return (
    <div ref={wrapRef} className="relative" data-testid={testId}>
      <input
        ref={inputRef}
        type="text"
        value={open ? query : displayLabel}
        placeholder={placeholder}
        aria-label={ariaLabel}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
          setHighlight(0);
        }}
        onFocus={() => {
          setOpen(true);
          if (selected) {
            // pre-populate the search box with the current name so the
            // user can immediately narrow it down
            setQuery(selected.name);
          }
        }}
        onKeyDown={onKeyDown}
        autoComplete="off"
        spellCheck={false}
        className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-violet-500"
      />
      {open && (
        <div
          role="listbox"
          className="absolute z-20 left-0 right-0 mt-1 max-h-72 overflow-y-auto rounded-lg border border-slate-700 bg-slate-950 shadow-2xl"
        >
          {filtered.length === 0 ? (
            <div className="px-3 py-2 text-xs text-slate-500 italic">
              {emptyText || 'Chưa có sản phẩm đang bán.'}
            </div>
          ) : (
            filtered.map((it, idx) => {
              const active = idx === highlight || it.id === value;
              return (
                <button
                  key={it.id}
                  type="button"
                  role="option"
                  aria-selected={it.id === value}
                  onMouseEnter={() => setHighlight(idx)}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    onChange(it.id);
                    setQuery('');
                    setOpen(false);
                    setHighlight(-1);
                  }}
                  className={`w-full text-left px-3 py-2 text-sm transition-colors ${
                    active
                      ? 'bg-violet-500/15 text-violet-200'
                      : 'text-slate-200 hover:bg-slate-800/70'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate">
                      <span className="font-medium">{it.name}</span>
                      {it.brand && (
                        <span className="text-slate-400"> — {it.brand}</span>
                      )}
                    </span>
                    {showVariant && it.list_price != null && (
                      <span className="text-[11px] text-slate-400 font-mono whitespace-nowrap">
                        {formatVnd(it.list_price)}
                      </span>
                    )}
                  </div>
                  {showVariant && it.variant_label && (
                    <div className="text-[11px] text-slate-500 truncate">
                      {it.variant_label}
                    </div>
                  )}
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
};

export default ProductPicker;
