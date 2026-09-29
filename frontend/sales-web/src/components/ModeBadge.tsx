                                                                                                                                                                                                                               
import React from 'react';
import { AlertTriangle, Layers, Search, ShieldAlert } from 'lucide-react';
import type { AssistantMode, AssistantOutcome } from '../types';
import { useTranslation } from '../context/I18nContext';

interface ModeBadgeProps {
  mode: AssistantMode;
  outcome?: AssistantOutcome;
  /** When true, render inline next to an answer (compact). */
  compact?: boolean;
}

interface ModeMeta {
  label: string;
  icon: React.ElementType;
  cls: string;
}

const buildMeta = (t: (k: string) => string): Record<AssistantMode, ModeMeta> => ({
  FULL_CONTEXT: {
    label: t('modes.FULL_CONTEXT'),
    icon: Layers,
    cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30',
  },
  DOS_RAG: {
    label: t('modes.DOS_RAG'),
    icon: Search,
    cls: 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30',
  },
  FALLBACK: {
    label: t('modes.FALLBACK'),
    icon: ShieldAlert,
    cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30',
  },
});

export const ModeBadge: React.FC<ModeBadgeProps> = ({ mode, outcome, compact = false }) => {
  const { t } = useTranslation();
  const META = buildMeta(t);
  const meta = META[mode] ?? META.FALLBACK;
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
        <span className="ml-1 text-slate-300/80 normal-case">· {t(`outcomes.${outcome}`, outcome)}</span>
      ) : null}
    </span>
  );
};

export const NoDataBanner: React.FC = () => {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      data-testid="no-data-banner"
      className="mt-3 flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-amber-200 text-sm"
    >
      <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
      <div>
        <div className="font-semibold">{t('noData.title')}</div>
        <div className="text-xs text-amber-300/80 mt-0.5">
          {t('noData.detail')}
        </div>
      </div>
    </div>
  );
};

export default ModeBadge;