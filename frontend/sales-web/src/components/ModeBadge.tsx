/**
 * T4.1 — ModeBadge
 *
 * Displays the assistant answer's mode (FULL_CONTEXT / DOS_RAG /
 * FALLBACK) as a small inline chip. When the response is NO_DATA the
 * component renders the BR-08 banner
 * ("Chưa có dữ liệu đã duyệt về nội dung này") which the spec
 * requires.
 */
import React from 'react';
import { AlertTriangle, Layers, Search, ShieldAlert } from 'lucide-react';
import type { AssistantMode, AssistantOutcome } from '../types';

interface ModeBadgeProps {
  mode: AssistantMode;
  outcome?: AssistantOutcome;
  /** When true, render inline next to an answer (compact). */
  compact?: boolean;
}

const MODE_META: Record<AssistantMode, { label: string; icon: React.ElementType; cls: string }> = {
  FULL_CONTEXT: {
    label: 'FULL_CONTEXT',
    icon: Layers,
    cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30',
  },
  DOS_RAG: {
    label: 'DOS_RAG',
    icon: Search,
    cls: 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30',
  },
  FALLBACK: {
    label: 'DỰ PHÒNG',
    icon: ShieldAlert,
    cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30',
  },
};

export const ModeBadge: React.FC<ModeBadgeProps> = ({ mode, outcome, compact = false }) => {
  const meta = MODE_META[mode] ?? MODE_META.FALLBACK;
  const Icon = meta.icon;
  const sizeCls = compact ? 'text-[10px] px-1.5 py-0.5' : 'text-xs px-2 py-0.5';

  return (
    <span
      data-testid="mode-badge"
      data-mode={mode}
      className={`inline-flex items-center gap-1 rounded-full border font-semibold uppercase tracking-wide ${sizeCls} ${meta.cls}`}
    >
      <Icon className={compact ? 'w-2.5 h-2.5' : 'w-3 h-3'} />
      <span>{meta.label}</span>
      {outcome && outcome !== 'OK' && outcome !== mode ? (
        <span className="ml-1 text-slate-300/80 normal-case">· {outcome}</span>
      ) : null}
    </span>
  );
};

export const NoDataBanner: React.FC = () => (
  <div
    role="alert"
    data-testid="no-data-banner"
    className="mt-3 flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-amber-200 text-sm"
  >
    <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
    <div>
      <div className="font-semibold">Chưa có dữ liệu đã duyệt về nội dung này</div>
      <div className="text-xs text-amber-300/80 mt-0.5">
        Sales vui lòng liên hệ Product Admin để bổ sung tài liệu, hoặc điều chỉnh câu hỏi cho cụ thể hơn.
      </div>
    </div>
  </div>
);

export default ModeBadge;
