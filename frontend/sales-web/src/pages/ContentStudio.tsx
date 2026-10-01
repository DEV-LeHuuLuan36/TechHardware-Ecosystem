                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  
import React, { useEffect, useState } from 'react';
import {
  Calculator,
  ClipboardCopy,
  Loader2,
  Save,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { contentAPI, quoteAPI, getErrorMessage } from '../services/api';
import { useTranslation } from '../context/I18nContext';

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

interface QuoteFigures {
  unit_price_before_discount: number;
  discount_percent: number;
  unit_price_after_discount: number;
  total_price: number;
  qty: number;
  selected_tier: { min_qty: number; max_qty?: number; percent: number } | null;
  discount_policy_title: string | null;
  warranty_months: number | null;
}

const CONTENT_TYPE_LABEL_KEY: Record<ContentType, string> = {
  customer_reply: 'contentStudio.typeCustomerReply',
  quote_email: 'contentStudio.typeQuoteEmail',
  cskh_script: 'contentStudio.typeCskhScript',
};

/** Map unknown / legacy content_type values to a safe label key. */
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

export const ContentStudio: React.FC = () => {
  const { t } = useTranslation();
  const [contentType, setContentType] = useState<ContentType>('customer_reply');
  const [tone, setTone] = useState<Tone>('friendly');
  const [sourceQuery, setSourceQuery] = useState('');
  const [editableContent, setEditableContent] = useState('');
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [generatedSnapshot, setGeneratedSnapshot] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftItem[]>([]);

  // T43-S0 §3 — quote_email uses Rule Engine numbers. Sales enters a
  // product query + qty, clicks "Compute", and the figures are
  // captured here. They are then sent to /content/consult along with
  // the source_query so the backend composes the body deterministically.
  const [quoteProductQuery, setQuoteProductQuery] = useState('');
  const [quoteQtyInput, setQuoteQtyInput] = useState<string>('30');
  const [quoteQtyError, setQuoteQtyError] = useState<string | null>(null);
  const [quoteComputing, setQuoteComputing] = useState(false);
  const [quoteFigures, setQuoteFigures] = useState<QuoteFigures | null>(null);

  useEffect(() => {
    void loadDrafts();
  }, []);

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

  async function handleGenerate() {
    const query = sourceQuery.trim();
    if (!query || query.length < 5) {
      setError(t('contentStudio.minQuery'));
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const payload: Parameters<typeof contentAPI.consult>[0] = {
        content_type: contentType,
        source_query: query,
        tone,
      };
      if (contentType === 'quote_email') {
        if (!quoteFigures) {
          setLoading(false);
          setError(t('contentStudio.quoteNeedCompute'));
          return;
        }
        payload.quote_unit_price_before_discount = quoteFigures.unit_price_before_discount;
        payload.quote_discount_percent = quoteFigures.discount_percent;
        payload.quote_unit_price_after_discount = quoteFigures.unit_price_after_discount;
        payload.quote_total_price = quoteFigures.total_price;
        payload.quote_qty = quoteFigures.qty;
        payload.quote_selected_tier = quoteFigures.selected_tier ?? undefined;
        payload.quote_discount_policy_title = quoteFigures.discount_policy_title ?? undefined;
        payload.quote_warranty_months = quoteFigures.warranty_months ?? undefined;
      }
      const res = await contentAPI.consult(payload);
      const data = res.data;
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
      setError(getErrorMessage(e, t('contentStudio.errorGenerate')));
    } finally {
      setLoading(false);
    }
  }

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
    setQuoteFigures(null);
    setQuoteQtyError(null);
  }

  function handleContentTypeChange(next: ContentType) {
    setContentType(next);
    setQuoteFigures(null);
    setQuoteQtyError(null);
  }

  function handleLoadDraft(d: DraftItem) {
    setCurrentId(d.id);
    setContentType(d.content_type);
    setGeneratedSnapshot(d.content_generated);
    setEditableContent(d.content_final || d.content_generated);
    setSourceQuery(d.source_query);
    if (d.quote_figures) {
      const f = d.quote_figures as Partial<QuoteFigures>;
      setQuoteFigures({
        unit_price_before_discount: Number(f.unit_price_before_discount ?? 0),
        discount_percent: Number(f.discount_percent ?? 0),
        unit_price_after_discount: Number(f.unit_price_after_discount ?? 0),
        total_price: Number(f.total_price ?? 0),
        qty: Number(f.qty ?? 0),
        selected_tier: (f.selected_tier as QuoteFigures['selected_tier']) ?? null,
        discount_policy_title: (f.discount_policy_title as string | null) ?? null,
        warranty_months: (f.warranty_months as number | null) ?? null,
      });
    } else {
      setQuoteFigures(null);
    }
    setToast(t('contentStudio.toastLoaded'));
  }

  async function handleComputeQuote() {
    const q = quoteProductQuery.trim();
    const trimmedQty = quoteQtyInput.trim();
    if (!q) {
      setQuoteQtyError(t('contentStudio.quoteNeedQuery'));
      return;
    }
    if (!/^\d+$/.test(trimmedQty)) {
      setQuoteQtyError(t('contentStudio.quoteQtyInvalid'));
      return;
    }
    const qtyNum = parseInt(trimmedQty, 10);
    if (!Number.isFinite(qtyNum) || qtyNum < 1) {
      setQuoteQtyError(t('contentStudio.quoteQtyInvalid'));
      return;
    }
    setQuoteQtyError(null);
    setError(null);
    setQuoteComputing(true);
    try {
      const res = await quoteAPI.compute({ query: q, qty: qtyNum });
      const data = res.data as {
        unit_price_before_discount: number;
        discount_percent: number;
        unit_price_after_discount: number;
        total_price: number;
        qty: number;
        selected_tier: QuoteFigures['selected_tier'];
        discount_policy_title: string | null;
        product: { warranty_months?: number | null };
      };
      setQuoteFigures({
        unit_price_before_discount: Number(data.unit_price_before_discount ?? 0),
        discount_percent: Number(data.discount_percent ?? 0),
        unit_price_after_discount: Number(data.unit_price_after_discount ?? 0),
        total_price: Number(data.total_price ?? 0),
        qty: Number(data.qty ?? qtyNum),
        selected_tier: data.selected_tier ?? null,
        discount_policy_title: data.discount_policy_title ?? null,
        warranty_months: data.product?.warranty_months ?? null,
      });
      if (!sourceQuery.trim()) {
        setSourceQuery(`Báo giá ${q} × ${qtyNum}`);
      }
      setToast(t('contentStudio.quoteToastComputed'));
    } catch (e) {
      setQuoteFigures(null);
      setError(getErrorMessage(e, t('contentStudio.errorGenerate')));
    } finally {
      setQuoteComputing(false);
    }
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

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6 flex-1 flex flex-col min-h-0">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          {t('contentStudio.badge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('contentStudio.title')}</h1>
        <p className="text-sm text-slate-400">
          {t('contentStudio.subtitle')}
        </p>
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
        {/* ===== LEFT: input form ===== */}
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
              <div className="grid grid-cols-1 md:grid-cols-[1fr,120px,auto] gap-2 items-end">
                <div>
                  <label className="block text-[10px] uppercase tracking-wide text-slate-400 mb-1">
                    {t('contentStudio.quoteProductLabel')}
                  </label>
                  <input
                    type="text"
                    value={quoteProductQuery}
                    onChange={(e) => setQuoteProductQuery(e.target.value)}
                    placeholder={t('contentStudio.quoteProductPlaceholder')}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                    autoComplete="off"
                    spellCheck={false}
                  />
                </div>
                <div>
                  <label className="block text-[10px] uppercase tracking-wide text-slate-400 mb-1">
                    {t('contentStudio.quoteQtyLabel')}
                  </label>
                  <input
                    type="number"
                    inputMode="numeric"
                    min={1}
                    step={1}
                    value={quoteQtyInput}
                    onChange={(e) => {
                      setQuoteQtyInput(e.target.value);
                      setQuoteQtyError(null);
                    }}
                    className={`w-full bg-slate-950 border rounded-lg px-3 py-1.5 text-sm text-slate-100 focus:outline-none ${
                      quoteQtyError
                        ? 'border-rose-500 focus:border-rose-400'
                        : 'border-slate-700 focus:border-emerald-500'
                    }`}
                  />
                </div>
                <button
                  type="button"
                  onClick={handleComputeQuote}
                  disabled={quoteComputing}
                  className="inline-flex items-center justify-center gap-2 px-3 py-1.5 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:bg-emerald-700 text-slate-950 font-semibold text-sm transition-colors"
                >
                  {quoteComputing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Calculator className="w-3.5 h-3.5" />
                  )}
                  {t('contentStudio.quoteCompute')}
                </button>
              </div>
              {quoteQtyError && (
                <p role="alert" className="text-[11px] text-rose-300">
                  {quoteQtyError}
                </p>
              )}
              {quoteFigures && (
                <div className="grid grid-cols-2 gap-1.5 text-[11px] text-slate-300 font-mono">
                  <span className="text-slate-500">{t('contentStudio.quoteFigListPrice')}</span>
                  <span>{quoteFigures.unit_price_before_discount.toLocaleString('vi-VN')}đ</span>
                  <span className="text-slate-500">{t('contentStudio.quoteFigDiscount')}</span>
                  <span>{quoteFigures.discount_percent}%</span>
                  <span className="text-slate-500">{t('contentStudio.quoteFigUnitAfter')}</span>
                  <span>{quoteFigures.unit_price_after_discount.toLocaleString('vi-VN')}đ</span>
                  <span className="text-slate-500">{t('contentStudio.quoteFigTotal')}</span>
                  <span className="text-emerald-300 font-semibold">
                    {quoteFigures.total_price.toLocaleString('vi-VN')}đ
                  </span>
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
            <button
              type="button"
              onClick={handleGenerate}
              disabled={loading}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 disabled:bg-cyan-700 text-slate-950 font-semibold text-sm transition-colors"
            >
              {loading ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  {t('contentStudio.generating')}
                </>
              ) : (
                <>
                  <Sparkles className="w-4 h-4" />
                  {t('contentStudio.generate')}
                </>
              )}
            </button>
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

        {/* ===== RIGHT: editable result ===== */}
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

      {/* ===== Drafts list ===== */}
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
