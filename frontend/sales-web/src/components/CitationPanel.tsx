/**
 * T4.1 — CitationPanel
 *
 * Renders the citation list returned by /api/v1/assistant/ask and
 * /api/v1/assistant/messages/{id}/citations (UC-I02).
 *
 * Per checklist nghiệm thu:
 *   - "Mỗi câu trả lời hiển thị danh sách căn cứ dạng
 *      `Tên tài liệu · v3 · duyệt 01/09/2026`"
 *   - "Bấm vào căn cứ → xem được đoạn nguồn"
 *
 * The panel degrades gracefully when ``title`` or ``approved_at`` is
 * missing (older messages that predate T4.1 enrichment) — the row
 * still renders using ``source_id`` as a fallback label.
 */
import React, { useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import type { AssistantCitation } from '../types';

interface CitationPanelProps {
  citations: AssistantCitation[];
  compact?: boolean;
}

function formatDate(iso?: string | null): string | null {
  if (!iso) return null;
  // ISO strings may include a trailing 'Z' or a timezone offset. We
  // surface only the date portion (dd/mm/yyyy) which is what Sales
  // expects in the citation label.
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso;
  return `${m[3]}/${m[2]}/${m[1]}`;
}

export const CitationPanel: React.FC<CitationPanelProps> = ({
  citations,
  compact = false,
}) => {
  const [openIdx, setOpenIdx] = useState<number | null>(null);

  if (!citations || citations.length === 0) {
    return null;
  }

  const renderLabel = (c: AssistantCitation): string => {
    if (c.source_label) return c.source_label;
    const title = c.title || c.source_id;
    return `${title} · v${c.version_no}`;
  };

  return (
    <div
      data-testid="citation-panel"
      className={`mt-3 rounded-xl border border-slate-800 bg-slate-950/60 ${
        compact ? 'text-[11px]' : 'text-xs'
      }`}
    >
      <div className="px-3 py-2 flex items-center gap-2 text-slate-300 border-b border-slate-800/80">
        <BookOpen className="w-3.5 h-3.5 text-cyan-400" />
        <span className="font-semibold">
          Căn cứ ({citations.length})
        </span>
      </div>
      <ul className="divide-y divide-slate-800/70">
        {citations.map((c, idx) => {
          const isOpen = openIdx === idx;
          const dateStr = formatDate(c.approved_at);
          const label = renderLabel(c);
          const fullLabel = dateStr ? `${label} · duyệt ${dateStr}` : label;
          const hasExcerpt = Boolean(c.excerpt);

          return (
            <li key={`${c.source_type}-${c.source_id}-${idx}`} className="px-3 py-2">
              <button
                type="button"
                onClick={() => setOpenIdx(isOpen ? null : idx)}
                aria-expanded={isOpen}
                className="w-full flex items-center gap-2 text-left hover:bg-slate-900/40 rounded-md px-1 py-1 transition-colors"
              >
                {isOpen ? (
                  <ChevronDown className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                ) : (
                  <ChevronRight className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                )}
                <span
                  className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide ${
                    c.source_type === 'document'
                      ? 'bg-blue-500/10 text-blue-400 border border-blue-500/30'
                      : c.source_type === 'product'
                      ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                      : 'bg-violet-500/10 text-violet-400 border border-violet-500/30'
                  }`}
                >
                  {c.source_type}
                </span>
                <span className="text-slate-200 truncate">{fullLabel}</span>
                <ExternalLink className="w-3 h-3 text-slate-600 ml-auto shrink-0" />
              </button>
              {isOpen && (
                <div className="mt-2 ml-6 text-slate-400 text-[11px] leading-relaxed bg-slate-900/60 rounded-md p-2 border border-slate-800/60">
                  {hasExcerpt ? (
                    <span className="italic">&ldquo;{c.excerpt}&rdquo;</span>
                  ) : (
                    <span>
                      Nguồn: <span className="text-slate-300">{c.title || c.source_id}</span>
                      {' '}phiên bản <span className="text-slate-300">v{c.version_no}</span>.
                      <br />
                      <span className="text-slate-500">
                        (Đoạn nguồn sẽ hiển thị khi bản ghi đã được index chi tiết.)
                      </span>
                    </span>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
};

export default CitationPanel;
