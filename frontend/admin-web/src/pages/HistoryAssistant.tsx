
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  History as HistoryIcon,
  ChevronRight,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Search,
} from 'lucide-react';
import { historyAPI, getErrorMessage } from '../services/api';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import type { MessageListItem, AssistantOutcome } from '../types';

function isAssistantOutcome(value: unknown): value is AssistantOutcome {
  return value === 'OK'
    || value === 'CORRECTED'
    || value === 'FALLBACK'
    || value === 'NO_DATA'
    || value === 'NEEDS_CLARIFICATION';
}

const outcomeBadge = (
  outcome: AssistantOutcome | null,
  t: (k: string, fb?: string) => string,
): React.ReactNode => {
  if (!outcome) return null;
  const labels: Record<AssistantOutcome, string> = {
    OK: 'OK',
    CORRECTED: t('historyAssistant.outcomeCorrected'),
    FALLBACK: t('historyAssistant.outcomeFallback'),
    NO_DATA: t('historyAssistant.outcomeNoData'),
    NEEDS_CLARIFICATION: t('historyAssistant.outcomeNeedsClarification'),
  };
  const clsMap: Record<AssistantOutcome, string> = {
    OK: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    CORRECTED: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    FALLBACK: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    NO_DATA: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
    NEEDS_CLARIFICATION: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
  };
  const iconMap: Record<AssistantOutcome, React.ReactNode> = {
    OK: <CheckCircle2 className="w-3 h-3" />,
    CORRECTED: <CheckCircle2 className="w-3 h-3" />,
    FALLBACK: <AlertTriangle className="w-3 h-3" />,
    NO_DATA: <AlertTriangle className="w-3 h-3" />,
    NEEDS_CLARIFICATION: <AlertTriangle className="w-3 h-3" />,
  };
  const label = labels[outcome];
  const cls = clsMap[outcome];
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border ${cls}`}>
      {iconMap[outcome]}{label}
    </span>
  );
};

const fmtTime = (iso: string | null): string => {
  if (!iso) return '';
  try {
    const d = new Date(iso);
    return d.toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' });
  } catch {
    return iso;
  }
};

export const HistoryAssistant: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [items, setItems] = useState<MessageListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');

  const canSeeAll = user?.role === 'SALES_MANAGER' || user?.role === 'SYSTEM_ADMIN';
  const canTrace = canSeeAll;

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    // Backend gates this endpoint by role: SALES (own), SALES_MANAGER
    // and SYSTEM_ADMIN see all rows. We still check on the client so
    // the UI can render an empty state if the role lacks the data.
    historyAPI.list(100)
      .then((res) => {
        if (cancelled) return;
        setItems(res.data.items || []);
        setTotal(res.data.total || 0);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(getErrorMessage(err, t('historyAssistant.fallbackError')));
        setItems([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [t]);

  const filtered = items.filter((item) => {
    if (!filter.trim()) return true;
    const q = filter.toLowerCase();
    return (
      (item.query || '').toLowerCase().includes(q) ||
      (item.content || '').toLowerCase().includes(q) ||
      (item.username || '').toLowerCase().includes(q)
    );
  });

  const openTrace = (mid: string) => {
    if (!canTrace) {
      alert(t('historyAssistant.traceGateAlert'));
      return;
    }
    // Admin history was relocated from the Sales Portal; the trace
    // route moved with it. Old Sales paths (/history/:id) now
    // redirect to the assistant page, so the admin trace must use
    // /history-assistant/:id.
    navigate(`/history-assistant/${mid}`);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-emerald-600 to-teal-500 flex items-center justify-center shadow-lg shadow-emerald-500/20">
            <HistoryIcon className="w-5 h-5 text-white" />
          </div>
          <div>
            <h1 className="text-2xl font-extrabold text-white tracking-tight">{t('historyAssistant.title')}</h1>
            <p className="text-sm text-slate-400">
              {canSeeAll
                ? t('historyAssistant.subtitleAll', 'Xem tất cả {n} câu trả lời của đội ngũ sales').replace('{n}', String(total))
                : t('historyAssistant.subtitleOwn', '{n} câu trả lời gần nhất của bạn').replace('{n}', String(total))}
            </p>
          </div>
        </div>
        <div className="relative">
          <input
            type="text"
            placeholder={t('historyAssistant.searchPlaceholder')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="w-72 pl-9 pr-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
        </div>
      </div>

      {loading && (
        <div className="text-center py-12 text-slate-400">
          <Clock className="w-5 h-5 inline-block animate-spin mr-2" /> {t('historyAssistant.loading')}
        </div>
      )}

      {error && (
        <div className="bg-rose-500/10 border border-rose-500/30 text-rose-300 rounded-lg p-4 text-sm">
          {error}
        </div>
      )}

      {!loading && !error && filtered.length === 0 && (
        <div className="text-center py-16 text-slate-500 bg-slate-900 border border-slate-800 rounded-xl">
          <HistoryIcon className="w-12 h-12 mx-auto mb-3 opacity-30" />
          <p>{t('historyAssistant.empty')}</p>
        </div>
      )}

      {!loading && !error && filtered.length > 0 && (
        <div className="space-y-2">
          {filtered.map((item) => (
            <button
              key={item.message_id}
              onClick={() => openTrace(item.message_id)}
              className="w-full text-left bg-slate-900 hover:bg-slate-800 border border-slate-800 hover:border-emerald-500/40 rounded-lg p-4 transition-all group"
            >
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-2 flex-wrap">
                    {outcomeBadge(
                      isAssistantOutcome(item.outcome) ? item.outcome : null,
                      t,
                    )}
                    <span className="text-xs text-slate-500">
                      {fmtTime(item.created_at)}
                    </span>
                    {canSeeAll && (
                      <span className="text-xs text-slate-400 bg-slate-800 px-2 py-0.5 rounded">
                        {item.username}
                      </span>
                    )}
                    {item.has_citations && (
                      <span className="text-[11px] text-cyan-300 bg-cyan-500/10 px-2 py-0.5 rounded border border-cyan-500/30">
                        {t('historyAssistant.badgeCited')}
                      </span>
                    )}
                    {item.has_feedback && (
                      <span className={`text-[11px] px-2 py-0.5 rounded border ${
                        item.feedback_rating === 'up'
                          ? 'text-emerald-300 bg-emerald-500/10 border-emerald-500/30'
                          : 'text-rose-300 bg-rose-500/10 border-rose-500/30'
                      }`}>
                        {item.feedback_rating === 'up' ? '👍' : '👎'}
                      </span>
                    )}
                  </div>
                  <div className="text-sm text-slate-300 mb-1">
                    <span className="text-slate-500">{t('historyAssistant.labelQuery')}:</span>{' '}
                    <span className="font-medium">
                      {item.query ? (item.query.length > 120 ? `${item.query.slice(0, 120)}…` : item.query) : `(${t('historyAssistant.empty')})`}
                    </span>
                  </div>
                  <div className="text-sm text-slate-400">
                    <span className="text-slate-500">{t('historyAssistant.labelAnswer')}:</span>{' '}
                    <span>
                      {item.content ? (item.content.length > 200 ? `${item.content.slice(0, 200)}…` : item.content) : `(${t('historyAssistant.empty')})`}
                    </span>
                  </div>
                </div>
                <ChevronRight className="w-5 h-5 text-slate-500 group-hover:text-emerald-400 transition-colors flex-shrink-0 mt-2" />
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

export default HistoryAssistant;
