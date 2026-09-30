import React, { useCallback, useEffect, useRef, useState } from 'react';
// Sales product lookup page — text-based, no LLM, no pricing.
import { useSearchParams } from 'react-router-dom';
import {
  Search as SearchIcon,
  Loader2,
  RefreshCw,
  Sparkles,
  CheckCircle2,
  XCircle,
} from 'lucide-react';

import { lookupAPI, getErrorMessage } from '../services/api';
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

interface LookupResponse {
  query: string;
  items: ProductRow[];
  elapsed_ms: number;
}

function fmtPrice(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
  // Việt nam đồng — VND doesn't carry decimals, but the data does.
  // Match the format used by the rest of the sales portal.
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString('vi-VN');
}

function fmtStock(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString('vi-VN');
}

export const ProductLookup: React.FC = () => {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const initialQ = params.get('q') ?? '';
  const [query, setQuery] = useState<string>(initialQ);
  const [searching, setSearching] = useState(false);
  const [data, setData] = useState<LookupResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  // AI short-answer state (L.3).
  const [aiAnswer, setAiAnswer] = useState<string | null>(null);
  const [aiBusy, setAiBusy] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiTotalMs, setAiTotalMs] = useState<number>(0);
  const [aiTtftMs, setAiTtftMs] = useState<number | null>(null);
  const [aiWarnings, setAiWarnings] = useState<string[]>([]);
  // In-flight request id so we can drop stale responses.
  const reqIdRef = useRef<number>(0);
  const aiReqIdRef = useRef<number>(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const runSearch = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      const myReq = ++reqIdRef.current;
      setSearching(true);
      setError(null);
      try {
        const res = await lookupAPI.products(trimmed, 5);
        if (myReq !== reqIdRef.current) return; // stale
        setData(res.data as LookupResponse);
      } catch (e) {
        if (myReq !== reqIdRef.current) return;
        setData(null);
        setError(getErrorMessage(e, t('products.errorRetry')));
      } finally {
        if (myReq === reqIdRef.current) setSearching(false);
      }
    },
    [t]
  );

  // Spec L.3: ask the AI for a short summary of the top 3 products.
  // Numbers come only from the Rule Engine / variant seeds, not from
  // the model. Cancelled on re-run via aiReqIdRef.
  const runAI = useCallback(
    async (q: string, top: ProductRow[]) => {
      const myReq = ++aiReqIdRef.current;
      setAiAnswer(null);
      setAiError(null);
      setAiWarnings([]);
      setAiTtftMs(null);
      setAiTotalMs(0);
      if (!q || top.length === 0) return;
      setAiBusy(true);
      try {
        const res = await lookupAPI.aiAnswer({
          query: q,
          product_ids: top.slice(0, 3).map((p) => p.id),
        });
        if (myReq !== aiReqIdRef.current) return;
        const payload = res.data as {
          answer?: string;
          total_ms?: number;
          ttft_ms?: number | null;
          warnings?: string[];
        };
        setAiAnswer(payload.answer ?? '');
        setAiTotalMs(payload.total_ms ?? 0);
        setAiTtftMs(payload.ttft_ms ?? null);
        setAiWarnings(payload.warnings ?? []);
      } catch (e) {
        if (myReq !== aiReqIdRef.current) return;
        setAiError(getErrorMessage(e, t('products.aiError')));
      } finally {
        if (myReq === aiReqIdRef.current) setAiBusy(false);
      }
    },
    [t]
  );

  // Auto-run when the header search redirected with ?q=
  useEffect(() => {
    if (initialQ && !data) {
      void runSearch(initialQ);
    }
    // We deliberately want to fire once on first mount with a query.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Whenever the lookup result changes, kick off an AI answer for the
  // top 3 products. Cancels the in-flight AI call on every re-run via
  // aiReqIdRef.
  useEffect(() => {
    if (data && data.items.length > 0) {
      void runAI(data.query, data.items);
    } else if (data && data.items.length === 0) {
      setAiAnswer(null);
    }
  }, [data, runAI]);

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (!trimmed) return;
    setParams({ q: trimmed }, { replace: true });
    void runSearch(trimmed);
  };

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
          <SearchIcon className="w-3.5 h-3.5" />
          {t('products.lookupBadge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('products.lookupTitle')}</h1>
        <p className="text-sm text-slate-400">{t('products.lookupDescription')}</p>
      </header>

      <form
        onSubmit={onSubmit}
        className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-3"
        aria-label={t('products.searchLabel')}
      >
        <label
          htmlFor="lookup-query"
          className="block text-xs uppercase tracking-wide text-slate-400"
        >
          {t('products.searchLabel')}
        </label>
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            id="lookup-query"
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('products.searchPlaceholder')}
            className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
            autoComplete="off"
            spellCheck={false}
          />
          <button
            type="submit"
            disabled={searching || !query.trim()}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 disabled:bg-cyan-700 disabled:text-slate-300 text-slate-950 font-semibold text-sm transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300"
          >
            {searching ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <SearchIcon className="w-4 h-4" />
            )}
            {searching ? t('products.searching') : t('products.searchButton')}
          </button>
        </div>
      </form>

      {error && (
        <div
          role="alert"
          className="rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 text-sm px-4 py-3 flex items-center justify-between gap-3"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => runSearch(query)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-red-500/20 hover:bg-red-500/30 text-red-200 text-xs font-semibold"
          >
            <RefreshCw className="w-3.5 h-3.5" /> {t('products.errorRetry')}
          </button>
        </div>
      )}

      {!searching && data && data.items.length === 0 && (
        <div
          role="status"
          className="rounded-xl bg-slate-900/40 border border-slate-800 px-5 py-8 text-center space-y-2"
        >
          <XCircle className="w-8 h-8 text-slate-500 mx-auto" />
          <p className="text-slate-200 font-semibold">{t('products.empty')}</p>
          <p className="text-xs text-slate-400">{t('products.emptyHint')}</p>
        </div>
      )}

      {data && data.items.length > 0 && (
        <div className="space-y-3">
          <p className="text-xs text-slate-500">
            {t('products.resultCount', { count: data.items.length })}
            {typeof data.elapsed_ms === 'number' ? ` · ${data.elapsed_ms}ms` : ''}
          </p>
          <ul className="space-y-4">
            {data.items.map((p) => (
              <li
                key={p.id}
                className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-3"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <h2 className="text-base font-semibold text-white">{p.name}</h2>
                    <p className="text-xs text-slate-400">
                      {[p.brand, p.category_id].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  {p.matched_variant_sku && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-[10px] font-semibold">
                      <CheckCircle2 className="w-3 h-3" />
                      {t('products.variantMatch')}: {p.matched_variant_sku}
                    </span>
                  )}
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left">
                    <thead className="text-[10px] uppercase tracking-wide text-slate-400">
                      <tr>
                        <th className="px-2 py-1.5">{t('products.colStorage')}</th>
                        <th className="px-2 py-1.5">{t('products.colColor')}</th>
                        <th className="px-2 py-1.5">{t('products.colRegion')}</th>
                        <th className="px-2 py-1.5 text-right">{t('products.colListPrice')}</th>
                        <th className="px-2 py-1.5 text-right">{t('products.colStock')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800">
                      {p.variants.map((v) => {
                        const isMatch = v.sku === p.matched_variant_sku;
                        return (
                          <tr
                            key={v.sku}
                            className={isMatch ? 'bg-emerald-500/5' : undefined}
                          >
                            <td className="px-2 py-1.5 text-slate-100">
                              {v.storage ?? '—'}
                            </td>
                            <td className="px-2 py-1.5 text-slate-100">
                              {v.color ?? '—'}
                            </td>
                            <td className="px-2 py-1.5 text-slate-100">
                              {v.region ?? '—'}
                            </td>
                            <td className="px-2 py-1.5 text-right text-slate-100">
                              {fmtPrice(v.list_price)}
                            </td>
                            <td className="px-2 py-1.5 text-right text-slate-100">
                              {fmtStock(v.stock_qty)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <p className="text-xs text-slate-400">
                  {p.warranty_months
                    ? t('products.warrantyMonths', { months: p.warranty_months })
                    : t('products.warrantyNA')}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}

      {data && data.items.length > 0 && (
        <section
          className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-3"
          aria-label={t('products.aiTitle')}
        >
          <div className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-cyan-300" />
            <h2 className="text-sm font-semibold text-slate-200">{t('products.aiTitle')}</h2>
          </div>
          {aiBusy && (
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
              {aiError ?? t('products.aiRunning')}
            </div>
          )}
          {aiError && !aiBusy && (
            <div role="alert" className="text-xs text-rose-300">{aiError}</div>
          )}
          {aiAnswer && !aiBusy && (
            <>
              <p className="text-sm text-slate-100 leading-relaxed whitespace-pre-line">
                {aiAnswer}
              </p>
              <p className="text-[10px] text-slate-500 italic">
                {t('products.aiMeta', {
                  ms: String(aiTotalMs),
                  ttft: aiTtftMs != null ? String(aiTtftMs) : '—',
                })}
              </p>
              {aiWarnings.length > 0 && (
                <p className="text-[10px] text-amber-400/80">
                  {t('products.aiWarnings', { n: String(aiWarnings.length) })}
                </p>
              )}
            </>
          )}
          <p className="text-[10px] text-slate-500 italic">{t('products.aiDisclaimer')}</p>
        </section>
      )}
    </div>
  );
};

export default ProductLookup;
