import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  ChevronLeft,
  GitBranch,
  Clock,
  AlertCircle,
  FileText,
  Scale,
  Package,
  Hash,
  Copy,
  Check,
  Search,
} from 'lucide-react';
import { historyAPI, getErrorMessage } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import type { TraceResponse } from '../types';

const NUM_CTX = 16384;
const R_RESERVE = 2500;
const B_EFF_EXPECTED = NUM_CTX - R_RESERVE;

const fmtTime = (iso: string | null | undefined): string => {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    return d.toLocaleString('vi-VN', {
      hour: '2-digit',
      minute: '2-digit',
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
    });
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

export const HistoryAssistantTrace: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { messageId = '' } = useParams<{ messageId: string }>();
  const { user } = useAuth();

  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [answerExpanded, setAnswerExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const [citeFilter, setCiteFilter] = useState('');
  const [docFilter, setDocFilter] = useState('');
  const [policyFilter, setPolicyFilter] = useState('');

  const canTrace = user?.role === 'SALES_MANAGER' || user?.role === 'SYSTEM_ADMIN';

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    if (!canTrace) {
      setError(t('historyAssistant.traceGate', 'Truy vết chỉ khả dụng cho Sales Manager và System Admin.'));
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
        const detail = getErrorMessage(err, t('historyAssistant.fallbackError', 'Lỗi không xác định'));
        setError(status === 403
          ? t('historyAssistant.traceForbidden', 'Không có quyền truy vết: {detail}').replace('{detail}', detail)
          : status === 404
            ? t('historyAssistant.traceNotFound', 'Không tìm thấy câu trả lời này.')
            : String(detail));
        setLoading(false);
      });

    return () => { cancelled = true; };
  }, [messageId, canTrace, t]);

  const sourceTypeLabel = (raw: string): string => {
    const map: Record<string, string> = {
      document: t('historyAssistant.documentsLabel', 'Tài liệu'),
      doc: t('historyAssistant.documentsLabel', 'Tài liệu'),
      product: t('historyAssistant.productsLabel', 'Sản phẩm'),
      policy: t('historyAssistant.policiesLabel', 'Chính sách'),
    };
    return map[raw] || raw;
  };

  const modeLabel = (mode: string | null | undefined): string => {
    if (mode === 'FULL_CONTEXT') return t('historyAssistant.modeFullContext', 'Dùng toàn bộ ngữ cảnh');
    return mode || '?';
  };

  const filteredCitations = useMemo(() => {
    const q = citeFilter.trim().toLowerCase();
    if (!trace || !q) return trace?.citations || [];
    return (trace.citations || []).filter((c) => (
      (c.title || '').toLowerCase().includes(q)
      || (c.source_id || '').toLowerCase().includes(q)
      || (c.snippet || '').toLowerCase().includes(q)
      || (c.source_type || '').toLowerCase().includes(q)
    ));
  }, [trace, citeFilter]);

  const filteredDocs = useMemo(() => {
    const q = docFilter.trim().toLowerCase();
    if (!trace || !q) return trace?.included_doc_versions || [];
    return (trace.included_doc_versions || []).filter((d: any) => (
      String(d.title || d.doc_id || '').toLowerCase().includes(q)
      || String(d.doc_id || '').toLowerCase().includes(q)
    ));
  }, [trace, docFilter]);

  const filteredPolicies = useMemo(() => {
    const q = policyFilter.trim().toLowerCase();
    if (!trace || !q) return trace?.included_policy_versions || [];
    return (trace.included_policy_versions || []).filter((p) => (
      (p.title || '').toLowerCase().includes(q)
      || (p.policy_id || '').toLowerCase().includes(q)
    ));
  }, [trace, policyFilter]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-16 text-slate-400">
        <Clock className="w-5 h-5 text-cyan-400 animate-spin mr-2" />
        <span>{t('historyAssistant.traceLoading', 'Đang tải truy vết…')}</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="max-w-4xl">
        <button
          onClick={() => navigate('/history-assistant')}
          className="flex items-center gap-1.5 text-slate-400 hover:text-slate-200 mb-4 text-sm"
        >
          <ChevronLeft className="w-4 h-4" /> {t('historyAssistant.backToList', 'Quay lại danh sách')}
        </button>
        <div className="bg-rose-500/10 border border-rose-500/30 text-rose-300 rounded-lg p-4 text-sm flex items-start gap-2">
          <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
          <div>{error}</div>
        </div>
      </div>
    );
  }

  if (!trace) return null;

  const usagePct = trace.token_budget ? ((trace.tokens_used || 0) / trace.token_budget * 100) : null;
  const actualPct = trace.token_budget && trace.prompt_tokens != null
    ? (trace.prompt_tokens / trace.token_budget * 100) : null;
  const promptDelta = trace.prompt_tokens != null && trace.tokens_used != null
    ? trace.prompt_tokens - trace.tokens_used : null;
  const budgetMismatch = trace.token_budget != null && trace.token_budget !== 0 && trace.token_budget !== B_EFF_EXPECTED;
  const longAnswer = (trace.content || '').length > 400;
  const clampStyle: React.CSSProperties = answerExpanded || !longAnswer
    ? {}
    : { display: '-webkit-box', WebkitLineClamp: 6, WebkitBoxOrient: 'vertical' as const, overflow: 'hidden' };

  const copyFullAnswer = async () => {
    try {
      await navigator.clipboard.writeText(trace.content || '');
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = trace.content || '';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="space-y-4 max-w-5xl">
      <button
        onClick={() => navigate('/history-assistant')}
        className="flex items-center gap-1.5 text-slate-400 hover:text-slate-200 text-sm"
      >
        <ChevronLeft className="w-4 h-4" /> {t('historyAssistant.backToList', 'Quay lại danh sách')}
      </button>

      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-cyan-600 to-blue-500 flex items-center justify-center shadow-lg shadow-cyan-500/20">
          <GitBranch className="w-5 h-5 text-white" />
        </div>
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('historyAssistant.traceTitle', 'Truy vết phiên bản')}
          </h1>
          <p className="text-sm text-slate-400">
            {t('historyAssistant.traceSubtitle', 'Trả lời "tại sao hệ thống trả lời vậy" — dữ liệu mà LLM đã thấy lúc sinh câu trả lời.')}
          </p>
        </div>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
        <div className="text-xs uppercase tracking-wider text-slate-500 font-semibold mb-2">
          {t('historyAssistant.labelQuery', 'Câu hỏi')}
        </div>
        <div className="text-sm text-slate-200 mb-4 whitespace-pre-wrap">
          {trace.query || `(${t('historyAssistant.empty', 'trống')})`}
        </div>
        <div className="flex items-center justify-between gap-2 mb-2 flex-wrap">
          <div className="text-xs uppercase tracking-wider text-slate-500 font-semibold">
            {t('historyAssistant.labelAnswer', 'Trả lời')}
          </div>
          <button
            onClick={copyFullAnswer}
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-emerald-300 border border-slate-700 hover:border-emerald-500/50 rounded-lg px-2 py-1"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
            {copied ? t('historyAssistant.copied', 'Đã sao chép toàn bộ đáp án') : t('historyAssistant.copyAnswer', 'Sao chép đáp án')}
          </button>
        </div>
        <div className="text-sm text-slate-300 whitespace-pre-wrap" style={clampStyle}>
          {trace.content || `(${t('historyAssistant.empty', 'trống')})`}
        </div>
        {longAnswer && (
          <button
            onClick={() => setAnswerExpanded((v) => !v)}
            className="mt-2 text-xs text-cyan-300 hover:text-cyan-200 font-medium"
          >
            {answerExpanded ? t('historyAssistant.showLess', 'Thu gọn') : t('historyAssistant.showMore', 'Xem toàn bộ')}
          </button>
        )}
        <div className="flex items-center gap-3 mt-3 text-xs text-slate-500 flex-wrap">
          <span>{t('historyAssistant.outcomeLabel', 'Kết quả xử lý')}: <span className="text-slate-300 font-semibold">{trace.outcome || '?'}</span></span>
          <span>·</span>
          <span>{t('historyAssistant.totalLatencyLabel', 'Tổng thời gian trả lời')}: <span className="text-slate-300">{fmtMs(trace.llm_latency_ms)}</span></span>
          <span>·</span>
          <span>{t('historyAssistant.tokensLabel', 'Token')}: <span className="text-slate-300">{fmtTokens(trace.prompt_tokens)} / {fmtTokens(trace.completion_tokens)}</span></span>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('historyAssistant.snapshotLabel', 'Bản dữ liệu')}</div>
          <div className="text-lg font-bold text-cyan-300">v{trace.snapshot_version}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">{fmtTime(trace.snapshot_built_at)}</div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('historyAssistant.modeLabel', 'Cách sử dụng ngữ cảnh')}</div>
          <div className="text-lg font-bold text-emerald-300">{modeLabel(trace.mode)}</div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            {trace.mode || '?'}
            {trace.context_build_id ? ` · build ${trace.context_build_id.slice(-6)}` : ''}
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('historyAssistant.tokensLabel', 'Token')}</div>
          <div className="text-lg font-bold text-amber-300">
            {fmtTokens(trace.tokens_used)}<span className="text-slate-500 text-sm"> / {fmtTokens(trace.token_budget)}</span>
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">
            {usagePct != null ? `${usagePct.toFixed(1)}%` : '?'}
            {usagePct != null && usagePct > 100 ? ' · vượt ước tính, giữ nguyên' : ''}
          </div>
        </div>
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">{t('historyAssistant.buildLatencyLabel', 'Thời gian dựng ngữ cảnh')}</div>
          <div className="text-lg font-bold text-violet-300">{fmtMs(trace.build_latency_ms)}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">{t('historyAssistant.buildLatencyNote', 'Chỉ tính thời gian dựng ngữ cảnh, không gộp tổng thời gian trả lời.')}</div>
        </div>
      </div>

      {trace.product_data_hash && (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex items-center gap-3">
          <Hash className="w-5 h-5 text-slate-500" />
          <div className="flex-1 min-w-0">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Product data hash</div>
            <div className="text-xs text-slate-300 font-mono truncate" title={trace.product_data_hash}>
              {trace.product_data_hash}
            </div>
          </div>
        </div>
      )}

      <details className="bg-slate-900 border border-slate-800 rounded-xl p-4 group">
        <summary className="flex items-center gap-2 cursor-pointer list-none">
          <FileText className="w-4 h-4 text-blue-400" />
          <h2 className="text-sm font-semibold text-slate-200">{t('historyAssistant.docsTitle', 'Tài liệu đã đưa vào')}</h2>
          <span className="text-xs text-slate-500">({trace.included_doc_versions.length})</span>
          <span className="ml-auto text-xs text-slate-500 group-open:hidden">+</span>
          <span className="ml-auto text-xs text-slate-500 hidden group-open:inline">−</span>
        </summary>
        <div className="mt-3">
          {trace.included_doc_versions.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('historyAssistant.noDocs', 'Không có tài liệu nào.')}</div>
          ) : (
            <>
              {trace.included_doc_versions.length > 5 && (
                <div className="relative mb-2">
                  <input
                    value={docFilter}
                    onChange={(e) => setDocFilter(e.target.value)}
                    placeholder={t('historyAssistant.searchSources', 'Tìm trong nguồn (tiêu đề, mã)…')}
                    className="w-full pl-8 pr-3 py-1.5 bg-slate-950 border border-slate-700 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
                  />
                  <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
                </div>
              )}
              <ul className="space-y-1">
                {filteredDocs.map((d: any, idx: number) => (
                  <li key={idx} className="flex items-center gap-2 text-xs">
                    <span className="text-blue-300 font-mono w-8">v{d.version_no}</span>
                    <span className="text-slate-300 flex-1 truncate" title={d.title || d.doc_id}>{d.title || d.doc_id}</span>
                    {d.token_count != null && (
                      <span className="text-slate-500 font-mono">{fmtTokens(d.token_count)} token</span>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </details>

      <details className="bg-slate-900 border border-slate-800 rounded-xl p-4 group">
        <summary className="flex items-center gap-2 cursor-pointer list-none">
          <Scale className="w-4 h-4 text-violet-400" />
          <h2 className="text-sm font-semibold text-slate-200">{t('historyAssistant.policiesTitle', 'Chính sách đã đưa vào')}</h2>
          <span className="text-xs text-slate-500">({trace.included_policy_versions.length})</span>
          <span className="ml-auto text-xs text-slate-500 group-open:hidden">+</span>
          <span className="ml-auto text-xs text-slate-500 hidden group-open:inline">−</span>
        </summary>
        <div className="mt-3">
          {trace.included_policy_versions.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('historyAssistant.noPolicies', 'Không có chính sách nào.')}</div>
          ) : (
            <>
              {trace.included_policy_versions.length > 5 && (
                <div className="relative mb-2">
                  <input
                    value={policyFilter}
                    onChange={(e) => setPolicyFilter(e.target.value)}
                    placeholder={t('historyAssistant.searchSources', 'Tìm trong nguồn (tiêu đề, mã)…')}
                    className="w-full pl-8 pr-3 py-1.5 bg-slate-950 border border-slate-700 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-violet-500"
                  />
                  <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
                </div>
              )}
              <ul className="space-y-3">
                {filteredPolicies.map((p, idx) => (
                  <li key={idx} className="border border-slate-800/60 rounded-lg p-3 bg-slate-950/50">
                    <div className="flex items-center gap-2 mb-2 flex-wrap">
                      <span className="text-violet-300 font-mono text-xs">v{p.version_no}</span>
                      <span className="text-slate-300 text-sm font-medium">{p.title}</span>
                      {p.approved_at && (
                        <span className="text-[10px] text-slate-500">· {t('historyAssistant.approvedAt', 'duyệt')} {fmtTime(p.approved_at)}</span>
                      )}
                    </div>
                    {p.tiers.length > 0 && (
                      <div className="text-[11px] text-slate-400 font-mono bg-slate-950 rounded p-2">
                        {p.tiers.map((tt: any, ti: number) => (
                          <div key={ti}>
                            tier {tt.min_qty}{tt.max_qty != null ? `–${tt.max_qty}` : '+'}:{' '}
                            <span className="text-amber-300 font-semibold">{Number(tt.percent).toFixed(1)}%</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </details>

      <details className="bg-slate-900 border border-slate-800 rounded-xl p-4 group">
        <summary className="flex items-center gap-2 cursor-pointer list-none">
          <Package className="w-4 h-4 text-emerald-400" />
          <h2 className="text-sm font-semibold text-slate-200">{t('historyAssistant.citationsLabel', 'Nguồn trích dẫn')}</h2>
          <span className="text-xs text-slate-500">({trace.citations.length})</span>
          <span className="ml-auto text-xs text-slate-500 group-open:hidden">+</span>
          <span className="ml-auto text-xs text-slate-500 hidden group-open:inline">−</span>
        </summary>
        <div className="mt-3">
          {trace.citations.length === 0 ? (
            <div className="text-xs text-slate-500 italic">{t('historyAssistant.noCitations', 'Không có nguồn trích dẫn nào.')}</div>
          ) : (
            <>
              {trace.citations.length > 5 && (
                <div className="relative mb-2">
                  <input
                    value={citeFilter}
                    onChange={(e) => setCiteFilter(e.target.value)}
                    placeholder={t('historyAssistant.searchSources', 'Tìm trong nguồn (tiêu đề, mã)…')}
                    className="w-full pl-8 pr-3 py-1.5 bg-slate-950 border border-slate-700 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                  />
                  <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2" />
                </div>
              )}
              <ul className="space-y-2">
                {filteredCitations.map((c, idx) => (
                  <li key={idx} className="border border-slate-800/60 rounded-lg p-2 text-xs">
                    <div className="flex items-center gap-2 mb-1 flex-wrap">
                      <span className="text-[10px] font-semibold text-slate-300">{sourceTypeLabel(c.source_type)}</span>
                      <span className="text-[10px] text-slate-500 font-mono uppercase">{c.source_type}</span>
                      <span className="text-slate-500 font-mono">{c.source_id}</span>
                      {c.version_no != null && (
                        <span className="text-violet-300 font-mono">v{c.version_no}</span>
                      )}
                      {c.token_count != null && (
                        <span className="text-slate-500 font-mono">{fmtTokens(c.token_count)} token</span>
                      )}
                    </div>
                    {c.title && <div className="text-slate-300">{c.title}</div>}
                    {c.snippet && <div className="text-slate-500 italic mt-0.5 whitespace-pre-wrap">{c.snippet}</div>}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </details>

      <details className="bg-slate-900 border border-slate-800 rounded-xl p-4 group">
        <summary className="flex items-center gap-2 cursor-pointer list-none">
          <Hash className="w-4 h-4 text-slate-400" />
          <h2 className="text-sm font-semibold text-slate-200">{t('historyAssistant.technicalTitle', 'Thông tin kỹ thuật')}</h2>
          <span className="ml-auto text-xs text-slate-500 group-open:hidden">+</span>
          <span className="ml-auto text-xs text-slate-500 hidden group-open:inline">−</span>
        </summary>
        <div className="mt-3 space-y-3 text-xs">
          <div>
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-1">
              {t('historyAssistant.tokenBudgetTitle', 'Ngân sách ngữ cảnh')}
            </div>
            <dl className="bg-slate-950/60 border border-slate-800/60 rounded-lg p-3 space-y-1.5">
              <div className="flex items-center justify-between gap-3">
                <dt className="text-slate-400">{t('historyAssistant.tokenTotalCtx', 'Tổng ngữ cảnh cấu hình (OLLAMA_NUM_CTX)')}</dt>
                <dd className="text-slate-200 font-mono">{fmtTokens(NUM_CTX)}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-slate-400">{t('historyAssistant.tokenReserve', 'Phần dự phòng đầu ra (R_RESERVE)')}</dt>
                <dd className="text-slate-200 font-mono">{fmtTokens(R_RESERVE)}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-slate-400">{t('historyAssistant.tokenInputBudget', 'Ngân sách đầu vào (B_EFF = OLLAMA_NUM_CTX − R_RESERVE)')}</dt>
                <dd className="text-slate-200 font-mono">{fmtTokens(trace.token_budget)} {budgetMismatch ? '(bản lưu khác 13884)' : ''}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-slate-400">{t('historyAssistant.tokenEstimated', 'Token ước tính lúc dựng ngữ cảnh')}</dt>
                <dd className="text-slate-200 font-mono">
                  {fmtTokens(trace.tokens_used)}
                  {usagePct != null ? ` · ${usagePct.toFixed(1)}%` : ''}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-slate-400">{t('historyAssistant.tokenActual', 'Số thực gửi model (prompt_tokens)')}</dt>
                <dd className="text-slate-200 font-mono">
                  {fmtTokens(trace.prompt_tokens)}
                  {actualPct != null ? ` · ${actualPct.toFixed(1)}%` : ''}
                </dd>
              </div>
              {promptDelta != null && (
                <div className="flex items-center justify-between gap-3">
                  <dt className="text-slate-400">Δ (thực − ước tính)</dt>
                  <dd className="text-slate-200 font-mono">{promptDelta >= 0 ? '+' : ''}{fmtTokens(promptDelta)}</dd>
                </div>
              )}
            </dl>
            <p className="text-[11px] text-slate-500 mt-2 leading-relaxed">
              {t('historyAssistant.tokenBudgetNote', 'B_EFF = 16384 − 2500 = 13884.')}
            </p>
            {promptDelta != null && promptDelta !== 0 && (
              <p className="text-[11px] text-amber-300/90 mt-1 leading-relaxed">
                {t('historyAssistant.tokenMismatchNote', 'Chênh lệch giữa ước tính và số thực gửi model phản ánh khác biệt tokenizer/đóng gói prompt.')}
              </p>
            )}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            <div className="bg-slate-950/60 border border-slate-800/60 rounded-lg p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">{t('historyAssistant.buildLatencyLabel', 'Thời gian dựng ngữ cảnh')}</div>
              <div className="text-sm text-slate-200 font-mono mt-0.5">{fmtMs(trace.build_latency_ms)}</div>
              <div className="text-[11px] text-slate-500 mt-1">{t('historyAssistant.buildLatencyNote', '')}</div>
            </div>
            <div className="bg-slate-950/60 border border-slate-800/60 rounded-lg p-3">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">{t('historyAssistant.totalLatencyLabel', 'Tổng thời gian trả lời')}</div>
              <div className="text-sm text-slate-200 font-mono mt-0.5">{fmtMs(trace.llm_latency_ms)}</div>
              <div className="text-[11px] text-slate-500 mt-1">{t('historyAssistant.totalLatencyNote', '')}</div>
            </div>
          </div>
          <div className="text-[11px] text-slate-500 font-mono break-all">
            build {trace.context_build_id || '?'} · {trace.username} · completion {fmtTokens(trace.completion_tokens)}
          </div>
        </div>
      </details>
    </div>
  );
};

export default HistoryAssistantTrace;
