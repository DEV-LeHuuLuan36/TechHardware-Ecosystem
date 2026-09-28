/**
 * T4.4 — ContextViewer (UC-C05: Transparency Tool)
 *
 * Renders the exact prompt string (C) that was sent to the LLM for
 * a given message, together with per-segment token counts and layout
 * metadata.
 *
 * Per TASKLIST.md nghiệm thu:
 *   - "hiển thị đúng nội dung đã gửi, không phải dựng lại"
 *     → we load the persisted C string from the ContextBuild, never
 *       re-build via /context/preview.
 *   - "chia theo segment, kèm số token từng phần và tổng"
 *   - "hiển thị segment ĐÚNG THỨ TỰ xuất hiện trong C"
 *     → use original_order_index, not grouped by type.
 *
 * RBAC: only shown to users with SALES_MANAGER or SYSTEM_ADMIN role
 * (enforced at the backend endpoint). The caller is responsible for
 * hiding the trigger button from other roles.
 *
 * Demo path: Assistant → message bubble → 👁 Ngữ cảnh button →
 *   modal → "Theo segment" tab (shows §7.3.2 layout) OR
 *   "Prompt gốc" tab (full C string).
 */
import React, { useEffect, useState } from 'react';
import { Eye, X, Loader2, AlertCircle, FileText, Package, Scale, Zap } from 'lucide-react';
import { contextAPI, getErrorMessage } from '../services/api';
import type { ContextBuildData, ContextSegmentMeta } from '../types';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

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

/** Map source_type → color class + label for the segment badge. */
const SEGMENT_STYLE: Record<string, { badge: string; label: string; icon: React.ReactNode }> = {
  doc: {
    badge: 'bg-blue-500/15 text-blue-300 border-blue-500/40',
    label: 'Tài liệu',
    icon: <FileText className="w-3 h-3" />,
  },
  product: {
    badge: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
    label: 'Sản phẩm',
    icon: <Package className="w-3 h-3" />,
  },
  policy: {
    badge: 'bg-violet-500/15 text-violet-300 border-violet-500/40',
    label: 'Chính sách',
    icon: <Scale className="w-3 h-3" />,
  },
  fact: {
    badge: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    label: 'Sự kiện (F)',
    icon: <Zap className="w-3 h-3" />,
  },
};

