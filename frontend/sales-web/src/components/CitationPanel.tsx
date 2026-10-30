import React, { useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight } from 'lucide-react';
import type { AssistantCitation } from '../types';
import { useTranslation } from '../context/I18nContext';

interface CitationPanelProps {
  citations: AssistantCitation[];
  compact?: boolean;
}

const SOURCE_TYPE_LABELS: Record<string, string> = {
  product: 'Sản phẩm',
  document: 'Tài liệu',
  policy: 'Chính sách',
};

function formatDate(iso?: string | null): string | null {
  if (!iso) return null;
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso;
  return `${m[3]}/${m[2]}/${m[1]}`;
}

/**
 * "Sources" block shown under an answer. A quiet disclosure list on the
 * shared Admin palette - no heavy card, so the answer stays the focus.
 */
export const CitationPanel: React.FC<CitationPanelProps> = ({
  citations,
  compact = false,
}) => {
  const { t } = useTranslation();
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
      className={`mt-4 border-t border-th-border pt-3 ${
        compact ? 'text-[11px]' : 'text-xs'
      }`}
    >
      <div className="px-1 flex items-center gap-2 text-th-text-muted">
        <BookOpen className="w-3.5 h-3.5 text-th-primary" />
        <span className="font-semibold">
          {t('citationPanel.title', 'Căn cứ ({n})').replace('{n}', String(citations.length))}
        </span>
      </div>
      <ul className="mt-1.5 space-y-0.5">
        {citations.map((c, idx) => {
          const isOpen = openIdx === idx;
          const dateStr = formatDate(c.approved_at);
          const label = renderLabel(c);
          const fullLabel = dateStr
            ? `${label} · ${t('citationPanel.approvedAt', 'duyệt {date}').replace('{date}', dateStr)}`
            : label;
          const hasExcerpt = Boolean(c.excerpt);

          return (
            <li key={`${c.source_type}-${c.source_id}-${idx}`}>
              <button
                type="button"
                onClick={() => setOpenIdx(isOpen ? null : idx)}
                aria-expanded={isOpen}
                className="w-full flex items-center gap-2 text-left hover:bg-th-surface-1 rounded-lg px-1 py-1 transition-colors cursor-pointer"
              >
                {isOpen ? (
                  <ChevronDown className="w-3.5 h-3.5 text-th-text-faint shrink-0" />
                ) : (
                  <ChevronRight className="w-3.5 h-3.5 text-th-text-faint shrink-0" />
                )}
                <span
                  className={`inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide border ${
                    c.source_type === 'product'
                      ? 'bg-th-primary-soft text-blue-300 border-blue-500/30'
                      : 'bg-th-surface-2 text-th-text-muted border-th-border-strong'
                  }`}
                >
                  {SOURCE_TYPE_LABELS[c.source_type] ?? 'Nguồn'}
                </span>
                <span className="text-th-text truncate">{fullLabel}</span>
              </button>
              {isOpen && (
                <div className="mt-1 ml-6 text-th-text-muted text-[11px] leading-relaxed bg-th-surface-1 rounded-lg p-2.5 border border-th-border">
                  {hasExcerpt ? (
                    <span className="italic">&ldquo;{c.excerpt}&rdquo;</span>
                  ) : (
                    <span>
                      {t('citationPanel.fallbackSource')}{' '}
                      <span className="text-th-text">{c.title || c.source_id}</span>
                      {' '}
                      {t('citationPanel.fallbackVersion')}{' '}
                      <span className="text-th-text">v{c.version_no}</span>.
                      <br />
                      <span className="text-th-text-faint">
                        {t('citationPanel.fallbackNote')}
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