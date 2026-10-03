import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Calculator,
  ClipboardCopy,
  Loader2,
  Plus,
  Save,
  Sparkles,
  Square,
  Trash2,
} from 'lucide-react';
import { contentAPI, quoteAPI, getErrorMessage, productPickerAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';
import { ProductPicker, ProductPickerItem } from '../components/ProductPicker';
import {
  RUN_SLOT_KEYS,
  ContentConsultRequest,
  ContentConsultResult,
  contentSlotKeyForMode,
  ContentMode,
} from '../context/RunStore/store';
import { useRunSlot, useRunActions } from '../context/RunStore/useRunStore';

type ContentType = 'customer_reply' | 'quote_email' | 'cskh_script';
type Tone = 'friendly' | 'formal' | 'concise';

interface DraftItem {
  id: string;
  content_type: ContentType;
  title: string | null;
  source_query: string;
  content_generated: string;
  content_final: string | null;
  created_at: string;
  edited_at: string | null;
  snapshot_version: number;
  quote_figures?: Record<string, unknown> | null;
}

interface BulkLineApi {
  line_id: string;
  product_id: string;
  product_name: string;
  variant_sku: string;
  qty: number;
  unit_price_before_discount: number;
  discount_percent: number;
  discount_tier: { min_qty: number; max_qty?: number | null; percent: number } | null;
  unit_price_after_discount: number;
  total_price: number;
  combo_applied: boolean;
  combo_percent: number | null;
  applied_rule: string | null;
}

interface BulkQuoteApi {
  lines: BulkLineApi[];
  total_before_combo: number;
  total_after_combo: number;
  grand_total: number;
  elapsed_ms: number;
}

interface ProductListItem {
  id: string;
  name: string;
  brand: string;
  category_id?: string;
  model_family?: string;
  variants: Array<{
    variant_sku: string;
    storage?: string | null;
    color?: string | null;
    region?: string | null;
    price: number;
    stock_qty?: number;
  }>;
}

interface QuoteLine {
  /** Local line key (uuid-ish). */
  id: string;
  /** Selected product id from the picker. */
  productId: string;
  /** Cached product metadata for the picker label. */
  productLabel: string;
  /** Selected variant_sku, or empty for "first positive price". */
  variantSku: string;
  /** Quantity — always a positive integer. */
  qty: number;
}

const CONTENT_TYPE_LABEL_KEY: Record<ContentType, string> = {
  customer_reply: 'contentStudio.typeCustomerReply',
  quote_email: 'contentStudio.typeQuoteEmail',
  cskh_script: 'contentStudio.typeCskhScript',
};

function contentTypeLabelKey(value: unknown): string {
  if (typeof value === 'string' && value in CONTENT_TYPE_LABEL_KEY) {
    return CONTENT_TYPE_LABEL_KEY[value as ContentType];
  }
  return 'contentStudio.unknownType';
}

const TONE_LABEL_KEY: Record<Tone, string> = {
  friendly: 'contentStudio.toneFriendly',
  formal: 'contentStudio.toneFormal',
  concise: 'contentStudio.toneConcise',
};

const MAX_LINES = 20;

const formatVnd = (n: number) =>
  `${(Math.round(n) || 0).toLocaleString('vi-VN')}đ`;

const tierLabel = (t: BulkLineApi['discount_tier']): string => {
  if (!t) return '—';
  const mn = t.min_qty;
  const mx = t.max_qty == null ? '∞' : t.max_qty;
  return `${mn}–${mx} chiếc · ${t.percent}%`;
};

const makeLineId = (() => {
  let n = 0;
  return () => `line-${++n}-${Date.now().toString(36)}`;
})();

const CONTENT_TYPE_TO_MODE: Record<ContentType, ContentMode> = {
  customer_reply: 'tuvan',
  quote_email: 'guikhach',
  cskh_script: 'kichban',
};

export const ContentStudio: React.FC = () => {
  const { t } = useTranslation();
  const [contentType, setContentType] = useState<ContentType>('customer_reply');
  const [tone, setTone] = useState<Tone>('friendly');
  const [sourceQuery, setSourceQuery] = useState('');
  const [editableContent, setEditableContent] = useState('');
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [generatedSnapshot, setGeneratedSnapshot] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftItem[]>([]);

  // Per-mode run slots. The active slot depends on the currently
  // selected content type, so navigating or remounting keeps the live
  // run visible and lets the operator stop it from any tab.
  const activeSlotKey = contentSlotKeyForMode(CONTENT_TYPE_TO_MODE[contentType]);
  const slot = useRunSlot(activeSlotKey);
  const actions = useRunActions();
  const isSlotRunning = slot.inProgress;

  // --- Bulk quote state ---
  const [quoteLines, setQuoteLines] = useState<QuoteLine[]>([
    { id: makeLineId(), productId: '', productLabel: '', variantSku: '', qty: 30 },
  ]);
  const [bulkResult, setBulkResult] = useState<BulkQuoteApi | null>(null);
  const [bulkComputing, setBulkComputing] = useState(false);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const [productList, setProductList] = useState<ProductListItem[]>([]);
  const [productsLoading, setProductsLoading] = useState(false);
  const debounceRef = useRef<number | null>(null);

  useEffect(() => {
    void loadDrafts();
  }, []);

  useEffect(() => {
    if (contentType === 'quote_email' && productList.length === 0 && !productsLoading) {
      void loadProducts();
    }
  }, [contentType, productList.length, productsLoading]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 2200);
    return () => clearTimeout(t);
  }, [toast]);

  async function loadDrafts() {
    try {
      const res = await contentAPI.list(20);
      const items = (res.data.items || []) as DraftItem[];
      setDrafts(items);
    } catch {
      // Silent — list failure is non-blocking on first load.
    }
  }

  async function loadProducts() {
    setProductsLoading(true);
    try {
      const res = await productPickerAPI.list(200);
      const items = ((res.data.items as ProductListItem[]) || []).filter(
        (p) => p.variants && p.variants.length > 0,
      );
      setProductList(items);
    } catch {
      setProductList([]);
    } finally {
      setProductsLoading(false);
    }
  }

  // -------- Bulk quote helpers --------
  const pickerItems: ProductPickerItem[] = useMemo(
    () =>
      productList.map((p) => {
        const v = p.variants[0] || null;
        const variantLabel = v
          ? [v.storage, v.color, v.region].filter(Boolean).join(' · ')
          : '';
        return {
          id: p.id,
          name: p.name,
          brand: p.brand,
          model_family: p.model_family,
          list_price: v ? v.price : undefined,
          variant_label: variantLabel,
        };
      }),
    [productList],
  );

  const variantOptionsForLine = useCallback(
    (line: QuoteLine): Array<{ value: string; label: string; price: number }> => {
      const p = productList.find((x) => x.id === line.productId);
      if (!p) return [];
      return p.variants
        .filter((v) => v && v.variant_sku)
        .map((v) => ({
          value: v.variant_sku,
          label: [v.storage, v.color, v.region].filter(Boolean).join(' · ') || v.variant_sku,
          price: v.price,
        }));
    },
    [productList],
  );

  const addLine = () => {
    if (quoteLines.length >= MAX_LINES) return;
    setQuoteLines((prev) => [
      ...prev,
      { id: makeLineId(), productId: '', productLabel: '', variantSku: '', qty: 1 },
    ]);
  };

  const removeLine = (id: string) => {
    setQuoteLines((prev) => (prev.length <= 1 ? prev : prev.filter((l) => l.id !== id)));
  };

  const updateLine = (id: string, patch: Partial<QuoteLine>) => {
    setQuoteLines((prev) =>
      prev.map((l) => (l.id === id ? { ...l, ...patch } : l)),
    );
  };

  const mergeSameVariant = (lines: QuoteLine[]): QuoteLine[] => {
    const map = new Map<string, QuoteLine>();
    for (const l of lines) {
      if (!l.productId) continue;
      const key = `${l.productId}::${l.variantSku || '*'}`;
      const existing = map.get(key);
      if (existing) {
        existing.qty = Math.min(100_000, existing.qty + l.qty);
      } else {
        map.set(key, { ...l });
      }
    }
    return Array.from(map.values());
  };

  const validLines = useMemo(
    () =>
      mergeSameVariant(
        quoteLines.filter(
          (l) =>
            l.productId &&
            Number.isFinite(l.qty) &&
            Number.isInteger(l.qty) &&
            l.qty >= 1,
        ),
      ),
    [quoteLines],
  );

  // Debounced auto-compute when lines change.
  useEffect(() => {
    if (contentType !== 'quote_email') return;
    if (debounceRef.current) {
      window.clearTimeout(debounceRef.current);
    }
    if (validLines.length === 0) {
      setBulkResult(null);
      setBulkError(null);
      return;
    }
    debounceRef.current = window.setTimeout(() => {
      void runBulkCompute(validLines);
    }, 300);
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(validLines), contentType]);

  async function runBulkCompute(lines: QuoteLine[]) {
    setBulkComputing(true);
    setBulkError(null);
    try {
      const res = await quoteAPI.computeBulk({
        lines: lines.map((l) => ({
          product_id: l.productId,
          qty: l.qty,
          variant_sku: l.variantSku || null,
        })),
      });
      setBulkResult(res.data as BulkQuoteApi);
    } catch (e: any) {
      setBulkResult(null);
      setBulkError(getErrorMessage(e, t('contentStudio.errorGenerate')));
    } finally {
      setBulkComputing(false);
    }
  }

  // -------- Drafts: generate / save / copy / load --------
  async function handleGenerate() {
    const query = sourceQuery.trim();
    if (!query || query.length < 5) {
      setError(t('contentStudio.minQuery'));
      return;
    }
    if (contentType === 'quote_email' && validLines.length === 0) {
      setError(t('contentStudio.quoteNeedCompute'));
      return;
    }
    const slotKey = activeSlotKey;
    const request: ContentConsultRequest = {
      contentType,
      sourceQuery: query,
      tone,
    };
    const started = actions.begin(slotKey, request);
    if (!started) {
      // Same mode is already running — refuse duplicate submit.
      return;
    }
    setError(null);
    try {
      const payload: Parameters<typeof contentAPI.consult>[0] = {
        content_type: contentType,
        source_query: query,
        tone,
      };
      if (contentType === 'quote_email' && bulkResult && bulkResult.lines.length > 0) {
        const first = bulkResult.lines[0];
        payload.quote_unit_price_before_discount = first.unit_price_before_discount;
        payload.quote_discount_percent = first.discount_percent;
        payload.quote_unit_price_after_discount = first.unit_price_after_discount;
        payload.quote_total_price = bulkResult.grand_total;
        payload.quote_qty = bulkResult.lines.reduce((s, l) => s + l.qty, 0);
        payload.quote_selected_tier = first.discount_tier ?? undefined;
        payload.quote_discount_policy_title = first.applied_rule ?? undefined;
        payload.quote_warranty_months = null;
      }
      const res = await contentAPI.consult(payload, { signal: started.abortController.signal });
      const data = res.data;
      const result: ContentConsultResult = {
        id: data.id,
        content_generated: data.content_generated || '',
        outcome: data.outcome,
      };
      actions.finish(slotKey, result);
      setGeneratedSnapshot(data.content_generated || '');
      setEditableContent(data.content_generated || '');
      setCurrentId(data.id);
      await loadDrafts();
      if (data.outcome === 'NO_DATA') {
        setToast(t('contentStudio.toastNoData'));
      } else {
        setToast(t('contentStudio.toastCreated'));
      }
    } catch (e: any) {
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') return;
      setError(getErrorMessage(e, t('contentStudio.errorGenerate')));
      actions.fail(slotKey, getErrorMessage(e, t('contentStudio.errorGenerate')));
    }
  }

  // On remount, restore the prior result for the active mode so the
  // operator does not lose the freshly generated draft.
  useEffect(() => {
    if (isSlotRunning) return;
    const r = slot.result as ContentConsultResult | null;
    if (r && r.content_generated && !currentId) {
      setCurrentId(r.id);
      setGeneratedSnapshot(r.content_generated);
      setEditableContent(r.content_generated);
    }
  }, [slot.result, isSlotRunning, currentId]);

  async function handleSave() {
    if (!currentId) return;
    setSaving(true);
    try {
      await contentAPI.patch(currentId, {
        content: editableContent,
        title: null,
      });
      setToast(t('contentStudio.toastSaved'));
      await loadDrafts();
    } catch (e: any) {
      setError(getErrorMessage(e, t('contentStudio.errorSave')));
    } finally {
      setSaving(false);
    }
  }

  async function handleCopy() {
    if (!editableContent) return;
    try {
      await navigator.clipboard.writeText(editableContent);
      setToast(t('contentStudio.toastCopied'));
    } catch {
      setError(t('contentStudio.errorCopy'));
    }
  }

  function handleClear() {
    setCurrentId(null);
    setEditableContent('');
    setGeneratedSnapshot('');
    setSourceQuery('');
    setError(null);
  }

  function handleContentTypeChange(next: ContentType) {
    setContentType(next);
  }

  function handleLoadDraft(d: DraftItem) {
    setCurrentId(d.id);
    setContentType(d.content_type);
    setGeneratedSnapshot(d.content_generated);
    setEditableContent(d.content_final || d.content_generated);
    setSourceQuery(d.source_query);
    setToast(t('contentStudio.toastLoaded'));
  }

  const wasEdited =
    !!currentId &&
    !!generatedSnapshot &&
    editableContent !== generatedSnapshot;

  const placeholder =
    contentType === 'quote_email'
      ? t('contentStudio.placeholderQuote')
      : contentType === 'cskh_script'
        ? t('contentStudio.placeholderCskh')
        : t('contentStudio.placeholderReply');

  const quoteLinesValid = validLines.length > 0;
  const generateDisabled = isSlotRunning || (contentType === 'quote_email' && !quoteLinesValid);

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6 flex-1 flex flex-col min-h-0">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          {t('contentStudio.badge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('contentStudio.title')}</h1>
      </header>

      {toast && (
        <div className="rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-sm px-4 py-2">
          {toast}
        </div>
      )}
      {error && (
        <div className="rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 text-sm px-4 py-2">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="space-y-4 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('contentStudio.labelContentType')}
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              {(Object.keys(CONTENT_TYPE_LABEL_KEY) as ContentType[]).map((ct) => (
                <button
                  key={ct}
                  type="button"
                  onClick={() => handleContentTypeChange(ct)}
                  className={`text-xs font-medium px-3 py-2 rounded-lg border transition-colors ${
                    contentType === ct
                      ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {t(contentTypeLabelKey(ct))}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('contentStudio.labelTone')}
            </label>
            <div className="flex gap-2">
              {(Object.keys(TONE_LABEL_KEY) as Tone[]).map((tk) => (
                <button
                  key={tk}
                  type="button"
                  onClick={() => setTone(tk)}
                  className={`text-xs font-medium px-3 py-1.5 rounded-full border transition-colors ${
                    tone === tk
                      ? 'bg-violet-500/15 border-violet-500/40 text-violet-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {t(TONE_LABEL_KEY[tk])}
                </button>
              ))}
            </div>
          </div>

          {contentType === 'quote_email' && (
            <div className="space-y-3 border border-emerald-500/30 rounded-lg p-3 bg-emerald-500/5">
              <div className="flex items-center gap-2">
                <Calculator className="w-3.5 h-3.5 text-emerald-300" />
                <span className="text-[11px] uppercase tracking-wider text-emerald-300 font-semibold">
                  {t('contentStudio.quotePanelTitle')}
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                {t('contentStudio.quotePanelHelp')}
              </p>
              <div className="space-y-2">
                {quoteLines.map((line, idx) => {
                  const variants = variantOptionsForLine(line);
                  return (
                    <div
                      key={line.id}
                      className="grid grid-cols-1 sm:grid-cols-[1fr,1fr,90px,auto] gap-2 items-end"
                    >
                      <div>
                        <label className="block text-[10px] uppercase tracking-wide text-slate-400 mb-1">
                          Sản phẩm
                        </label>
                        {productsLoading ? (
                          <div className="text-xs text-slate-500 italic px-1 py-2">
                            {t('contentStudio.quoteProductPlaceholder')}
                          </div>
                        ) : (
                          <ProductPicker
                            items={pickerItems}
                            value={line.productId}
                            onChange={(id) => {
                              const p = productList.find((x) => x.id === id);
                              const first = p?.variants[0]?.variant_sku || '';
                              updateLine(line.id, {
                                productId: id,
                                productLabel: p?.name || '',
                                variantSku: first,
                              });
                            }}
                            placeholder={t('contentStudio.quoteProductPlaceholder')}
                            emptyText="Chưa có sản phẩm đang bán."
                            showVariant={false}
                          />
                        )}
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase tracking-wide text-slate-400 mb-1">
                          Biến thể
                        </label>
                        <select
                          value={line.variantSku}
                          onChange={(e) =>
                            updateLine(line.id, { variantSku: e.target.value })
                          }
                          className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-emerald-500"
                        >
                          {variants.length === 0 ? (
                            <option value="">—</option>
                          ) : (
                            variants.map((v) => (
                              <option key={v.value} value={v.value}>
                                {v.label} · {formatVnd(v.price)}
                              </option>
                            ))
                          )}
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase tracking-wide text-slate-400 mb-1">
                          Số lượng
                        </label>
                        <input
                          type="number"
                          inputMode="numeric"
                          min={1}
                          step={1}
                          value={Number.isFinite(line.qty) ? line.qty : ''}
                          onChange={(e) => {
                            const raw = e.target.value;
                            if (raw === '' || /^\d+$/.test(raw)) {
                              updateLine(line.id, {
                                qty: raw === '' ? 0 : parseInt(raw, 10),
                              });
                            }
                          }}
                          className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-emerald-500"
                        />
                      </div>
                      <button
                        type="button"
                        onClick={() => removeLine(line.id)}
                        disabled={quoteLines.length <= 1}
                        className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:bg-slate-900 disabled:text-slate-600 text-slate-300 transition-colors"
                        title="Xoá dòng"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                      <div className="col-span-full text-[11px] text-slate-500">
                        Dòng {idx + 1}
                      </div>
                    </div>
                  );
                })}
                <button
                  type="button"
                  onClick={addLine}
                  disabled={quoteLines.length >= MAX_LINES}
                  className="inline-flex items-center gap-2 text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-700 bg-slate-800/40 hover:border-slate-500 text-slate-200 disabled:opacity-50"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Thêm dòng ({quoteLines.length}/{MAX_LINES})
                </button>
              </div>

              {bulkError && (
                <p role="alert" className="text-[11px] text-rose-300">
                  {bulkError}
                </p>
              )}

              {bulkComputing && (
                <div className="text-[11px] text-slate-400 inline-flex items-center gap-2">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  Đang tính theo số lượng…
                </div>
              )}

              {bulkResult && bulkResult.lines.length > 0 && (
                <div className="space-y-1 text-[11px] font-mono">
                  {bulkResult.lines.map((ln) => (
                    <div
                      key={ln.line_id}
                      className="grid grid-cols-[1fr,auto,auto] gap-x-3 gap-y-0.5 text-slate-300 border-t border-slate-800/60 pt-1"
                    >
                      <span className="truncate">
                        {ln.product_name}
                        {ln.variant_sku ? ` · ${ln.variant_sku}` : ''} × {ln.qty}
                      </span>
                      <span className="text-right whitespace-nowrap">
                        {formatVnd(ln.unit_price_before_discount)}
                        {ln.discount_percent > 0 ? (
                          <>
                            {' '}
                            <span className="text-amber-300">
                              {ln.discount_percent}%
                            </span>
                          </>
                        ) : null}
                      </span>
                      <span className="text-right text-emerald-300 whitespace-nowrap">
                        {formatVnd(ln.total_price)}
                      </span>
                      <span className="col-span-3 text-[10px] text-slate-500">
                        {ln.discount_percent > 0
                          ? tierLabel(ln.discount_tier)
                          : 'Không áp dụng'}
                        {ln.combo_applied && (
                          <>
                            {' · '}
                            <span className="text-cyan-300">đã áp combo</span>
                          </>
                        )}
                        {ln.applied_rule === 'highest_wins' && ln.combo_percent != null && (
                          <>
                            {' · '}
                            <span className="text-cyan-300">
                              combo {ln.combo_percent}% — đã lấy mức cao hơn
                            </span>
                          </>
                        )}
                      </span>
                    </div>
                  ))}
                  <div className="grid grid-cols-[1fr,auto] gap-x-3 pt-2 border-t border-slate-700">
                    <span className="text-slate-300 font-semibold">Tổng cộng</span>
                    <span className="text-right text-emerald-300 font-semibold">
                      {formatVnd(bulkResult.grand_total)}
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('contentStudio.labelSourceQuery')}
            </label>
            <textarea
              value={sourceQuery}
              onChange={(e) => setSourceQuery(e.target.value)}
              rows={5}
              placeholder={placeholder}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
            />
          </div>

          <div className="flex gap-2">
            {isSlotRunning ? (
              <button
                type="button"
                onClick={() => actions.cancel(activeSlotKey)}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-white font-semibold text-sm transition-colors"
              >
                <Square className="w-4 h-4" />
                {t('contentStudio.stop', 'Dừng')}
              </button>
            ) : (
              <button
                type="button"
                onClick={handleGenerate}
                disabled={generateDisabled}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 disabled:bg-cyan-700 text-slate-950 font-semibold text-sm transition-colors"
              >
                <Sparkles className="w-4 h-4" />
                {t('contentStudio.generate')}
              </button>
            )}
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              {t('contentStudio.clear')}
            </button>
          </div>
        </div>

        <div className="space-y-3 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div className="flex items-center justify-between">
            <label className="block text-xs uppercase tracking-wide text-slate-400">
              {t('contentStudio.draftLabel')}
            </label>
            {currentId && (
              <span className="text-[10px] text-slate-500 font-mono">
                #{currentId.slice(-6)}
                {wasEdited && ` · ${t('contentStudio.editedSuffix')}`}
              </span>
            )}
          </div>
          <textarea
            value={editableContent}
            onChange={(e) => setEditableContent(e.target.value)}
            rows={18}
            placeholder={t('contentStudio.draftPlaceholder')}
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500 font-mono"
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={handleSave}
              disabled={!currentId || saving}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:bg-emerald-900 disabled:text-emerald-400 text-slate-950 font-semibold text-sm transition-colors"
            >
              {saving ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Save className="w-4 h-4" />
              )}
              {t('contentStudio.save')}
            </button>
            <button
              type="button"
              onClick={handleCopy}
              disabled={!editableContent}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:bg-slate-900 disabled:text-slate-500 text-slate-100 text-sm transition-colors"
            >
              <ClipboardCopy className="w-4 h-4" />
              {t('contentStudio.copy')}
            </button>
          </div>
        </div>
      </div>

      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-slate-200 uppercase tracking-wide">
          {t('contentStudio.recentTitle')}
        </h2>
        {drafts.length === 0 ? (
          <p className="text-sm text-slate-500 italic">
            {t('contentStudio.empty')}
          </p>
        ) : (
          <ul className="divide-y divide-slate-800 bg-slate-900/40 border border-slate-800 rounded-xl">
            {drafts.map((d) => (
              <li key={d.id}>
                <button
                  type="button"
                  onClick={() => handleLoadDraft(d)}
                  className="w-full text-left px-4 py-3 hover:bg-slate-800/40 transition-colors"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/10 border border-cyan-500/30 text-cyan-300 font-semibold whitespace-nowrap">
                        {t(contentTypeLabelKey(d.content_type))}
                      </span>
                      <span className="text-sm text-slate-200 truncate">
                        {d.title || d.source_query.slice(0, 80)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-slate-500 whitespace-nowrap">
                      {d.edited_at && (
                        <span className="text-emerald-400">{t('contentStudio.editedTag')}</span>
                      )}
                      <span>{new Date(d.created_at).toLocaleString('vi-VN')}</span>
                    </div>
                  </div>
                  {d.content_final && d.content_final !== d.content_generated && (
                    <p className="text-xs text-slate-500 mt-1 line-clamp-2">
                      {t('contentStudio.editedPrefix', 'Bản Sales sửa: {excerpt}…')
                        .replace('{excerpt}', d.content_final.slice(0, 120))}
                    </p>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
};

export default ContentStudio;
