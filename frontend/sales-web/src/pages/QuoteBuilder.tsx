import React, { useCallback, useState } from 'react';
// Sales bulk-order quote builder.
//
// Workflow:
//   1. Sales types the product + qty.
//   2. Page calls POST /sales-tools/quote/compute which uses the
//      same PolicyService.get_active_policy Rule Engine as the
//      /assistant flow.
//   3. The page renders a row-only quote table; the AI copy button is
//      wired but disabled until the table is computed (the actual
//      LLM call would go through the existing /assistant/ask queue
//      so the 2-call budget stays in one place).
import {
  Calculator,
  ClipboardCopy,
  FileText,
  Loader2,
  RefreshCw,
  Sparkles,
  XCircle,
} from 'lucide-react';

import { quoteAPI, getErrorMessage } from '../services/api';
import { useTranslation } from '../context/I18nContext';

interface VariantRow {
  sku: string;
  storage: string | null;
  color: string | null;
  region: string | null;
  list_price: number | null;
  stock_qty: number | null;
}

interface ProductRow {
  id: string;
  name: string;
  brand: string | null;
  category_id: string | null;
  model_family: string | null;
  variants: VariantRow[];
  list_price: number | null;
  matched_variant_sku: string | null;
  warranty_months: number | null;
}

interface QuoteResponse {
  query: string;
  product: ProductRow;
  variant: VariantRow;
  qty: number;
  unit_price_before_discount: number;
  discount_percent: number;
  unit_price_after_discount: number;
  total_price: number;
  selected_tier: { min_qty: number; max_qty?: number; percent: number } | null;
  discount_policy_id: string | null;
  discount_policy_title: string | null;
  snapshot_version: number;
  elapsed_ms: number;
}

function fmtVnd(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—';
  const v = Number(n);
  if (!Number.isFinite(v)) return '—';
  return v.toLocaleString('vi-VN');
}

function tierLabel(
  t: { min_qty: number; max_qty?: number; percent: number } | null,
  fallback: string
): string {
  if (!t) return fallback;
  const lo = t.min_qty;
  const hi = t.max_qty;
  return hi ? `${lo}–${hi}` : `${lo}+`;
}