function SegmentBadge({ meta }: { meta: ContextSegmentMeta }) {
  const style = SEGMENT_STYLE[meta.source_type] ?? {
    badge: 'bg-slate-500/15 text-slate-300 border-slate-500/40',
    label: meta.source_type,
    icon: null,
  };
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold border ${style.badge}`}>
      {style.icon}
      {style.label}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

interface ContextViewerProps {
  messageId: string;
  onClose: () => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export const ContextViewer: React.FC<ContextViewerProps> = ({ messageId, onClose }) => {
  const [data, setData] = useState<ContextBuildData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'segments' | 'raw'>('segments');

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
        const detail = getErrorMessage(err, 'unknown');
        setError(String(detail));
        setLoading(false);
      });

    return () => { cancelled = true; };
  }, [messageId]);

  // ---- Render: loading ----
  if (loading) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-8 flex flex-col items-center gap-3 max-w-sm">
          <Loader2 className="w-8 h-8 text-cyan-400 animate-spin" />
          <span className="text-sm text-slate-400">Đang tải ngữ cảnh…</span>
        </div>
      </div>
    );
  }

  // ---- Render: error ----
  if (error) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-6 max-w-md w-full mx-4">
          <div className="flex items-center gap-2 text-rose-400 mb-3">
            <AlertCircle className="w-5 h-5" />
            <span className="font-semibold">Không tải được ngữ cảnh</span>
          </div>
          <p className="text-sm text-slate-400 mb-4">{error}</p>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-sm transition-colors"
            >
              Đóng
            </button>
          </div>
        </div>
      </div>
    );
  }

  // ---- Render: no C stored (pre-T4.4 record) ----
  if (data && !data.C) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
        <div className="bg-slate-900 border border-slate-700 rounded-2xl p-6 max-w-md w-full mx-4">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <Eye className="w-5 h-5 text-cyan-400" />
              <h2 className="font-semibold text-slate-100">Ngữ cảnh</h2>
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
            Bản ghi tạo trước khi hệ thống lưu prompt gốc — không có nội dung đã gửi.
          </div>
          <div className="flex justify-end mt-4">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-sm transition-colors"
            >
              Đóng
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!data) return null;

  // ---- Render: data loaded ----
  const { C, segments, tokens_used, token_budget, build_latency_ms,
    snapshot_version, mode, created_at, query,
    F_size, R_size, P_size, D_size,
    system_prompt, user_prompt, system_tokens, user_tokens } = data;

  // T5.7 — the LLM never receives the joined `C`. It receives two
  // chat messages: a system message (voice + anti-fabrication rules)
  // and a user message (retrieved data + question). Records written
  // before T5.7 have neither field, so we fall back to showing `C`
  // as one opaque blob rather than pretending the split is known.
  const hasSplit =
    typeof system_prompt === 'string' && typeof user_prompt === 'string';

  // Segments sorted by original_order_index (not grouped by type)
  const sortedSegments = [...segments].sort(
    (a, b) => a.original_order_index - b.original_order_index,
  );

  // Token bar sections
  const tokenBarSections = [
    { label: 'D', value: D_size, color: 'bg-blue-500' },
    { label: 'R', value: R_size, color: 'bg-emerald-500' },
    { label: 'P', value: P_size, color: 'bg-violet-500' },
    { label: 'F', value: F_size, color: 'bg-amber-500' },
  ];

  return (
    <div
      className="fixed inset-0 z-50 flex items-stretch justify-center bg-black/60 backdrop-blur-sm p-4"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="bg-slate-900 border border-slate-700 rounded-2xl flex flex-col max-w-4xl w-full max-h-[90vh] overflow-hidden">

        {/* ---- Header ---- */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-cyan-500/20 border border-cyan-500/30 flex items-center justify-center">
              <Eye className="w-4 h-4 text-cyan-400" />
            </div>
            <div>
              <h2 className="font-semibold text-slate-100 text-sm">Ngữ cảnh đã gửi cho LLM</h2>
              <p className="text-[11px] text-slate-400">
                snapshot v{snapshot_version} · {mode} · {formatDate(created_at)}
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

        {/* ---- Stats bar ---- */}
        <div className="px-5 py-3 border-b border-slate-800 flex flex-wrap items-center gap-4 shrink-0">

          {/* Token usage */}
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span>Token:</span>
            <span className="text-cyan-300 font-semibold">{formatTokens(tokens_used)}</span>
            <span>/</span>
            <span>{formatTokens(token_budget)}</span>
            <span className="text-[10px]">
              ({((tokens_used / token_budget) * 100).toFixed(1)}%)
            </span>
          </div>

          {/* Build latency */}
          <div className="text-xs text-slate-400">
            Build: <span className="text-slate-300">{formatMs(build_latency_ms)}</span>
          </div>

          {/* Token bar */}
          <div className="flex items-center gap-1.5 flex-1 min-w-[160px]">
            {tokenBarSections.map(({ label, value, color }) => (
              value > 0 && (
                <div key={label} className="flex flex-col items-center gap-0.5">
                  <span className="text-[9px] font-bold text-slate-400">{label}</span>
                  <div className={`h-3 rounded-sm ${color} opacity-80`}
                    style={{ width: `${Math.max(4, Math.min(100, (value / token_budget) * 160))}px` }}
                    title={`${label}: ${formatTokens(value)} token`}
                  />
                  <span className="text-[9px] text-slate-500">{formatTokens(value)}</span>
                </div>
              )
            ))}
          </div>

          {/* Query preview */}
          <div className="text-xs text-slate-500 max-w-[200px] truncate" title={query}>
            <span className="text-slate-600">q:</span> {query}
          </div>
        </div>

        {/* ---- Tabs ---- */}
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
              {tab === 'segments' ? 'Theo segment' : 'System / User'}
            </button>
          ))}
        </div>

        {/* ---- Body ---- */}
        <div className="flex-1 overflow-y-auto">

          {/* Tab: segments (original_order_index order) */}
          {activeTab === 'segments' && (
            <div className="p-5 space-y-3">
              {sortedSegments.length === 0 ? (
                <p className="text-sm text-slate-500 italic">Không có segment nào.</p>
              ) : (
                sortedSegments.map((seg, idx) => {
                  const style = SEGMENT_STYLE[seg.source_type] ?? SEGMENT_STYLE.doc;
                  return (
                    <div
                      key={`${seg.source_type}-${seg.source_id}-${idx}`}
                      className="border border-slate-800 rounded-xl overflow-hidden"
                    >
                      {/* Segment header */}
                      <div className="flex items-center gap-3 px-4 py-2.5 bg-slate-950/50 border-b border-slate-800/70">
                        <span className="text-[10px] text-slate-500 font-mono w-6 text-right shrink-0">
                          #{seg.original_order_index}
                        </span>
                        <SegmentBadge meta={seg} />
                        {seg.title && (
                          <span className="text-xs text-slate-300 truncate flex-1">
                            {seg.title}
                          </span>
                        )}
                        <span className="text-[10px] text-slate-500 font-mono shrink-0">
                          {formatTokens(seg.token_count)} token
                        </span>
                      </div>
                      {/* Segment source details */}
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

              {/* Footer: C preview */}
              <div className="mt-4 pt-4 border-t border-slate-800">
                <div className="text-[10px] text-slate-500 mb-1">
                  {hasSplit
                    ? `TỔNG TOKEN (${formatTokens(tokens_used)} = system ${formatTokens(system_tokens)} + user ${formatTokens(user_tokens)})`
                    : `PROMPT ĐẦY ĐỦ (${formatTokens(tokens_used)} token)`}
                </div>
                <pre className="text-[10px] text-slate-400 font-mono bg-slate-950 border border-slate-800 rounded-lg p-3 overflow-x-auto whitespace-pre-wrap break-all max-h-40 overflow-y-auto leading-relaxed">
                  {C}
                </pre>
              </div>
            </div>
          )}

          {/* Tab: raw C — the two chat messages actually sent */}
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
                      đúng thứ đã gửi cho LLM
                    </span>
                  </div>

                  {/* System message */}
                  <div>
                    <div className="flex items-center gap-2 mb-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-cyan-500/20 border border-cyan-500/40 text-[10px] font-bold text-cyan-300 uppercase">
                        system
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {formatTokens(system_tokens)} token · giọng nói + ràng buộc chống bịa
                      </span>
                    </div>
                    <pre className="text-[11px] text-slate-300 font-mono bg-slate-950 border border-cyan-900/40 rounded-xl p-4 whitespace-pre-wrap break-all leading-relaxed overflow-auto max-h-[30vh]">
                      {system_prompt}
                    </pre>
                  </div>

                  {/* User message */}
                  <div>
                    <div className="flex items-center gap-2 mb-1.5">
                      <span className="px-1.5 py-0.5 rounded bg-slate-700/60 border border-slate-600/50 text-[10px] font-bold text-slate-200 uppercase">
                        user
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {formatTokens(user_tokens)} token · dữ liệu D/R/P/F + câu hỏi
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
                      {formatTokens(tokens_used)} token · bản ghi trước T5.7 (chưa lưu riêng system/user)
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
