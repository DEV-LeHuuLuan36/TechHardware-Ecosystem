                                                                                                                                                          
import React, { useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import type { AssistantCitation } from '../types';
import { useTranslation } from '../context/I18nContext';

interface CitationPanelProps {
  citations: AssistantCitation[];
  compact?: boolean;
}

function formatDate(iso?: string | null): string | null {
  if (!iso) return null;
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso;
  return `${m[3]}/${m[2]}/${m[1]}`;
}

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
      className={`mt-3 rounded-xl border border-slate-800 bg-slate-950/60 ${
        compact ? 'text-[11px]' : 'text-xs'
      }`}
    >
      <div className="px-3 py-2 flex items-center gap-2 text-slate-300 border-b border-slate-800/80">
        <BookOpen className="w-3.5 h-3.5 text-cyan-400" />
        <span className="font-semibold">
          {t('citationPanel.title', 'Căn cứ ({n})').replace('{n}', String(citations.length))}
        </span>
      </div>
      <ul className="divide-y divide-slate-800/70">
        {citations.map((c, idx) => {
          const isOpen = openIdx === idx;
          const dateStr = formatDate(c.approved_at);
          const label = renderLabel(c);
          const fullLabel = dateStr
            ? `${label} · ${t('citationPanel.approvedAt', 'duyệt {date}').replace('{date}', dateStr)}`
            : label;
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
                      {t('citationPanel.fallbackSource')} <span className="text-slate-300">{c.title || c.source_id}</span>
                      {' '}{t('citationPanel.fallbackVersion')} <span className="text-slate-300">v{c.version_no}</span>.
                      <br />
                      <span className="text-slate-500">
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