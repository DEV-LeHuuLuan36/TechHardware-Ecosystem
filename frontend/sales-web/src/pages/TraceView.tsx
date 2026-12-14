                                       
import React, { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  ChevronLeft,
  GitBranch,
  Clock,
  AlertCircle,
  Database,
  FileText,
  Scale,
  Package,
  Hash,
  Eye,
} from 'lucide-react';
import { historyAPI, contextAPI, getErrorMessage } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { ContextViewer } from '../components/ContextViewer';
import type { TraceResponse } from '../types';

const fmtTime = (iso: string | null): string => {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    return d.toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit', year: 'numeric' });
  } catch {
    return iso;
  }
};

const fmtTokens = (n: number | null | undefined): string => {
  if (n == null) return '?';
  return new Intl.NumberFormat('vi-VN').format(n);
};

const fmtMs = (ms: number | null | undefined): string => {
  if (ms == null) return '?';
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
};

export const TraceView: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { messageId = '' } = useParams<{ messageId: string }>();
  const { user } = useAuth();

  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showContext, setShowContext] = useState(false);

  const canTrace = user?.role === 'SALES_MANAGER' || user?.role === 'SYSTEM_ADMIN';

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    if (!canTrace) {
      setError(t('trace.errorGate'));
      setLoading(false);
      return;
    }

    historyAPI.getTrace(messageId)
      .then((res) => {
        if (!cancelled) {
          setTrace(res.data);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        const status = err?.response?.status;
        const detail = getErrorMessage(err, t('trace.fallbackError'));
        setError(status === 403
          ? t('trace.errorForbidden', 'Không có quyền truy vết: {detail}').replace('{detail}', detail)
          : status === 404
            ? t('trace.errorNotFound')
            : String(detail));
        setLoading(false);
      });

    return () => { cancelled = true; };
  }, [messageId, canTrace]);

  if (loading) {
    return (
      <div className="min-h-[calc(100vh-4rem)] bg-slate-950 text-slate-100 flex items-center justify-center">
        <Clock className="w-5 h-5 text-cyan-400 animate-spin mr-2" />
        <span className="text-slate-400">{t('trace.loading')}</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="min-h-[calc(100vh-4rem)] bg-slate-950 text-slate-100 max-w-4xl mx-auto px-4 py-6">
        <button
          onClick={() => navigate(-1)}
          className="flex items-center gap-1.5 text-slate-400 hover:text-slate-200 mb-4 text-sm"
        >
          <ChevronLeft className="w-4 h-4" /> {t('trace.back')}
        </button>
        <div className="bg-rose-500/10 border border-rose-500/30 text-rose-300 rounded-lg p-4 text-sm flex items-start gap-2">
          <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
          <div>{error}</div>
        </div>
      </div>
    );
  }

  if (!trace) return null;

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-slate-950 text-slate-100">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-6 flex-1 flex flex-col min-h-0">
        <button
          onClick={() => navigate('/history')}
          className="flex items-center gap-1.5 text-slate-400 hover:text-slate-200 mb-4 text-sm"
        >
          <ChevronLeft className="w-4 h-4" /> {t('trace.backToHistory')}
        </button>

        <div className="flex items-center gap-3 mb-6">
          <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-cyan-600 to-blue-500 flex items-center justify-center shadow-lg shadow-cyan-500/20">
            <GitBranch className="w-5 h-5 text-white" />
          </div>
          <div>
            <h1 className="text-2xl font-bold tracking-tight">{t('trace.title')}</h1>
            <p className="text-sm text-slate-400">
              {t('trace.subtitle')}
            </p>
          </div>
        </div>

        <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 mb-4">
          <div className="text-xs uppercase tracking-wider text-slate-500 font-semibold mb-2">{t('trace.sectionQuestion')}</div>
          <div className="text-sm text-slate-200 mb-4">{trace.query || t('trace.empty')}</div>
          <div className="text-xs uppercase tracking-wider text-slate-500 font-semibold mb-2">{t('trace.sectionAnswer')}</div>
          <div className="text-sm text-slate-300 whitespace-pre-wrap">{trace.content || t('trace.empty')}</div>
          <div className="flex items-center gap-3 mt-3 text-xs text-slate-500">
            <span>{t('trace.labelOutcome')} <span className="text-slate-300 font-semibold">{trace.outcome || '?'}</span></span>
            <span>·</span>
            <span>{t('trace.labelBuild')} <span className="text-slate-300">{fmtMs(trace.llm_latency_ms)}</span></span>
            <span>·</span>
            <span>{t('trace.labelTokens')} <span className="text-slate-300">{fmtTokens(trace.prompt_tokens)} {t('trace.tokens', '{prompt} prompt + {completion} completion').replace('{prompt}', '').replace('{completion}', '').trim()} {fmtTokens(trace.completion_tokens)}</span></span>
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('trace.statSnapshot')}</div>
            <div className="text-lg font-bold text-cyan-300">v{trace.snapshot_version}</div>
            <div className="text-[10px] text-slate-500 mt-0.5">{fmtTime(trace.snapshot_built_at)}</div>
          </div>
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('trace.statMode')}</div>
            <div className="text-lg font-bold text-emerald-300">{trace.mode || '?'}</div>
            <div className="text-[10px] text-slate-500 mt-0.5">{trace.context_build_id ? `build ${trace.context_build_id.slice(-6)}` : t('trace.buildNoId')}</div>
          </div>
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('trace.statTokens')}</div>
            <div className="text-lg font-bold text-amber-300">
              {fmtTokens(trace.tokens_used)}<span className="text-slate-500 text-sm"> / {fmtTokens(trace.token_budget)}</span>
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              {trace.token_budget ? `${((trace.tokens_used || 0) / trace.token_budget * 100).toFixed(1)}%` : '?'}
            </div>
          </div>
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('trace.statBuildLatency')}</div>
            <div className="text-lg font-bold text-violet-300">{fmtMs(trace.build_latency_ms)}</div>
            <div className="text-[10px] text-slate-500 mt-0.5">{t('trace.contextAssembly')}</div>
          </div>
        </div>

        {trace.product_data_hash && (
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3 mb-4 flex items-center gap-3">
            <Hash className="w-5 h-5 text-slate-500" />
            <div className="flex-1 min-w-0">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">{t('trace.labelProductHash')}</div>
              <div className="text-xs text-slate-300 font-mono truncate" title={trace.product_data_hash}>{trace.product_data_hash}</div>
            </div>
          </div>
        )}

        <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 mb-4">
          <div className="flex items-center gap-2 mb-3">
            <FileText className="w-4 h-4 text-blue-400" />
            <h2 className="text-sm font-semibold text-slate-200">{t('trace.sectionDocs')}</h2>
            <span className="text-xs text-slate-500">({trace.included_doc_versions.length})</span>
          </div>
          {trace.included_doc_versions.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('trace.noDocs')}</div>
          ) : (
            <ul className="space-y-1">
              {trace.included_doc_versions.map((d, idx) => (
                <li key={idx} className="flex items-center gap-2 text-xs">
                  <span className="text-blue-300 font-mono w-8">v{d.version_no}</span>
                  <span className="text-slate-300 flex-1 truncate">{d.title || d.doc_id}</span>
                  {d.token_count != null && (
                    <span className="text-slate-500 font-mono">{fmtTokens(d.token_count)} token</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 mb-4">
          <div className="flex items-center gap-2 mb-3">
            <Scale className="w-4 h-4 text-violet-400" />
            <h2 className="text-sm font-semibold text-slate-200">{t('trace.sectionPolicies')}</h2>
            <span className="text-xs text-slate-500">({trace.included_policy_versions.length})</span>
          </div>
          {trace.included_policy_versions.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('trace.noPolicies')}</div>
          ) : (
            <ul className="space-y-3">
              {trace.included_policy_versions.map((p, idx) => (
                <li key={idx} className="border border-slate-800/60 rounded-lg p-3 bg-slate-950/50">
                  <div className="flex items-center gap-2 mb-2">
                    <span className="text-violet-300 font-mono text-xs">v{p.version_no}</span>
                    <span className="text-slate-300 text-sm font-medium">{p.title}</span>
                    {p.approved_at && (
                      <span className="text-[10px] text-slate-500">
                        {t('trace.policyApprovedAt', '· duyệt {date}').replace('{date}', fmtTime(p.approved_at))}
                      </span>
                    )}
                  </div>
                  {p.tiers.length > 0 && (
                    <div className="text-[11px] text-slate-400 font-mono bg-slate-950 rounded p-2">
                      {p.tiers.map((tt, ti) => (
                        <div key={ti}>
                          {t('trace.policyTier', 'tier {min}{max}')
                            .replace('{min}', String(tt.min_qty))
                            .replace('{max}', tt.max_qty != null ? `–${tt.max_qty}` : t('trace.policyTierOpen'))}:{' '}
                          <span className="text-amber-300 font-semibold">{t('trace.policyPercent', '{pct}%').replace('{pct}', tt.percent.toFixed(1))}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 mb-4">
          <div className="flex items-center gap-2 mb-3">
            <Package className="w-4 h-4 text-emerald-400" />
            <h2 className="text-sm font-semibold text-slate-200">{t('trace.sectionCitations')}</h2>
            <span className="text-xs text-slate-500">({trace.citations.length})</span>
          </div>
          {trace.citations.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('trace.noCitations')}</div>
          ) : (
            <ul className="space-y-2">
              {trace.citations.map((c, idx) => (
                <li key={idx} className="border border-slate-800/60 rounded-lg p-2 text-xs">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-[10px] font-semibold uppercase text-slate-400">{c.source_type}</span>
                    <span className="text-slate-500 font-mono">{c.source_id}</span>
                    {c.version_no != null && (
                      <span className="text-violet-300 font-mono">v{c.version_no}</span>
                    )}
                  </div>
                  {c.title && <div className="text-slate-300">{c.title}</div>}
                  {c.snippet && <div className="text-slate-500 italic mt-0.5">{c.snippet}</div>}
                </li>
              ))}
            </ul>
          )}
        </div>

        {trace.context_build_id && (
          <div className="bg-cyan-500/5 border border-cyan-500/20 rounded-xl p-4 flex items-center gap-3">
            <Database className="w-5 h-5 text-cyan-400" />
            <div className="flex-1">
              <div className="text-sm text-slate-200 font-medium">{t('trace.contextCtaTitle')}</div>
              <div className="text-[11px] text-slate-400">
                {t('trace.contextCtaSub')}
              </div>
            </div>
            <button
              type="button"
              onClick={() => setShowContext(true)}
              className="flex items-center gap-1.5 px-3 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold transition-colors"
            >
              <Eye className="w-3.5 h-3.5" /> {t('trace.contextOpen')}
            </button>
          </div>
        )}
      </div>

      {showContext && trace.context_build_id && (
        <ContextViewer
          messageId={messageId}
          onClose={() => setShowContext(false)}
        />
      )}
    </div>
  );
};