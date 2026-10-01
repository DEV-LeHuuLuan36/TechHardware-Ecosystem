import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
// Sales product lookup page — text-based, no LLM, no pricing.
import { useSearchParams } from 'react-router-dom';
import {
  Search as SearchIcon,
  Loader2,
  RefreshCw,
  Sparkles,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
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
  did_you_mean: string | null;
}

interface CapacityGroup {
  capacity: string;
  variants: VariantRow[];
  total: number | null;
  matched: boolean;
}

const PAGE_SIZE = 20;
const MIN_CHARS = 2;
const DEBOUNCE_MS = 300;

function fmtPrice(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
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

function groupByCapacity(
  variants: VariantRow[],
  matchedSku: string | null,
): CapacityGroup[] {
  const groups = new Map<string, VariantRow[]>();
  for (const v of variants) {
    const key = v.storage || '—';
    const arr = groups.get(key) ?? [];
    arr.push(v);
    groups.set(key, arr);
  }
  const out: CapacityGroup[] = [];
  for (const [capacity, rows] of groups) {
    const totalKnown = rows.every((r) => r.stock_qty !== null && r.stock_qty !== undefined);
    const sum = totalKnown
      ? rows.reduce((acc, r) => acc + (r.stock_qty ?? 0), 0)
      : null;
    out.push({
      capacity,
      variants: rows,
      total: sum,
      matched: rows.some((r) => r.sku === matchedSku),
    });
  }
  out.sort((a, b) => {
    const na = parseCapacity(a.capacity);
    const nb = parseCapacity(b.capacity);
    return na - nb;
  });
  return out;
}

function parseCapacity(token: string): number {
  if (!token) return 0;
  const m = /(\d+)\s*(TB|GB)/i.exec(token);
  if (!m) return 0;
  const n = parseInt(m[1], 10);
  return m[2].toUpperCase() === 'TB' ? n * 1024 : n;
}

function stockBadge(qty: number | null | undefined): { label: string; tone: string } {
  if (qty === null || qty === undefined) {
    return { label: 'Chưa có số liệu', tone: 'bg-slate-700/40 text-slate-300 border-slate-600/40' };
  }
  if (qty <= 0) {
    return { label: 'Hết hàng', tone: 'bg-rose-500/15 text-rose-300 border-rose-500/30' };
  }
  return {
    label: `Còn ${qty.toLocaleString('vi-VN')}`,
    tone: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  };
}

export const ProductLookup: React.FC = () => {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const initialQ = params.get('q') ?? '';
  const [query, setQuery] = useState<string>(initialQ);
  const [submittedQuery, setSubmittedQuery] = useState<string>(initialQ);
  const [searching, setSearching] = useState(false);
  const [data, setData] = useState<LookupResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [didYouMean, setDidYouMean] = useState<string | null>(null);
  // Pagination — show top N, expand by PAGE_SIZE on click.
  const [showCount, setShowCount] = useState<number>(PAGE_SIZE);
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
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const runSearch = useCallback(
    async (text: string, opts: { showAi: boolean }) => {
      const trimmed = text.trim();
      if (trimmed.length < MIN_CHARS) {
        setData(null);
        setError(null);
        setDidYouMean(null);
        setAiAnswer(null);
        setAiBusy(false);
        return;
      }
      const myReq = ++reqIdRef.current;
      setSearching(true);
      setError(null);
      try {
        const res = await lookupAPI.products(trimmed, PAGE_SIZE);
        if (myReq !== reqIdRef.current) return; // stale
        const payload = res.data as LookupResponse;
        setData(payload);
        setDidYouMean(payload.did_you_mean ?? null);
        setShowCount(PAGE_SIZE);
        if (opts.showAi) {
          void runAI(trimmed, payload.items);
        }
      } catch (e) {
        if (myReq !== reqIdRef.current) return;
        setData(null);
        setError(getErrorMessage(e, t('products.errorRetry')));
      } finally {
        if (myReq === reqIdRef.current) setSearching(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [t],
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
    [t],
  );

  // Auto-run once on mount if header redirected with ?q=.
  useEffect(() => {
    if (initialQ && initialQ.length >= MIN_CHARS) {
      void runSearch(initialQ, { showAi: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Debounced live search while typing — but NEVER trigger the AI
  // route during typing. The user must press Enter / hit the button
  // to call the AI summary endpoint.
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    const trimmed = query.trim();
    if (trimmed === submittedQuery.trim()) {
      return;
    }
    if (trimmed.length < MIN_CHARS) {
      setData(null);
      setError(null);
      setDidYouMean(null);
      setAiAnswer(null);
      setAiBusy(false);
      return;
    }
    debounceRef.current = setTimeout(() => {
      void runSearch(trimmed, { showAi: false });
    }, DEBOUNCE_MS);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (!trimmed) return;
    setSubmittedQuery(trimmed);
    setParams({ q: trimmed }, { replace: true });
    if (debounceRef.current) clearTimeout(debounceRef.current);
    void runSearch(trimmed, { showAi: true });
  };

  const onPickSuggestion = (suggestion: string) => {
    setQuery(suggestion);
    setSubmittedQuery(suggestion);
    setParams({ q: suggestion }, { replace: true });
    void runSearch(suggestion, { showAi: true });
  };

  const visibleItems = useMemo(() => {
    if (!data) return [];
    return data.items.slice(0, showCount);
  }, [data, showCount]);

  const hasMore = data ? data.items.length > showCount : false;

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
            onClick={() => runSearch(query, { showAi: true })}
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
          {didYouMean && (
            <button
              type="button"
              onClick={() => onPickSuggestion(didYouMean)}
              className="mt-3 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs font-semibold hover:bg-amber-500/20"
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              {t('products.didYouMean', { suggestion: didYouMean })}
            </button>
          )}
        </div>
      )}

      {data && data.items.length > 0 && (
        <div className="space-y-3">
          <p className="text-xs text-slate-500">
            {t('products.resultCount', { count: data.items.length })}
            {typeof data.elapsed_ms === 'number' ? ` · ${data.elapsed_ms}ms` : ''}
          </p>
          <ul className="space-y-4">
            {visibleItems.map((p) => {
              const groups = groupByCapacity(p.variants, p.matched_variant_sku);
              const totalAll = (() => {
                const known = p.variants.filter((v) => v.stock_qty !== null && v.stock_qty !== undefined);
                if (known.length !== p.variants.length) return null;
                return known.reduce((acc, v) => acc + (v.stock_qty ?? 0), 0);
              })();
              return (
                <li
                  key={p.id}
                  className="bg-slate-900/40 border border-slate-800 rounded-xl p-5 space-y-3"
                >
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <div>
                      <h2 className="text-base font-semibold text-white">{p.name}</h2>
                      <p className="text-xs text-slate-400">
                        {[p.brand, p.category_id].filter(Boolean).join(' · ')}
                        {totalAll !== null
                          ? ` · ${t('products.totalStock', { qty: totalAll.toLocaleString('vi-VN') })}`
                          : ''}
                      </p>
                    </div>
                    {p.warranty_months ? (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-300 text-[10px] font-semibold">
                        {t('products.warrantyMonths', { months: p.warranty_months })}
                      </span>
                    ) : null}
                  </div>

                  <div className="space-y-2">
                    {groups.map((g) => (
                      <CapacityGroupRow
                        key={g.capacity + g.variants[0]?.sku}
                        group={g}
                      />
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
          {hasMore && (
            <div className="flex justify-center">
              <button
                type="button"
                onClick={() => setShowCount((n) => n + PAGE_SIZE)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-sm font-semibold border border-slate-700"
              >
                <ChevronDown className="w-4 h-4" />
                {t('products.showMore')}
              </button>
            </div>
          )}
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
              {t('products.aiRunning')}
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

interface CapacityGroupRowProps {
  group: CapacityGroup;
}

const CapacityGroupRow: React.FC<CapacityGroupRowProps> = ({ group }) => {
  const { t } = useTranslation();
  const [open, setOpen] = useState<boolean>(group.matched);
  const badge = stockBadge(group.total);
  return (
    <div
      className={`rounded-lg border ${
        group.matched
          ? 'border-cyan-500/40 bg-cyan-500/5'
          : 'border-slate-800 bg-slate-950/40'
      }`}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between gap-2 px-3 py-2 text-left"
      >
        <div className="flex items-center gap-2">
          {open ? (
            <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
          ) : (
            <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
          )}
          <span className="text-sm font-semibold text-slate-100">{group.capacity}</span>
          {group.matched && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-[10px] font-semibold">
              <CheckCircle2 className="w-3 h-3" />
              {t('products.variantMatch')}
            </span>
          )}
        </div>
        <span
          className={`text-[10px] px-2 py-0.5 rounded-full border font-semibold ${badge.tone}`}
        >
          {badge.label}
        </span>
      </button>
      {open && (
        <div className="overflow-x-auto border-t border-slate-800">
          <table className="w-full text-xs text-left">
            <thead className="text-[10px] uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-1.5">{t('products.colColor')}</th>
                <th className="px-3 py-1.5">{t('products.colRegion')}</th>
                <th className="px-3 py-1.5 text-right">{t('products.colListPrice')}</th>
                <th className="px-3 py-1.5 text-right">{t('products.colStock')}</th>
                <th className="px-3 py-1.5">{t('products.colSku')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {group.variants.map((v) => (
                  <tr key={v.sku}>
                    <td className="px-3 py-1.5 text-slate-100">{v.color ?? '—'}</td>
                    <td className="px-3 py-1.5 text-slate-100">{v.region ?? '—'}</td>
                    <td className="px-3 py-1.5 text-right text-slate-100">{fmtPrice(v.list_price)}</td>
                    <td className="px-3 py-1.5 text-right text-slate-100">{fmtStock(v.stock_qty)}</td>
                    <td className="px-3 py-1.5 text-slate-300 font-mono text-[10px]">{v.sku}</td>
                  </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

export default ProductLookup;
