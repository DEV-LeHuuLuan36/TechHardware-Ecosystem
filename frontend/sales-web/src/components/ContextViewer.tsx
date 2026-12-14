                                                                                                                                       
import React, { useEffect, useState } from 'react';
import { Eye, X, Loader2, AlertCircle, FileText, Package, Scale, Zap } from 'lucide-react';
import { contextAPI, getErrorMessage } from '../services/api';
import type { ContextBuildData, ContextSegmentMeta } from '../types';
import { useTranslation } from '../context/I18nContext';

function formatTokens(n: number): string {
  return new Intl.NumberFormat('vi-VN').format(n);
}

function formatMs(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString('vi-VN', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
  });
}

interface SegmentStyle {
  badge: string;
  label: string;
  icon: React.ReactNode;
}

interface ContextViewerProps {
  messageId: string;
  onClose: () => void;
}

export const ContextViewer: React.FC<ContextViewerProps> = ({ messageId, onClose }) => {
  const { t } = useTranslation();
  const [data, setData] = useState<ContextBuildData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'segments' | 'raw'>('segments');

  const SEGMENT_STYLE: Record<string, SegmentStyle> = {
    doc: {
      badge: 'bg-blue-500/15 text-blue-300 border-blue-500/40',
      label: t('contextViewer.segmentLabelDoc'),
      icon: <FileText className="w-3 h-3" />,
    },
    product: {
      badge: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
      label: t('contextViewer.segmentLabelProduct'),
      icon: <Package className="w-3 h-3" />,
    },
    policy: {
      badge: 'bg-violet-500/15 text-violet-300 border-violet-500/40',
      label: t('contextViewer.segmentLabelPolicy'),
      icon: <Scale className="w-3 h-3" />,
    },
    fact: {
      badge: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
      label: t('contextViewer.segmentLabelFact'),
      icon: <Zap className="w-3 h-3" />,
    },
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    contextAPI.forMessage(messageId)
      .then((res) => {
        if (!cancelled) {
          setData(res.data as ContextBuildData);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        const detail = getErrorMessage(err, t('errors.unknown'));
        setError(String(detail));
        setLoading(false);
      });

    return () => { cancelled = true; };
  }, [messageId]);

  if (loading) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-8 flex flex-col items-center gap-3 max-w-sm">
          <Loader2 className="w-8 h-8 text-cyan-400 animate-spin" />
          <span className="text-sm text-slate-400">{t('contextViewer.loading')}</span>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-6 max-w-md w-full mx-4">
          <div className="flex items-center gap-2 text-rose-400 mb-3">
            <AlertCircle className="w-5 h-5" />
            <span className="font-semibold">{t('contextViewer.errorTitle')}</span>
          </div>
          <p className="text-sm text-slate-400 mb-4">{error}</p>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-sm transition-colors"
            >
              {t('common.close')}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (data && !data.C) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-6 max-w-md w-full mx-4">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <Eye className="w-5 h-5 text-cyan-400" />
              <h2 className="font-semibold text-slate-100">{t('contextViewer.headerTitle')}</h2>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="p-1 rounded-lg hover:bg-slate-800 text-slate-400 transition-colors"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
          <div className="bg-amber-500/10 border border-amber-500/30 rounded-lg px-4 py-3 text-sm text-amber-300">
            {t('contextViewer.legacyNotice')}
          </div>
          <div className="flex justify-end mt-4">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-sm transition-colors"
            >
              {t('common.close')}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!data) return null;

  const { C, segments, tokens_used, token_budget, build_latency_ms,
    snapshot_version, mode, created_at, query,
    F_size, R_size, P_size, D_size,
    system_prompt, user_prompt, system_tokens, user_tokens } = data;

  const hasSplit =
    typeof system_prompt === 'string' && typeof user_prompt === 'string';

  const sortedSegments = [...segments].sort(
    (a, b) => a.original_order_index - b.original_order_index,
  );

  const tokenBarSections = [
    { label: 'D', value: D_size, color: 'bg-blue-500' },
    { label: 'R', value: R_size, color: 'bg-emerald-500' },
    { label: 'P', value: P_size, color: 'bg-violet-500' },
    { label: 'F', value: F_size, color: 'bg-amber-500' },
  ];

  const modeLabel = t(`modes.${mode}`, mode);

  return (
    <div
      className="fixed inset-0 z-50 flex items-stretch justify-center bg-black/60 backdrop-blur-sm p-4"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="bg-slate-900 border border-slate-700 rounded-2xl flex flex-col max-w-4xl w-full max-h-[90vh] overflow-hidden">

        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-cyan-500/20 border border-cyan-500/30 flex items-center justify-center">
              <Eye className="w-4 h-4 text-cyan-400" />
            </div>
            <div>
              <h2 className="font-semibold text-slate-100 text-sm">{t('contextViewer.headerTitle')}</h2>
              <p className="text-[11px] text-slate-400">
                {t('contextViewer.headerSub', 'snapshot v{snapshot} · {mode} · {date}')
                  .replace('{snapshot}', String(snapshot_version))
                  .replace('{mode}', modeLabel)
                  .replace('{date}', formatDate(created_at))}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-slate-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="px-5 py-3 border-b border-slate-800 flex flex-wrap items-center gap-4 shrink-0">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span>{t('contextViewer.token')}</span>
            <span className="text-cyan-300 font-semibold">{formatTokens(tokens_used)}</span>
            <span>/</span>
            <span>{formatTokens(token_budget)}</span>
            <span className="text-[10px]">
              ({((tokens_used / token_budget) * 100).toFixed(1)}%)
            </span>
          </div>

          <div className="text-xs text-slate-400">
            {t('contextViewer.buildLatency')} <span className="text-slate-300">{formatMs(build_latency_ms)}</span>
          </div>

          <div className="flex items-center gap-1.5 flex-1 min-w-[160px]">
            {tokenBarSections.map(({ label, value, color }) => (
              value > 0 && (
                <div key={label} className="flex flex-col items-center gap-0.5">
                  <span className="text-[9px] font-bold text-slate-400">{label}</span>
                  <div className={`h-3 rounded-sm ${color} opacity-80`}
                    style={{ width: `${Math.max(4, Math.min(100, (value / token_budget) * 160))}px` }}
                    title={t('contextViewer.tokenBarTitle', '{label}: {n} token')
                      .replace('{label}', label)
                      .replace('{n}', formatTokens(value))}
                  />
                  <span className="text-[9px] text-slate-500">{formatTokens(value)}</span>
                </div>
              )
            ))}
          </div>

          <div className="text-xs text-slate-500 max-w-[200px] truncate" title={query}>
            <span className="text-slate-600">q:</span> {query}
          </div>
        </div>

        <div className="flex border-b border-slate-800 shrink-0">
          {(['segments', 'raw'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setActiveTab(tab)}
              className={`px-5 py-2.5 text-xs font-medium border-b-2 transition-colors ${
                activeTab === tab
                  ? 'border-cyan-400 text-cyan-300'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              {tab === 'segments' ? t('contextViewer.tabSegments') : t('contextViewer.tabRaw')}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto">

          {activeTab === 'segments' && (
            <div className="p-5 space-y-3">
              {sortedSegments.length === 0 ? (
                <p className="text-sm text-slate-500 italic">{t('contextViewer.noSegments')}</p>
              ) : (
                sortedSegments.map((seg, idx) => {
                  const style = SEGMENT_STYLE[seg.source_type] ?? SEGMENT_STYLE.doc;
                  return (
                    <div
                      key={`${seg.source_type}-${seg.source_id}-${idx}`}
                      className="border border-slate-800 rounded-xl overflow-hidden"
                    >
                      <div className="flex items-center gap-3 px-4 py-2.5 bg-slate-950/50 border-b border-slate-800/70">
                        <span className="text-[10px] text-slate-500 font-mono w-6 text-right shrink-0">
                          #{seg.original_order_index}
                        </span>
                        <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold border ${style.badge}`}>
                          {style.icon}
                          {style.label}
                        </span>
                        {seg.title && (
                          <span className="text-xs text-slate-300 truncate flex-1">
                            {seg.title}
                          </span>
                        )}
                        <span className="text-[10px] text-slate-500 font-mono shrink-0">
                          {formatTokens(seg.token_count)} token
                        </span>
                      </div>
                      <div className="px-4 py-1.5 flex items-center gap-4 text-[10px] text-slate-500 bg-slate-950/20">
                        <span>id: <span className="text-slate-400 font-mono">{seg.source_id}</span></span>
                        {seg.version_no != null && (
                          <span>v{seg.version_no}</span>
                        )}
                        {seg.bm25_score != null && (
                          <span>BM25: <span className="text-slate-400">{seg.bm25_score.toFixed(3)}</span></span>
                        )}
                      </div>
                    </div>
                  );
                })
              )}

              <div className="mt-4 pt-4 border-t border-slate-800">
                <div className="text-[10px] text-slate-500 mb-1">
                  {hasSplit
                    ? t('contextViewer.tokenTotal', '{total} = system {system} + user {user}')
                      .replace('{total}', formatTokens(tokens_used))
                      .replace('{system}', formatTokens(system_tokens))
                      .replace('{user}', formatTokens(user_tokens))
                    : t('contextViewer.promptFull', '{n} token').replace('{n}', formatTokens(tokens_used))}
                </div>
                <pre className="text-[10px] text-slate-400 font-mono bg-slate-950 border border-slate-800 rounded-lg p-3 overflow-x-auto whitespace-pre-wrap break-all max-h-40 overflow-y-auto leading-relaxed">
                  {C}
                </pre>
              </div>
            </div>
          )}

          {activeTab === 'raw' && (
            <div className="p-5">
              {hasSplit ? (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-slate-400">
                      {formatTokens(tokens_used)} token
                      {' = '}
                      <span className="text-slate-500">
                        system {formatTokens(system_tokens)} + user {formatTokens(user_tokens)}
                      </span>
                    </span>
                    <span className="text-[10px] text-slate-600">
                      {t('contextViewer.rawExactNote')}
                    </span>
                  </div>

                  <div>
                    <div className="flex items-center gap-2 mb-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-cyan-500/20 border border-cyan-500/40 text-[10px] font-bold text-cyan-300 uppercase">
                        {t('contextViewer.systemBadge')}
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {t('contextViewer.rawSystemMeta', '{n} token · giọng nói + ràng buộc chống bịa').replace('{n}', formatTokens(system_tokens))}
                      </span>
                    </div>
                    <pre className="text-[11px] text-slate-300 font-mono bg-slate-950 border border-cyan-900/40 rounded-xl p-4 whitespace-pre-wrap break-all leading-relaxed overflow-auto max-h-[30vh]">
                      {system_prompt}
                    </pre>
                  </div>

                  <div>
                    <div className="flex items-center gap-2 mb-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-slate-700/60 border border-slate-600/50 text-[10px] font-bold text-slate-200 uppercase">
                        {t('contextViewer.userBadge')}
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {t('contextViewer.rawUserMeta', '{n} token · dữ liệu D/R/P/F + câu hỏi').replace('{n}', formatTokens(user_tokens))}
                      </span>
                    </div>
                    <pre className="text-[11px] text-slate-300 font-mono bg-slate-950 border border-slate-800 rounded-xl p-4 whitespace-pre-wrap break-all leading-relaxed overflow-auto max-h-[45vh]">
                      {user_prompt}
                    </pre>
                  </div>
                </div>
              ) : (
                <>
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-xs text-slate-400">
                      {t('contextViewer.rawLegacyToken', '{n} token').replace('{n}', formatTokens(tokens_used))} · {t('contextViewer.rawLegacy')}
                    </span>
                  </div>
                  <pre className="text-[11px] text-slate-300 font-mono bg-slate-950 border border-slate-800 rounded-xl p-5 whitespace-pre-wrap break-all leading-relaxed overflow-auto max-h-[60vh]">
                    {C}
                  </pre>
                </>
              )}
            </div>
          )}

        </div>
      </div>
    </div>
  );
};

export default ContextViewer;