export const QuoteBuilder: React.FC = () => {
  const { t } = useTranslation();
  const [query, setQuery] = useState<string>('');
  const [qtyInput, setQtyInput] = useState<string>('30');
  const [qtyError, setQtyError] = useState<string | null>(null);
  const [computing, setComputing] = useState(false);
  const [result, setResult] = useState<QuoteResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // AI draft of the quote copy (Q.3).
  const [aiContent, setAiContent] = useState<string | null>(null);
  const [aiIntro, setAiIntro] = useState<string | null>(null);
  const [aiOutro, setAiOutro] = useState<string | null>(null);
  const [aiBody, setAiBody] = useState<string | null>(null);
  const [aiFallback, setAiFallback] = useState<boolean>(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiWarnings, setAiWarnings] = useState<string[]>([]);
  const [aiTotalMs, setAiTotalMs] = useState<number>(0);
  const [aiTtftMs, setAiTtftMs] = useState<number | null>(null);

  const validateQty = (raw: string): number | null => {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    if (!/^\d+$/.test(trimmed)) return null;
    const n = parseInt(trimmed, 10);
    if (!Number.isFinite(n) || n < 1) return null;
    return n;
  };

  const onCompute = useCallback(async () => {
    const q = query.trim();
    const n = validateQty(qtyInput);
    if (!q) {
      setError(t('products.searchPlaceholder')); // reuse: query required
      return;
    }
    if (n === null) {
      setQtyError(t('orders.qtyInvalid'));
      return;
    }
    setQtyError(null);
    setError(null);
    setResult(null);
    setAiContent(null);
    setAiIntro(null);
    setAiOutro(null);
    setAiBody(null);
    setAiFallback(false);
    setAiError(null);
    setAiWarnings([]);
    setComputing(true);
    try {
      const res = await quoteAPI.compute({ query: q, qty: n });
      setResult(res.data as QuoteResponse);
    } catch (e: unknown) {
      const code =
        typeof e === 'object' && e !== null && 'response' in e
          ? (e as { response?: { data?: { error?: { detail?: unknown } } } })
              .response?.data?.error?.detail
          : null;
      // surface 409 ambiguous-variant by resetting to product picker
      setError(getErrorMessage(e, t('orders.noMatch')));
      // log detail for debugging in dev only
      if (import.meta.env.DEV && code) {
        // eslint-disable-next-line no-console
        console.warn('[quote] ambiguous variant detail:', code);
      }
    } finally {
      setComputing(false);
    }
  }, [query, qtyInput, t]);

  const onCopy = async () => {
    if (!result) return;
    const lines: string[] = [];
    lines.push(`Sản phẩm: ${result.product.name}`);
    if (result.variant.storage || result.variant.color || result.variant.region) {
      const parts = [
        result.variant.storage,
        result.variant.color,
        result.variant.region,
      ].filter(Boolean);
      lines.push(`Biến thể: ${parts.join(' · ')} (SKU ${result.variant.sku})`);
    }
    lines.push(`Số lượng: ${result.qty.toLocaleString('vi-VN')}`);
    lines.push(`Đơn giá niêm yết: ${fmtVnd(result.unit_price_before_discount)} đ`);
    if (result.selected_tier) {
      lines.push(
        `Bậc chiết khấu: ${tierLabel(result.selected_tier, '—')} (-${result.discount_percent}%)`
      );
    } else {
      lines.push(`Chiết khấu: ${result.discount_percent}%`);
    }
    lines.push(`Đơn giá sau giảm: ${fmtVnd(result.unit_price_after_discount)} đ`);
    lines.push(`Thành tiền: ${fmtVnd(result.total_price)} đ`);
    if (result.discount_policy_title) {
      lines.push(`Chính sách: ${result.discount_policy_title}`);
    }
    const warranty = result.product.warranty_months;
    if (warranty) {
      lines.push(`Bảo hành: ${warranty} tháng`);
    }
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setToast(t('orders.copiedToast'));
    } catch {
      setToast(t('orders.copiedToast'));
    }
  };

  React.useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), 2200);
    return () => clearTimeout(id);
  }, [toast]);

  // Spec Q.3: AI drafts the quote copy using only the Rule Engine
  // numbers the user is already looking at. Click handler is wired to
  // the (previously-disabled) "Draft AI copy" button below the table.
  interface AiPayload {
  content?: string;
  intro?: string;
  outro?: string;
  body?: string;
  ai_fallback?: boolean;
  total_ms?: number;
  ttft_ms?: number | null;
  warnings?: string[];
}

  const onDraftAI = useCallback(async () => {
    if (!result) return;
    setAiBusy(true);
    setAiError(null);
    setAiWarnings([]);
    setAiTotalMs(0);
    setAiTtftMs(null);
    try {
      const res = await quoteAPI.aiAnswer({
        query,
        qty: result.qty,
        variant_sku: result.variant.sku,
        product_id: result.product.id,
        unit_price_before_discount: result.unit_price_before_discount,
        discount_percent: result.discount_percent,
        unit_price_after_discount: result.unit_price_after_discount,
        total_price: result.total_price,
        selected_tier: result.selected_tier,
        discount_policy_title: result.discount_policy_title,
        warranty_months: result.product.warranty_months,
      });
      const payload = res.data as AiPayload;
      setAiContent(payload.content ?? '');
      setAiBody(payload.body ?? null);
      setAiIntro(payload.intro ?? null);
      setAiOutro(payload.outro ?? null);
      setAiFallback(Boolean(payload.ai_fallback));
      setAiTotalMs(payload.total_ms ?? 0);
      setAiTtftMs(payload.ttft_ms ?? null);
      setAiWarnings(payload.warnings ?? []);
    } catch (e) {
      setAiError(getErrorMessage(e, t('orders.aiError')));
    } finally {
      setAiBusy(false);
    }
  }, [query, result, t]);

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-semibold">
          <Calculator className="w-3.5 h-3.5" />
          {t('orders.quoteBadge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('orders.quoteTitle')}</h1>
        <p className="text-sm text-slate-400">{t('orders.quoteDescription')}</p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void onCompute();
        }}
        className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-3"
      >
        <div className="grid grid-cols-1 md:grid-cols-[1fr,180px] gap-3">
          <div className="space-y-1.5">
            <label
              htmlFor="quote-query"
              className="block text-xs uppercase tracking-wide text-slate-400"
            >
              {t('orders.searchLabel')}
            </label>
            <input
              id="quote-query"
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('orders.searchPlaceholder')}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
              autoComplete="off"
              spellCheck={false}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="quote-qty"
              className="block text-xs uppercase tracking-wide text-slate-400"
            >
              {t('orders.qtyLabel')}
            </label>
            <input
              id="quote-qty"
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              value={qtyInput}
              onChange={(e) => {
                setQtyInput(e.target.value);
                setQtyError(null);
              }}
              placeholder={t('orders.qtyPlaceholder')}
              className={`w-full bg-slate-950 border rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none ${
                qtyError
                  ? 'border-rose-500 focus:border-rose-400'
                  : 'border-slate-700 focus:border-emerald-500'
              }`}
            />
            {qtyError && (
              <p role="alert" className="text-[11px] text-rose-300">
                {qtyError}
              </p>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={computing || !query.trim()}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:bg-emerald-700 disabled:text-slate-300 text-slate-950 font-semibold text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
          >
            {computing ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Calculator className="w-4 h-4" />
            )}
            {computing ? t('orders.computing') : t('orders.computeButton')}
          </button>
          <button
            type="button"
            onClick={() => {
              setQuery('');
              setQtyInput('30');
              setQtyError(null);
              setResult(null);
              setError(null);
            }}
            className="inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm"
          >
            <RefreshCw className="w-4 h-4" />
            {t('contentStudio.clear')}
          </button>
        </div>
      </form>

      {toast && (
        <div
          role="status"
          className="rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-sm px-4 py-2"
        >
          {toast}
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 text-sm px-4 py-3"
        >
          {error}
        </div>
      )}

      {result && (
        <section
          className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-4"
          aria-label={t('orders.tableTitle')}
        >
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2">
              <FileText className="w-4 h-4 text-emerald-300" />
              <h2 className="text-sm font-semibold text-slate-200">
                {t('orders.tableTitle')}
              </h2>
            </div>
            <p className="text-[10px] text-slate-500">{result.elapsed_ms}ms</p>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="px-2 py-2">{t('orders.colProduct')}</th>
                  <th className="px-2 py-2">{t('orders.colVariant')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colQty')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colUnitBefore')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colTier')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colDiscount')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colUnitAfter')}</th>
                  <th className="px-2 py-2 text-right">{t('orders.colTotal')}</th>
                  <th className="px-2 py-2">{t('orders.colWarranty')}</th>
                </tr>
              </thead>
              <tbody>
                <tr className="border-t border-slate-800">
                  <td className="px-2 py-2 text-slate-100 align-top">
                    <div className="font-semibold">{result.product.name}</div>
                    <div className="text-[10px] text-slate-500">
                      {result.product.brand}
                      {result.product.model_family ? ` · ${result.product.model_family}` : ''}
                    </div>
                  </td>
                  <td className="px-2 py-2 text-slate-100 align-top">
                    {result.variant.storage ?? '—'}
                    {result.variant.color ? ` · ${result.variant.color}` : ''}
                    {result.variant.region ? ` · ${result.variant.region}` : ''}
                    <div className="text-[10px] text-slate-500 font-mono">
                      {result.variant.sku}
                    </div>
                  </td>
                  <td className="px-2 py-2 text-right text-slate-100">
                    {result.qty.toLocaleString('vi-VN')}
                  </td>
                  <td className="px-2 py-2 text-right text-slate-100">
                    {fmtVnd(result.unit_price_before_discount)}
                  </td>
                  <td className="px-2 py-2 text-right text-slate-100">
                    {tierLabel(result.selected_tier, '—')}
                  </td>
                  <td className="px-2 py-2 text-right text-slate-100">
                    {result.discount_percent}%
                  </td>
                  <td className="px-2 py-2 text-right text-slate-100">
                    {fmtVnd(result.unit_price_after_discount)}
                  </td>
                  <td className="px-2 py-2 text-right text-emerald-300 font-semibold">
                    {fmtVnd(result.total_price)}
                  </td>
                  <td className="px-2 py-2 text-slate-100">
                    {result.product.warranty_months
                      ? t('orders.warrantyMonths', {
                          months: result.product.warranty_months,
                        })
                      : t('orders.warrantyNA')}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
            <span>
              {result.discount_policy_title ?? '—'}
              {result.snapshot_version
                ? ` · ${t('orders.policySnapshot', { version: result.snapshot_version })}`
                : ''}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void onDraftAI()}
                disabled={aiBusy || !result}
                title={aiBusy ? t('orders.aiBusy') : t('orders.aiButton')}
                className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-100 text-xs font-semibold disabled:opacity-50 disabled:cursor-not-allowed focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
              >
                {aiBusy ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Sparkles className="w-3.5 h-3.5" />
                )}
                {aiBusy ? t('orders.aiBusy') : t('orders.aiButton')}
              </button>
              <button
                type="button"
                onClick={() => void onCopy()}
                className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-100 text-xs font-semibold focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
              >
                <ClipboardCopy className="w-3.5 h-3.5" />
                {t('orders.copyButton')}
              </button>
            </div>
          </div>

          {aiContent && (
            <div
              className="bg-slate-950/60 border border-slate-800 rounded-lg p-3 space-y-2"
              aria-label={t('orders.aiSection')}
            >
              <div className="flex items-center gap-2 text-xs text-slate-300">
                <Sparkles className="w-3.5 h-3.5 text-emerald-300" />
                <span className="font-semibold">{t('orders.aiSection')}</span>
                <span className="text-slate-500 ml-auto">
                  {t('orders.aiMeta', {
                    ms: String(aiTotalMs),
                    ttft: aiTtftMs != null ? String(aiTtftMs) : '—',
                  })}
                </span>
              </div>
              <p className="text-sm text-slate-100 whitespace-pre-line leading-relaxed">
                {aiContent}
              </p>
              {aiFallback && (
                <p className="text-[10px] text-slate-500">
                  {t('orders.aiFallbackNote')}
                </p>
              )}
              {aiWarnings.length > 0 && (
                <ul className="text-[10px] text-amber-400/80 list-disc pl-4 space-y-0.5">
                  {aiWarnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
              {aiError && (
                <p role="alert" className="text-xs text-rose-300">{aiError}</p>
              )}
            </div>
          )}

          <p className="text-[10px] text-slate-500 italic">
            <XCircle className="w-3 h-3 inline-block align-text-bottom mr-1 text-slate-600" />
            {t('orders.aiDisclaimer')}
          </p>
        </section>
      )}
    </div>
  );
};

export default QuoteBuilder;
