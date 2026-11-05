import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Cpu,
  Database,
  ArrowUpRight,
  Bot,
} from 'lucide-react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Cell,
} from 'recharts';
import {
  dashboardAPI,
  knowledgeBaseAPI,
  getErrorMessage,
  type KBSessionListItem,
  type KBSessionStats,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';

interface AssistantUsageData {
  total_queries: number;
  active_users: number;
  queries_per_day: { date: string; count: number }[];
}

const computeDefaultRange = (): { from: string; to: string } => {
  const today = new Date();
  const from = new Date(today);
  from.setUTCDate(from.getUTCDate() - 6);
  return {
    from: from.toISOString().slice(0, 10),
    to: today.toISOString().slice(0, 10),
  };
};

const AssistantUsageBlock: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const range = useMemo(computeDefaultRange, []);
  const [data, setData] = useState<AssistantUsageData | null>(null);
  const [period, setPeriod] = useState<{ from: string; to: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await dashboardAPI.getQuality({
          from_date: range.from,
          to_date: range.to,
          include_test: false,
        });
        if (cancelled) return;
        setData({
          total_queries: res.data.usage.total_queries,
          active_users: res.data.usage.active_users,
          queries_per_day: res.data.usage.queries_per_day || [],
        });
        const p = res.data.period || null;
        setPeriod(p ? { from: String(p.from).slice(0, 10), to: String(p.to).slice(0, 10) } : range);
      } catch (e) {
        if (!cancelled) {
          setError(getErrorMessage(e, t('common.error')));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const days = useMemo(() => {
    const map = new Map((data?.queries_per_day || []).map((r) => [r.date.slice(0, 10), r.count]));
    const out: { date: string; count: number }[] = [];
    try {
      const s = new Date((period?.from || range.from) + 'T00:00:00');
      const e = new Date((period?.to || range.to) + 'T00:00:00');
      for (let d = new Date(s); d <= e && out.length <= 62; d.setDate(d.getDate() + 1)) {
        const p = (n: number) => String(n).padStart(2, '0');
        const key = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
        out.push({ date: key, count: map.get(key) ?? 0 });
      }
    } catch {
      return data?.queries_per_day || [];
    }
    return out;
  }, [data, period, range]);

  const fmtDay = (iso: string) => {
    const d = new Date(iso + 'T00:00:00');
    if (Number.isNaN(d.getTime())) return iso.slice(5);
    const p = (n: number) => String(n).padStart(2, '0');
    return `${p(d.getDate())}/${p(d.getMonth() + 1)}`;
  };

  const periodLabel = period || range;
  const fmtFullDay = (iso: string) => {
    const d = new Date(iso + 'T00:00:00');
    if (Number.isNaN(d.getTime())) return iso;
    const p = (n: number) => String(n).padStart(2, '0');
    return `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()}`;
  };

  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h2 className="text-lg font-bold text-white">
            {t('dashboard.assistantUsageTitle')}
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            {t('dashboard.assistantUsagePeriod')}
          </p>
        </div>
        <Link
          to="/quality"
          className="text-[11px] text-blue-400 hover:underline flex items-center gap-1 font-semibold"
        >
          {t('dashboard.assistantUsageMore')} <ArrowUpRight className="w-3 h-3" />
        </Link>
      </div>

      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-xs text-rose-300">
          {error}
        </div>
      )}

      <p className="text-sm text-slate-300 bg-slate-900 border border-slate-800 rounded-xl px-4 py-3">
        {loading || !data ? '...' : `${data.total_queries.toLocaleString('vi-VN')} lượt hỏi · ${data.active_users.toLocaleString('vi-VN')} người dùng · ${fmtFullDay(periodLabel.from)} → ${fmtFullDay(periodLabel.to)}`}
      </p>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        <h3 className="text-sm font-bold text-slate-100 mb-2">Lượt hỏi theo ngày</h3>
        {data && days.length > 0 ? (
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={days}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis
                dataKey="date"
                tick={{ fill: '#64748b', fontSize: 10 }}
                tickFormatter={(v: string) => fmtDay(v)}
                interval="preserveStartEnd"
              />
              <YAxis tick={{ fill: '#64748b', fontSize: 10 }} width={36} allowDecimals={false} label={{ value: 'lượt hỏi', angle: -90, position: 'insideLeft', fill: '#64748b', fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', borderRadius: 8, fontSize: 12 }}
                labelStyle={{ color: '#94a3b8' }}
                itemStyle={{ color: '#60a5fa' }}
                labelFormatter={(v: string) => fmtFullDay(String(v).slice(0, 10))}
              />
              <Bar
                dataKey="count"
                name="Lượt hỏi"
                fill="#3b82f6"
                onClick={(d) => { const day = (d as { date?: string })?.date; if (day) navigate(`/quality?day=${String(day).slice(0, 10)}`); }}
                cursor="pointer"
              >
                {days.map((d) => (
                  <Cell key={d.date} fill={d.count === 0 ? '#334155' : '#3b82f6'} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        ) : (
          <p className="text-slate-500 text-xs">
            {loading ? t('common.loading') : t('dashboard.assistantUsageEmpty')}
          </p>
        )}
      </div>
    </section>
  );
};

export const Dashboard: React.FC = () => {
  const { t } = useTranslation();
  const [sessions, setSessions] = useState<KBSessionListItem[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string>('');
  const [stats, setStats] = useState<KBSessionStats | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const loadSessions = async () => {
      try {
        const res = await knowledgeBaseAPI.sessions();
        const list = res.data || [];
        setSessions(list);
        const current = list.find((s) => s.status === 'Current') || list[0];
        if (current) setSelectedSessionId(current.id);
      } catch (err) {
        console.error('Failed to load data sessions', err);
      }
    };
    loadSessions();
  }, []);

  useEffect(() => {
    let cancelled = false;
    const loadStats = async () => {
      setLoading(true);
      try {
        const res = await knowledgeBaseAPI.sessionStats(selectedSessionId || null);
        if (!cancelled) setStats(res.data);
      } catch (err) {
        console.error('Failed to load session stats', err);
        if (!cancelled) setStats(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    loadStats();
    return () => { cancelled = true; };
  }, [selectedSessionId]);

  const selectedSession = sessions.find((s) => s.id === selectedSessionId) || null;
  const isCurrent = selectedSession?.status === 'Current';

  return (
    <div className="space-y-8">
      {}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('dashboard.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('dashboard.subtitle')}</p>
        </div>
        <label className="flex flex-col gap-1">
          <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
            {t('dashboard.sessionLabel', 'Phiên bản dữ liệu')}
          </span>
          <select
            value={selectedSessionId}
            onChange={(e) => setSelectedSessionId(e.target.value)}
            className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-300 focus:outline-none"
          >
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {t('dashboard.sessionOption', {
                  no: String(s.session_no),
                  name: s.session_name || s.filename,
                })}
                {s.status === 'Current' ? ` — ${t('dashboard.sessionCurrent', 'Hiện tại')}` : ''}
              </option>
            ))}
          </select>
        </label>
      </div>

      {selectedSession && (
        <p className="text-[11px] text-slate-500">
          {t('dashboard.sessionScopeHint', 'Số liệu dưới đây chỉ tính phiên bản đang chọn.')}
          {' '}
          {isCurrent
            ? t('dashboard.sessionCurrent', 'Hiện tại')
            : t('dashboard.sessionHistorical', 'Lịch sử')}
        </p>
      )}

      {}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricProducts')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-blue-500/10 text-blue-400 flex items-center justify-center">
              <Cpu className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !stats ? '...' : (stats.products || 0).toLocaleString('vi-VN')}
          </div>
          <p className="text-[11px] text-slate-500">
            {stats
              ? `${(stats.variants || 0).toLocaleString('vi-VN')} biến thể · ${t('dashboard.sessionOnly', 'thuộc phiên đã chọn')}`
              : '—'}
          </p>
          <Link to="/products" className="text-[11px] text-blue-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.manageCatalog')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricCategories')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-cyan-500/10 text-cyan-400 flex items-center justify-center">
              <Database className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !stats ? '...' : (stats.categories || 0).toLocaleString('vi-VN')}
          </div>
          <p className="text-[11px] text-slate-500">
            {t('dashboard.sessionOnly', 'thuộc phiên đã chọn')}
          </p>
          <Link to="/categories" className="text-[11px] text-cyan-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.viewCategories')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>

        <div className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.metricDocuments')}
            </span>
            <div className="w-8 h-8 rounded-lg bg-purple-500/10 text-purple-400 flex items-center justify-center">
              <Bot className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !stats ? '...' : (stats.documents || 0).toLocaleString('vi-VN')}
          </div>
          <p className="text-[11px] text-slate-500">
            {stats
              ? `${(stats.price_lists || 0).toLocaleString('vi-VN')} bảng giá · ${t('dashboard.sessionOnly', 'thuộc phiên đã chọn')}`
              : '—'}
          </p>
          <Link to="/documents" className="text-[11px] text-purple-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.manageDocuments')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>
      </div>

      <AssistantUsageBlock />
    </div>
  );
};
