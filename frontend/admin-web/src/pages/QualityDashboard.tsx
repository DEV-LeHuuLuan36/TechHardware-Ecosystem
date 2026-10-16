                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          
import React, { useEffect, useState } from 'react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts';
import {
  Activity, BarChart2, Clock, Database, FileCheck, FileX,
  Filter, MessageSquare, RefreshCw, ThumbsDown, ThumbsUp, TrendingUp,
  Download, AlertCircle, ChevronRight,
} from 'lucide-react';
import {
  dashboardAPI,
  getErrorMessage,
  type QualityDashboardData,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';

interface Props {}

function fmtPct(v: number): string {
  return `${(v * 100).toFixed(1)}%`;
}
function fmtMs(v: number): string {
  const s = v / 1000;
  return s < 1
    ? `${v}ms`
    : `${s.toFixed(1)}s`;
}
function fmtNum(v: number): string {
  return v.toLocaleString('vi-VN');
}

                                                                           
// MetricCard — reusable summary tile
                                                                           
interface MetricCardProps {
  icon: React.ReactNode;
  label: string;
  value: string;
  sub?: string;
  highlight?: boolean;
}

function MetricCard({ icon, label, value, sub, highlight }: MetricCardProps) {
  return (
    <div className={`rounded-xl p-4 flex flex-col gap-1.5 border ${
      highlight
        ? 'bg-blue-950/60 border-blue-800/50'
        : 'bg-slate-900 border-slate-800'
    }`}>
      <div className="flex items-center gap-2 text-slate-400 text-xs font-semibold uppercase tracking-wider">
        {icon}
        {label}
      </div>
      <div className={`text-2xl font-bold ${highlight ? 'text-blue-300' : 'text-white'}`}>
        {value}
      </div>
      {sub && (
        <div className="text-slate-500 text-xs">{sub}</div>
      )}
    </div>
  );
}

                                                                           
// Group header
                                                                           
function GroupHeader({ icon, title }: { icon: React.ReactNode; title: string }) {
  return (
    <div className="flex items-center gap-2 mb-3">
      {icon}
      <h2 className="text-sm font-bold text-slate-200 uppercase tracking-wide">{title}</h2>
    </div>
  );
}

                                                                           
// Content type breakdown table
                                                                           
function ContentTypeTable({ rows }: {
  rows: QualityDashboardData['ai_edit']['by_content_type'];
}) {
  if (!rows || rows.length === 0) {
    return <p className="text-slate-500 text-xs">Chưa có dữ liệu nội dung.</p>;
  }
  const labels: Record<string, string> = {
    customer_reply: 'Thư trả lời khách',
    quote_email: 'Báo giá sỉ',
    cskh_script: 'Kịch bản CSKH',
    marketing_post: 'Bài marketing',
    marketing_description: 'Mô tả sản phẩm',
  };
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-slate-500 border-b border-slate-800">
            <th className="text-left py-2 pr-4 font-medium">Loại nội dung</th>
            <th className="text-right py-2 px-2 font-medium">Tổng</th>
            <th className="text-right py-2 px-2 font-medium">Đã sửa</th>
            <th className="text-right py-2 pl-2 font-medium">Tỷ lệ sửa</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.content_type} className="border-b border-slate-800/60">
              <td className="py-2 pr-4 text-slate-300">
                {labels[r.content_type] ?? r.content_type}
              </td>
              <td className="py-2 px-2 text-right text-slate-400">{r.total}</td>
              <td className="py-2 px-2 text-right text-slate-400">{r.edited_count}</td>
              <td className="py-2 pl-2 text-right">
                <span className={`font-semibold ${r.edit_rate > 0.3 ? 'text-amber-400' : 'text-emerald-400'}`}>
                  {fmtPct(r.edit_rate)}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

                                                                           
// NO_DATA top-10 list
                                                                           
function NoDataList({ rows }: { rows: QualityDashboardData['data_quality']['top_no_data_queries'] }) {
  if (!rows || rows.length === 0) {
    return <p className="text-slate-500 text-xs">Không có câu hỏi NO_DATA trong kỳ.</p>;
  }
  return (
    <ul className="space-y-1.5">
      {rows.map((item, i) => (
        <li key={i} className="flex items-start gap-2 text-xs">
          <span className="shrink-0 w-5 h-5 rounded-full bg-amber-900/40 text-amber-400 flex items-center justify-center text-[10px] font-bold mt-0.5">
            {i + 1}
          </span>
          <span className="text-slate-400 line-clamp-2 flex-1">{item.query}</span>
          <span className="shrink-0 text-amber-500 font-mono">{item.count}×</span>
        </li>
      ))}
    </ul>
  );
}

                                                                           
// Main component
                                                                           
export function QualityDashboard(_props: Props) {
  const { t } = useTranslation();
  const [data, setData] = useState<QualityDashboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Filter state — defaults: last 7 days, exclude test data
  const [fromDate, setFromDate] = React.useState<string>('');
  const [toDate, setToDate] = React.useState<string>('');
  const [includeTest, setIncludeTest] = React.useState(false);

  // Build ISO strings for default 7-day window
  useEffect(() => {
    const now = new Date();
    const sevenDaysAgo = new Date(now);
    sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 7);
    const fmt = (d: Date) => d.toISOString().slice(0, 16);
    setToDate(fmt(now));
    setFromDate(fmt(sevenDaysAgo));
  }, []);

  const fetchData = React.useCallback(async () => {
    if (!fromDate || !toDate) return;
    setLoading(true);
    setError(null);
    try {
      const params = {
        from_date: fromDate,
        to_date: toDate,
        include_test: includeTest,
      };
      const resp = await dashboardAPI.getQuality(params);
      setData(resp.data);
    } catch (err: any) {
      const msg = getErrorMessage(err, t('quality.loadError'));
      if (err?.response?.status === 403) {
        setError(t('quality.forbidden'));
      } else {
        setError(msg);
      }
    } finally {
      setLoading(false);
    }
  }, [fromDate, toDate, includeTest]);

  useEffect(() => {
    if (fromDate && toDate) fetchData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleApply = () => { fetchData(); };

  const handleExportExcel = async () => {
    try {
      const resp = await dashboardAPI.exportExcel({ from_date: fromDate, to_date: toDate, include_test: includeTest });
      const url = window.URL.createObjectURL(new Blob([resp.data]));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'quality_dashboard.xlsx';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch {
      alert(t('quality.exportError'));
    }
  };

  // TTFT availability note
  const ttftNote = data?.performance.ttft_available
    ? t('quality.ttftValue', { p50: fmtMs(data.performance.ttft_p50_ms ?? 0), p95: fmtMs(data.performance.ttft_p95_ms ?? 0) })
    : t('quality.ttftUnavailable');

  return (
    <div className="space-y-6">

      {/* Page header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">{t('quality.title')}</h1>
          <p className="text-slate-400 text-sm mt-1">{t('quality.subtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={handleExportExcel}
            disabled={!data}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-700 hover:bg-blue-600 disabled:opacity-40 text-white text-sm font-semibold transition-colors"
          >
            <Download className="w-4 h-4" />
            {t('quality.exportExcel')}
          </button>
          <button
            onClick={fetchData}
            disabled={loading || !fromDate || !toDate}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white text-sm font-semibold transition-colors border border-slate-700"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            {t('quality.refresh')}
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-end gap-4 p-4 bg-slate-900 border border-slate-800 rounded-xl">
        <div className="flex flex-col gap-1.5">
          <label className="text-xs text-slate-400 font-medium">
            <Filter className="w-3.5 h-3.5 inline mr-1" />
            {t('quality.fromDate')}
          </label>
          <input
            type="datetime-local"
            value={fromDate}
            onChange={(e) => setFromDate(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-600"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="text-xs text-slate-400 font-medium">{t('quality.toDate')}</label>
          <input
            type="datetime-local"
            value={toDate}
            onChange={(e) => setToDate(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-600"
          />
        </div>
        <div className="flex items-center gap-2 pb-0.5">
          <input
            type="checkbox"
            id="include-test"
            checked={includeTest}
            onChange={(e) => setIncludeTest(e.target.checked)}
            className="w-4 h-4 accent-blue-500"
          />
          <label htmlFor="include-test" className="text-sm text-slate-400 select-none cursor-pointer">
            {t('quality.includeTest')}
          </label>
        </div>
        <button
          onClick={handleApply}
          disabled={loading || !fromDate || !toDate}
          className="px-5 py-2 rounded-lg bg-blue-700 hover:bg-blue-600 disabled:opacity-40 text-white text-sm font-semibold transition-colors"
        >
          {t('quality.apply')}
        </button>
        {data && (
          <p className="text-xs text-slate-500 ml-auto pb-0.5">
            Kỳ: {new Date(data.period.from).toLocaleString('vi-VN')} → {new Date(data.period.to).toLocaleString('vi-VN')}
          </p>
        )}
      </div>

      {/* Error state */}
      {error && (
        <div className="flex items-center gap-3 p-4 bg-rose-950/50 border border-rose-900 rounded-xl text-rose-300 text-sm">
          <AlertCircle className="w-5 h-5 shrink-0" />
          {error}
        </div>
      )}

      {/* Loading skeleton */}
      {loading && !data && (
        <div className="flex items-center justify-center py-16">
          <RefreshCw className="w-8 h-8 text-blue-500 animate-spin" />
        </div>
      )}

      {data && (
        <>
          {/* ── Group 1: Usage ───────────────────────────────────────── */}
          <section>
            <GroupHeader icon={<Activity className="w-4 h-4 text-blue-400" />} title={t('quality.g1Usage')} />
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-4">
              <MetricCard
                icon={<MessageSquare className="w-3.5 h-3.5" />}
                label={t('quality.usageTotal')}
                value={fmtNum(data.usage.total_queries)}
              />
              <MetricCard
                icon={<Activity className="w-3.5 h-3.5" />}
                label={t('quality.usageActiveUsers')}
                value={fmtNum(data.usage.active_users)}
              />
              <MetricCard
                icon={<TrendingUp className="w-3.5 h-3.5" />}
                label={t('quality.usageAvgPerDay')}
                value={fmtNum(
                  data.usage.queries_per_day.length > 0
                    ? data.usage.total_queries / data.usage.queries_per_day.length
                    : 0,
                )}
                sub={t('quality.usageAvgPerDaySub')}
              />
              <MetricCard
                icon={<Clock className="w-3.5 h-3.5" />}
                label={t('quality.usageDays')}
                value={String(data.usage.queries_per_day.length)}
              />
            </div>
            {/* Queries per day chart */}
            {data.usage.queries_per_day.length > 0 ? (
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
                <p className="text-xs text-slate-500 mb-3 font-medium">{t('quality.usageChartTitle')}</p>
                <ResponsiveContainer width="100%" height={200}>
                  <LineChart data={data.usage.queries_per_day}>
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
                      name="Truy vấn"
                      stroke="#3b82f6"
                      strokeWidth={2}
                      dot={false}
                      activeDot={{ r: 4, fill: '#3b82f6' }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="text-slate-500 text-xs">Không có dữ liệu truy vấn trong kỳ.</p>
            )}
          </section>

          {/* ── Group 2: Quality ──────────────────────────────────────── */}
          <section>
            <GroupHeader icon={<BarChart2 className="w-4 h-4 text-emerald-400" />} title={t('quality.g2Quality')} />
            <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
              <MetricCard
                icon={<MessageSquare className="w-3.5 h-3.5" />}
                label={t('quality.qualityCitation')}
                value={fmtPct(data.quality.citation_rate)}
                sub={`(${fmtNum(Math.round(data.quality.citation_rate * data.usage.total_queries))} / ${fmtNum(data.usage.total_queries)} truy vấn)`}
                highlight={data.quality.citation_rate >= 0.95}
              />
              <MetricCard
                icon={<ThumbsUp className="w-3.5 h-3.5" />}
                label={t('quality.qualityPositive')}
                value={fmtPct(data.quality.positive_feedback_rate)}
                sub={`(${fmtNum(data.quality.total_with_feedback)} có đánh giá)`}
              />
              <MetricCard
                icon={<ThumbsDown className="w-3.5 h-3.5" />}
                label={t('quality.qualityNoData')}
                value={fmtPct(data.quality.no_data_rate)}
                sub={t('quality.qualityNoDataSub')}
              />
              <MetricCard
                icon={<TrendingUp className="w-3.5 h-3.5" />}
                label={t('quality.qualityCorrected')}
                value={fmtPct(data.quality.corrected_rate)}
                sub={t('quality.qualityCorrectedSub')}
              />
              <MetricCard
                icon={<Activity className="w-3.5 h-3.5" />}
                label={t('quality.qualityAiUsage')}
                value={fmtPct(
                  (data.usage.total_queries - Math.round(data.quality.no_data_rate * data.usage.total_queries))
                    / (data.usage.total_queries || 1),
                )}
                sub={t('quality.qualityAiUsageSub')}
              />
            </div>
          </section>

          {/* ── Group 3: Performance ─────────────────────────────────── */}
          <section>
            <GroupHeader icon={<Clock className="w-4 h-4 text-amber-400" />} title={t('quality.g3Perf')} />
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              <MetricCard
                icon={<Clock className="w-3.5 h-3.5" />}
                label={t('quality.perfP50')}
                value={fmtMs(data.performance.latency_p50_ms)}
              />
              <MetricCard
                icon={<Clock className="w-3.5 h-3.5" />}
                label={t('quality.perfP95')}
                value={fmtMs(data.performance.latency_p95_ms)}
              />
              <MetricCard
                icon={<Activity className="w-3.5 h-3.5" />}
                label={t('quality.perfContext')}
                value={`${(data.performance.context_utilisation * 100).toFixed(1)}%`}
                sub={t('quality.perfContextSub', {
                  budget: data.performance.b_eff.toLocaleString('vi-VN'),
                  used: Math.round(data.performance.context_utilisation * data.performance.b_eff).toLocaleString('vi-VN'),
                })}
              />
              <MetricCard
                icon={<AlertCircle className="w-3.5 h-3.5" />}
                label={t('quality.perfTtft')}
                value={data.performance.ttft_available ? fmtMs(data.performance.ttft_p50_ms ?? 0) : 'N/A'}
                sub={ttftNote}
              />
            </div>
          </section>

          {/* ── Group 4: Data Quality ────────────────────────────────── */}
          <section>
            <GroupHeader icon={<Database className="w-4 h-4 text-rose-400" />} title={t('quality.g4Data')} />
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="grid grid-cols-2 gap-4">
                <MetricCard
                  icon={<FileCheck className="w-3.5 h-3.5" />}
                  label={t('quality.dataPending')}
                  value={fmtNum(data.data_quality.pending_approval_docs)}
                  sub={t('quality.dataPendingSub')}
                />
                <MetricCard
                  icon={<FileX className="w-3.5 h-3.5" />}
                  label={t('quality.dataExpired')}
                  value={fmtNum(data.data_quality.expired_superseded_docs)}
                  sub={t('quality.dataExpiredSub')}
                />
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
                <p className="text-xs text-slate-400 font-medium mb-3 flex items-center gap-1.5">
                  <AlertCircle className="w-3.5 h-3.5 text-amber-500" />
                  Top câu hỏi NO_DATA (cần bổ sung tài liệu)
                </p>
                <NoDataList rows={data.data_quality.top_no_data_queries} />
              </div>
            </div>
          </section>

          {                                                                }
          <section>
            <GroupHeader icon={<ChevronRight className="w-4 h-4 text-cyan-400" />} title={t('quality.g5Feedback')} />
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <MetricCard
                icon={<MessageSquare className="w-3.5 h-3.5" />}
                label={t('quality.feedbackTotalLabel', 'Tổng câu trả lời đã đánh giá')}
                value={fmtNum(data.sales_feedback.total_ratings)}
                sub={t('quality.feedbackTotalSub', 'Số câu trả lời của trợ lý có đánh giá 👍/👎 trong khoảng thời gian đang chọn.')}
              />
              <MetricCard
                icon={<ThumbsUp className="w-3.5 h-3.5" />}
                label={t('quality.feedbackUsefulLabel', 'Đánh giá hữu ích')}
                value={fmtNum(data.sales_feedback.useful_count)}
              />
              <MetricCard
                icon={<ThumbsDown className="w-3.5 h-3.5" />}
                label={t('quality.feedbackNotUsefulLabel', 'Đánh giá chưa hữu ích')}
                value={fmtNum(data.sales_feedback.not_useful_count)}
              />
            </div>
            <div className="mt-4 grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-1.5">
                <div className="text-xs text-slate-400 font-semibold uppercase tracking-wider">
                  {t('quality.feedbackRateLabel', 'Tỷ lệ hữu ích')}
                </div>
                {data.sales_feedback.total_ratings === 0 ? (
                  <div className="text-slate-500 text-sm italic">
                    {t('quality.feedbackEmpty', 'Chưa có đánh giá')}
                  </div>
                ) : (
                  <div className="text-2xl font-bold text-emerald-300">
                    {fmtPct(data.sales_feedback.useful_rate)}
                  </div>
                )}
                <div className="text-[11px] text-slate-500">
                  {t('quality.feedbackRateSub', 'Tính bằng: hữu ích / (hữu ích + chưa hữu ích) × 100%')}
                </div>
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 text-xs text-slate-400 leading-relaxed">
                {t(
                  'quality.feedbackNote',
                  'Đánh giá do nhân viên Sales thực hiện sau khi đọc câu trả lời; không tương đương với tỷ lệ câu trả lời đúng. Số lần sửa bản nháp nội dung không được tính vào chỉ số này.',
                )}
              </div>
            </div>
          </section>

          {/* Footnote */}
          <p className="text-xs text-slate-600 text-center border-t border-slate-800 pt-4">
            Tỷ lệ có căn cứ = có citation / số câu trả lời ≠ Không đủ dữ liệu &nbsp;·&nbsp;
            Độ trễ p50/p95 chỉ tính câu trả lời thành công &nbsp;·&nbsp;
            Ngân sách ngữ cảnh: {data.performance.b_eff.toLocaleString('vi-VN')} token
          </p>
        </>
      )}
    </div>
  );
}

export default QualityDashboard;
