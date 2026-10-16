import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Cpu,
  Database,
  ArrowUpRight,
  Bot,
  MessageSquare,
  Users,
  TrendingUp,
  Calendar,
} from 'lucide-react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import {
  productsAPI,
  categoriesAPI,
  documentsAPI,
  dashboardAPI,
  getErrorMessage,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';

interface AssistantUsageData {
  total_queries: number;
  active_users: number;
  queries_per_day: { date: string; count: number }[];
}

const computeDefaultRange = (): { from: string; to: string } => {
  // 7 days window ending today (UTC dates; the dashboard recomputes on the
  // backend using the configured timezone, so this is just a hint).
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
  const [data, setData] = useState<AssistantUsageData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const range = computeDefaultRange();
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

  const daysWithData = data?.queries_per_day.length ?? 0;
  const avgPerActiveDay = data && daysWithData > 0
    ? Math.round(data.total_queries / daysWithData)
    : 0;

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

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.assistantTotalQueries')}
            </span>
            <MessageSquare className="w-3.5 h-3.5 text-blue-400" />
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !data ? '...' : data.total_queries.toLocaleString('vi-VN')}
          </div>
        </div>
        <div className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.assistantActiveUsers')}
            </span>
            <Users className="w-3.5 h-3.5 text-cyan-400" />
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !data ? '...' : data.active_users.toLocaleString('vi-VN')}
          </div>
        </div>
        <div className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.assistantAvgPerDay')}
            </span>
            <TrendingUp className="w-3.5 h-3.5 text-emerald-400" />
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading || !data ? '...' : avgPerActiveDay.toLocaleString('vi-VN')}
          </div>
        </div>
        <div className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
              {t('dashboard.assistantDaysWithData')}
            </span>
            <Calendar className="w-3.5 h-3.5 text-purple-400" />
          </div>
          <div className="text-2xl font-extrabold text-white">
            {loading ? '...' : daysWithData.toLocaleString('vi-VN')}
          </div>
        </div>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        {data && data.queries_per_day.length > 0 ? (
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={data.queries_per_day}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis
                dataKey="date"
                tick={{ fill: '#64748b', fontSize: 10 }}
                tickFormatter={(v: string) => v.slice(5)}
              />
              <YAxis tick={{ fill: '#64748b', fontSize: 10 }} width={36} />
              <Tooltip
                contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', borderRadius: 8, fontSize: 12 }}
                labelStyle={{ color: '#94a3b8' }}
                itemStyle={{ color: '#60a5fa' }}
              />
              <Line
                type="monotone"
                dataKey="count"
                name="Lượt hỏi"
                stroke="#3b82f6"
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 4, fill: '#3b82f6' }}
              />
            </LineChart>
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
  const [stats, setStats] = useState({
    products: 0,
    categories: 0,
    documents: 0,
  });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchDashboardData = async () => {
      try {
        const [prodRes, catRes, docRes] = await Promise.all([
          productsAPI.list({ page_size: 1 }),
          categoriesAPI.list(),
          documentsAPI.list(),
        ]);

        setStats({
          products: prodRes.data.total || 0,
          categories: catRes.data?.length || 0,
          documents: docRes.data?.length || 0,
        });
      } catch (err) {
        console.error('Failed to load dashboard metrics', err);
      } finally {
        setLoading(false);
      }
    };
    fetchDashboardData();
  }, []);

  return (
    <div className="space-y-8">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">
          {t('dashboard.title')}
        </h1>
        <p className="text-xs text-slate-400 mt-1">{t('dashboard.subtitle')}</p>
      </div>

      {/* Metrics Row */}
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
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.products}</div>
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
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.categories}</div>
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
          <div className="text-2xl font-extrabold text-white">{loading ? '...' : stats.documents}</div>
          <Link to="/documents" className="text-[11px] text-purple-400 hover:underline flex items-center gap-1 font-semibold">
            {t('dashboard.manageDocuments')} <ArrowUpRight className="w-3 h-3" />
          </Link>
        </div>
      </div>

      <AssistantUsageBlock />
    </div>
  );
};
