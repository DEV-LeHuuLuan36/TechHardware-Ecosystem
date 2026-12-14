import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Cell,
} from 'recharts';
import {
  Activity, AlertCircle, Clock, Database, Download, FileImage, Filter,
  MessageSquare, RefreshCw, ThumbsDown, ThumbsUp, X,
} from 'lucide-react';
import {
  dashboardAPI, historyAPI, feedbackAPI, getErrorMessage,
  type QualityDashboardData,
} from '../services/api';
import type { MessageListItem, TraceResponse } from '../types';
import { ModalShell } from '../components/ModalShell';
import { useTranslation } from '../context/I18nContext';

type TabId = 'overview' | 'profiles' | 'diagnostics';

interface AppliedFilters {
  fromDate: string;
  toDate: string;
  includeTest: boolean;
}

interface LatencyBin {
  id: string;
  label: string;
  minMs: number;
  maxMs: number | null;
}

const LATENCY_BINS: LatencyBin[] = [
  { id: 'b0-5', label: 'Đến 5 giây', minMs: 0, maxMs: 5000 },
  { id: 'b5-15', label: '5–15 giây', minMs: 5000, maxMs: 15000 },
  { id: 'b15-30', label: '15–30 giây', minMs: 15000, maxMs: 30000 },
  { id: 'b30-60', label: '30–60 giây', minMs: 30000, maxMs: 60000 },
  { id: 'b60-120', label: '1–2 phút', minMs: 60000, maxMs: 120000 },
  { id: 'b120-300', label: '2–5 phút', minMs: 120000, maxMs: 300000 },
  { id: 'b300+', label: 'Trên 5 phút', minMs: 300000, maxMs: null },
];

function binOf(ms: number): LatencyBin | null {
  for (const b of LATENCY_BINS) {
    if (b.maxMs == null) {
      if (ms > b.minMs) return b;
    } else if (b.minMs === 0) {
      if (ms >= 0 && ms <= b.maxMs) return b;
    } else if (ms > b.minMs && ms <= b.maxMs) return b;
  }
  return null;
}

function fmtPct(v: number | null | undefined): string {
  if (v == null) return 'Chưa đủ dữ liệu';
  return `${(v * 100).toLocaleString('vi-VN', { maximumFractionDigits: 1, minimumFractionDigits: 1 })}%`;
}
function fmtMs(v: number | null | undefined): string {
  if (v == null) return 'Chưa có dữ liệu đo';
  if (v < 0) return 'Chưa có dữ liệu đo';
  if (v < 1000) return `${Math.round(v).toLocaleString('vi-VN')} mili giây`;
  const sec = v / 1000;
  if (sec < 60) return `${sec.toLocaleString('vi-VN', { maximumFractionDigits: 1, minimumFractionDigits: 1 })} giây`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec - m * 60);
  if (s === 0) return `${m.toLocaleString('vi-VN')} phút`;
  return `${m.toLocaleString('vi-VN')} phút ${s.toLocaleString('vi-VN')} giây`;
}
function fmtOutcome(v: string | null | undefined): string {
  switch (v) {
    case 'OK': return 'Hoàn tất';
    case 'CORRECTED': return 'Đã hiệu chỉnh';
    case 'FALLBACK': return 'Phản hồi dự phòng';
    case 'NEEDS_CLARIFICATION': return 'Cần làm rõ';
    case 'NO_DATA': return 'Chưa đủ dữ liệu';
    default: return v || 'Chưa rõ';
  }
}
function fmtMode(v: string | null | undefined): string {
  switch (v) {
    case 'qa': return 'Hỏi đáp';
    case 'customer_reply': return 'Trả lời khách hàng';
    case 'sales_script': return 'Kịch bản bán hàng';
    case 'marketing_content':
    case 'marketing_post': return 'Bài tiếp thị';
    case 'marketing_description': return 'Mô tả tiếp thị';
    default: return v || 'Chưa rõ';
  }
}
function fmtNum(v: number | null | undefined): string {
  if (v == null) return '—';
  return v.toLocaleString('vi-VN');
}
function fmtTime(iso: string | null | undefined): string {
  if (!iso) return 'Chưa có dữ liệu đo';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const parts = new Intl.DateTimeFormat('vi-VN', {
      day: '2-digit', month: '2-digit', year: 'numeric',
      hour: '2-digit', minute: '2-digit', hour12: false,
      timeZone: 'Asia/Ho_Chi_Minh',
    }).formatToParts(d);
    const g = (t: string) => parts.find((p) => p.type === t)?.value || '';
    return `${g('day')}/${g('month')}/${g('year')} ${g('hour')}:${g('minute')}`;
  } catch {
    return String(iso);
  }
}

function defaultRange(): { from: string; to: string } {
  const now = new Date();
  const ago = new Date(now);
  ago.setDate(ago.getDate() - 7);
  const f = (d: Date) => {
    const p = (n: number) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  };
  return { from: f(ago), to: f(now) };
}

function serializeSvgWithMeta(svg: SVGSVGElement, meta: string[]): string {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  const desc = document.createElementNS('http://www.w3.org/2000/svg', 'desc');
  desc.textContent = meta.join(' · ');
  clone.insertBefore(desc, clone.firstChild);
  return new XMLSerializer().serializeToString(clone);
}

async function exportNodeAsSvg(node: HTMLElement, filename: string, meta: string[]) {
  const svg = node.querySelector('svg');
  if (!svg) {
    alert('Không tìm thấy biểu đồ để xuất.');
    return;
  }
  const text = serializeSvgWithMeta(svg as SVGSVGElement, meta);
  const blob = new Blob([text], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportNodeAsPng(node: HTMLElement, filename: string, meta: string[]) {
  const svg = node.querySelector('svg');
  if (!svg) {
    alert('Không tìm thấy biểu đồ để xuất.');
    return;
  }
  const text = serializeSvgWithMeta(svg as SVGSVGElement, meta);
  const img = new Image();
  const svgBlob = new Blob([text], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(svgBlob);
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve();
    img.onerror = () => reject(new Error('png-encode-failed'));
    img.src = url;
  });
  const w = Math.max(640, (svg as SVGSVGElement).clientWidth * 2 || 1280);
  const h = Math.max(360, (svg as SVGSVGElement).clientHeight * 2 || 640);
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    URL.revokeObjectURL(url);
    alert('Không vẽ được ảnh PNG.');
    return;
  }
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(img, 0, 0, w, h);
  URL.revokeObjectURL(url);
  canvas.toBlob((blob) => {
    if (!blob) {
      alert('Không tạo được file PNG.');
      return;
    }
    const out = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = out;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(out), 1000);
  }, 'image/png');
}

function Donut({ useful, notUseful, onSelect }: { useful: number; notUseful: number; onSelect: (r: 'up' | 'down') => void }) {
  const total = useful + notUseful;
  const R = 64;
  const C = 2 * Math.PI * R;
  const upFrac = total > 0 ? useful / total : 0;
  return (
    <div className="flex items-center gap-5">
      <div className="relative shrink-0" role="img" aria-label={`Hữu ích ${useful}, chưa hữu ích ${notUseful}`}>
        <svg width="168" height="168" viewBox="0 0 168 168">
          <circle cx="84" cy="84" r={R} fill="none" stroke={total === 0 ? '#334155' : '#1e293b'} strokeWidth="22" />
          {total > 0 && (
            <>
              <circle
                cx="84" cy="84" r={R} fill="none" stroke="#2dd4bf" strokeWidth="22"
                strokeDasharray={`${C * upFrac} ${C}`} strokeLinecap="butt"
                transform="rotate(-90 84 84)"
              />
              <circle
                cx="84" cy="84" r={R} fill="none" stroke="#f59e0b" strokeWidth="22"
                strokeDasharray={`${C * (1 - upFrac)} ${C}`} strokeLinecap="butt"
                transform={`rotate(${-90 + upFrac * 360} 84 84)`}
              />
            </>
          )}
          <text x="84" y="80" textAnchor="middle" fill="#f1f5f9" fontSize="22" fontWeight="800">
            {total === 0 ? '—' : fmtPct(upFrac)}
          </text>
          <text x="84" y="100" textAnchor="middle" fill="#94a3b8" fontSize="10">
            trong các đánh giá
          </text>
          <text x="84" y="113" textAnchor="middle" fill="#94a3b8" fontSize="10">
            đã ghi nhận
          </text>
        </svg>
      </div>
      <div className="space-y-2 text-sm min-w-0">
        <button
          type="button"
          onClick={() => onSelect('up')}
          className="flex items-center gap-2 text-slate-200 hover:text-teal-300 focus:outline-none focus:ring-2 focus:ring-teal-500 rounded px-1"
        >
          <span className="w-3 h-3 rounded-sm bg-teal-400 inline-block" />
          Hữu ích: <strong>{fmtNum(useful)}</strong>
        </button>
        <button
          type="button"
          onClick={() => onSelect('down')}
          className="flex items-center gap-2 text-slate-200 hover:text-amber-300 focus:outline-none focus:ring-2 focus:ring-amber-500 rounded px-1"
        >
          <span className="w-3 h-3 rounded-sm bg-amber-500 inline-block" />
          Chưa hữu ích: <strong>{fmtNum(notUseful)}</strong>
        </button>
        <p className="text-xs text-slate-500">{fmtNum(total)} đánh giá đã ghi nhận · Số câu đã được đánh giá: {fmtNum(total)}</p>
      </div>
    </div>
  );
}

interface FeedbackHistoryItem {
  rating?: string | null;
  comment?: string | null;
  suggested_answer?: string | null;
  reviewer?: string | null;
  at?: string | null;
  version?: number | null;
}

interface DetailState {
  item: MessageListItem;
  trace: TraceResponse | null;
  traceError: string | null;
  traceLoading: boolean;
  fbVersion: number | null;
  fbHistory: FeedbackHistoryItem[];
  fbReviewer: string | null;
  fbAt: string | null;
}

export function QualityDashboard() {
  const { t } = useTranslation();
  const [tab, setTab] = useState<TabId>('overview');
  const dayParam = useMemo(() => {
    try {
      const v = new URLSearchParams(window.location.search).get('day');
      return /^\d{4}-\d{2}-\d{2}$/.test(v || '') ? (v as string) : null;
    } catch {
      return null;
    }
  }, []);
  const init = useMemo(() => {
    if (dayParam) return { from: `${dayParam}T00:00`, to: `${dayParam}T23:59` };
    return defaultRange();
  }, [dayParam]);
  const [draftFrom, setDraftFrom] = useState(init.from);
  const [draftTo, setDraftTo] = useState(init.to);
  const [draftTest, setDraftTest] = useState(false);
  const [applied, setApplied] = useState<AppliedFilters>({ fromDate: init.from, toDate: init.to, includeTest: false });

  const [data, setData] = useState<QualityDashboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);

  const [history, setHistory] = useState<MessageListItem[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyState, setHistoryState] = useState<'idle' | 'loading' | 'error' | 'ready'>('idle');
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [ratingFilter, setRatingFilter] = useState<'all' | 'up' | 'down' | 'none'>('all');
  const [outcomeFilter, setOutcomeFilter] = useState<string>('all');
  const [binFilter, setBinFilter] = useState<string>('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);

  const [detail, setDetail] = useState<DetailState | null>(null);
  const [fbRating, setFbRating] = useState<'up' | 'down' | null>(null);
  const [fbComment, setFbComment] = useState('');
  const [fbSuggested, setFbSuggested] = useState('');
  const [fbStatus, setFbStatus] = useState<'idle' | 'pending' | 'success' | 'error'>('idle');
  const [fbError, setFbError] = useState<string | null>(null);

  const reqRef = useRef(0);
  const donutRef = useRef<HTMLDivElement>(null);
  const latencyRef = useRef<HTMLDivElement>(null);
  const usageRef = useRef<HTMLDivElement>(null);

  const fetchAll = useCallback(async (f: AppliedFilters) => {
    const id = ++reqRef.current;
    setLoading(true);
    setError(null);
    setHistoryState('loading');
    setHistoryError(null);
    try {
      const [dash, hist] = await Promise.all([
        dashboardAPI.getQuality({ from_date: f.fromDate, to_date: f.toDate, include_test: f.includeTest }),
        historyAPI.list(1000),
      ]);
      if (reqRef.current !== id) return;
      setData(dash.data);
      const items = (hist.data.items || []) as MessageListItem[];
      setHistory(items);
      setHistoryTotal(hist.data.total || items.length);
      setHistoryState('ready');
      setSyncedAt(new Date().toISOString());
    } catch (err) {
      if (reqRef.current !== id) return;
      const status = (err as { response?: { status?: number } })?.response?.status;
      setError(status === 403 ? t('quality.forbidden') : getErrorMessage(err, t('quality.loadError')));
      setHistoryState('error');
      setHistoryError(getErrorMessage(err, t('quality.loadError')));
    } finally {
      if (reqRef.current === id) setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    fetchAll(applied);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleApply = () => {
    setPage(1);
    const next = { fromDate: draftFrom, toDate: draftTo, includeTest: draftTest };
    setApplied(next);
    fetchAll(next);
  };

  const periodHistory = useMemo(() => {
    const from = Date.parse(applied.fromDate);
    const to = Date.parse(applied.toDate);
    return history.filter((m) => {
      if (!m.created_at) return true;
      const ts = Date.parse(m.created_at);
      if (Number.isNaN(ts)) return true;
      if (!Number.isNaN(from) && ts < from) return false;
      if (!Number.isNaN(to) && ts > to) return false;
      return true;
    });
  }, [history, applied]);

  const latencyStats = useMemo(() => {
    let valid: { item: MessageListItem; ms: number }[] = [];
    let missing = 0;
    let invalid = 0;
    let excludedOutcome = 0;
    for (const m of periodHistory) {
      const v = m.latency_ms;
      if (v == null) {
        missing += 1;
        continue;
      }
      if (!Number.isFinite(v) || v < 0) {
        invalid += 1;
        continue;
      }
      if (m.outcome !== 'OK' && m.outcome !== 'CORRECTED') {
        excludedOutcome += 1;
        continue;
      }
      valid.push({ item: m, ms: v });
    }
    const counts = LATENCY_BINS.map((b) => ({
      ...b,
      count: valid.filter((x) => {
        if (b.maxMs == null) return x.ms > b.minMs;
        if (b.minMs === 0) return x.ms >= 0 && x.ms <= (b.maxMs as number);
        return x.ms > b.minMs && x.ms <= (b.maxMs as number);
      }).length,
    }));
    const sorted = [...valid].sort((a, b) => a.ms - b.ms);
    const slowest = sorted.length > 0 ? sorted[sorted.length - 1] : null;
    return { valid, missing, invalid, excludedOutcome, counts, slowest, validN: valid.length };
  }, [periodHistory]);

  const filteredProfiles = useMemo(() => {
    const q = search.trim().toLowerCase();
    return periodHistory.filter((m) => {
      if (ratingFilter === 'up' && m.feedback_rating !== 'up') return false;
      if (ratingFilter === 'down' && m.feedback_rating !== 'down') return false;
      if (ratingFilter === 'none' && m.has_feedback) return false;
      if (outcomeFilter !== 'all' && (m.outcome || '') !== outcomeFilter) return false;
      if (binFilter !== 'all') {
        const v = m.latency_ms;
        if (v == null || v < 0) return false;
        if (m.outcome !== 'OK' && m.outcome !== 'CORRECTED') return false;
        const b = binOf(v);
        if (!b || b.id !== binFilter) return false;
      }
      if (q) {
        const hay = `${m.query || ''} ${m.content || ''} ${m.username || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [periodHistory, ratingFilter, outcomeFilter, binFilter, search]);

  const pageSize = 10;
  const pageCount = Math.max(1, Math.ceil(filteredProfiles.length / pageSize));
  const pageItems = filteredProfiles.slice((page - 1) * pageSize, page * pageSize);

  const recentRated = useMemo(
    () => periodHistory.filter((m) => m.has_feedback).slice(0, 5),
    [periodHistory],
  );

  const needGroups = useMemo(() => {
    const down = periodHistory.filter((m) => m.feedback_rating === 'down').length;
    const noData = periodHistory.filter((m) => m.outcome === 'NO_DATA').length;
    const fallback = periodHistory.filter((m) => m.outcome === 'FALLBACK').length;
    const needClarify = periodHistory.filter((m) => m.outcome === 'NEEDS_CLARIFICATION').length;
    return { down, noData, fallback, needClarify };
  }, [periodHistory]);

  const usageDays = useMemo(() => {
    if (!data) return [];
    const map = new Map((data.usage.queries_per_day || []).map((r) => [r.date, r.count]));
    const out: { date: string; count: number }[] = [];
    try {
      const s = new Date(data.period.from);
      const e = new Date(data.period.to);
      s.setHours(0, 0, 0, 0);
      e.setHours(0, 0, 0, 0);
      for (let d = new Date(s); d <= e && out.length <= 62; d.setDate(d.getDate() + 1)) {
        const key = d.toISOString().slice(0, 10);
        out.push({ date: key, count: map.get(key) ?? 0 });
      }
      return out.length > 0 ? out : (data.usage.queries_per_day || []);
    } catch {
      return data.usage.queries_per_day || [];
    }
  }, [data]);

  const openDetail = useCallback(async (item: MessageListItem) => {
    setDetail({ item, trace: null, traceError: null, traceLoading: true, fbVersion: null, fbHistory: [], fbReviewer: null, fbAt: null });
    setFbRating(item.feedback_rating ?? null);
    setFbComment('');
    setFbSuggested('');
    setFbStatus('idle');
    setFbError(null);
    try {
      const [tr, one, fh] = await Promise.all([
        historyAPI.getTrace(item.message_id).then((r) => r.data as TraceResponse).catch((e) => {
          throw e;
        }),
        historyAPI.detail(item.message_id).then((r) => r.data as MessageListItem).catch(() => null),
        feedbackAPI.history(item.message_id).then((r) => r.data as { version?: number; reviewer?: string | null; at?: string | null; history?: FeedbackHistoryItem[]; comment?: string | null; suggested_answer?: string | null }).catch(() => null),
      ]);
      if (fh?.comment) setFbComment(String(fh.comment));
      if (fh?.suggested_answer) setFbSuggested(String(fh.suggested_answer));
      setDetail((d) => (d && d.item.message_id === item.message_id ? { item: one || d.item, trace: tr, traceError: null, traceLoading: false, fbVersion: fh?.version ?? null, fbHistory: (fh?.history || []) as FeedbackHistoryItem[], fbReviewer: (fh?.reviewer as string | null) ?? null, fbAt: (fh?.at as string | null) ?? null } : d));
    } catch (err) {
      const msg = getErrorMessage(err, 'Không tải được truy vết.');
      setDetail((d) => (d && d.item.message_id === item.message_id ? { ...d, trace: null, traceError: msg, traceLoading: false } : d));
    }
  }, []);

  const submitFeedback = useCallback(async () => {
    if (!detail || fbStatus === 'pending' || !fbRating) return;
    setFbStatus('pending');
    setFbError(null);
    const submittedComment = fbComment;
    const submittedSuggested = fbSuggested;
    try {
      await feedbackAPI.submit(detail.item.message_id, { rating: fbRating, comment: submittedComment || null, suggested_answer: submittedSuggested || null, expected_version: detail.fbVersion });
      const [fresh, fh] = await Promise.all([
        historyAPI.detail(detail.item.message_id).then((r) => r.data as MessageListItem).catch(() => null),
        feedbackAPI.history(detail.item.message_id).then((r) => r.data as { version?: number; reviewer?: string | null; at?: string | null; history?: FeedbackHistoryItem[] }).catch(() => null),
      ]);
      setHistory((prev) => prev.map((m) => (m.message_id === detail.item.message_id
        ? { ...m, has_feedback: true, feedback_rating: fbRating }
        : m)));
      setDetail((d) => (d ? { ...d, item: fresh || { ...d.item, has_feedback: true, feedback_rating: fbRating }, fbVersion: fh?.version ?? (d.fbVersion == null ? 1 : d.fbVersion + 1), fbHistory: (fh?.history || d.fbHistory) as FeedbackHistoryItem[], fbReviewer: (fh?.reviewer as string | null) ?? d.fbReviewer, fbAt: (fh?.at as string | null) ?? new Date().toISOString() } : d));
      setFbStatus('success');
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      setFbStatus('error');
      setFbError(status === 409 ? 'Hồ sơ vừa được người khác cập nhật. Hãy tải lại lịch sử trước khi lưu.' : getErrorMessage(err, 'Lưu đánh giá thất bại. Nội dung đang nhập được giữ lại.'));
    }
  }, [detail, fbStatus, fbRating, fbComment, fbSuggested]);

  const metaFor = useCallback((chartName: string, n: number | string, unit: string): string[] => {
    return [
      `Biểu đồ: ${chartName}`,
      `Kỳ: ${applied.fromDate} → ${applied.toDate}`,
      `Bộ lọc: gồm thử nghiệm=${applied.includeTest ? 'có' : 'không'}`,
      `n=${n}`,
      `Đơn vị: ${unit}`,
      `Xuất lúc: ${new Date().toLocaleString('vi-VN')}`,
      applied.includeTest ? 'Gồm DỮ LIỆU THỬ NGHIỆM' : '',
    ].filter(Boolean);
  }, [applied]);

  const handleExportExcel = async () => {
    try {
      const resp = await dashboardAPI.exportExcel({ from_date: applied.fromDate, to_date: applied.toDate, include_test: applied.includeTest });
      const blob = resp.data instanceof Blob ? resp.data : new Blob([resp.data]);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'quality_dashboard.xlsx';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch {
      alert(t('quality.exportError'));
    }
  };

  const jumpToProfiles = (patch: { rating?: 'up' | 'down' | 'none' | 'all'; bin?: string }) => {
    if (patch.rating) setRatingFilter(patch.rating);
    if (patch.bin) setBinFilter(patch.bin);
    setPage(1);
    setTab('profiles');
  };

  const totalRatings = data?.sales_feedback.total_ratings ?? 0;
  const useful = data?.sales_feedback.useful_count ?? 0;
  const notUseful = data?.sales_feedback.not_useful_count ?? 0;
  const eligible = data?.usage.total_queries ?? 0;
  const coverage = eligible > 0 ? totalRatings / eligible : null;

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-[28px] leading-tight font-bold text-white">Chất lượng trợ lý</h1>
          <p className="text-slate-400 text-sm mt-1">Phản hồi Sales, thời gian chờ và chẩn đoán kỹ thuật theo cùng một kỳ đo.</p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={handleExportExcel}
            disabled={!data}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-700 hover:bg-blue-600 disabled:opacity-40 text-white text-sm font-semibold transition-colors"
          >
            <Download className="w-4 h-4" />
            {t('quality.exportExcel')}
          </button>
          <button
            type="button"
            onClick={() => fetchAll(applied)}
            disabled={loading}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white text-sm font-semibold transition-colors border border-slate-700"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            {t('quality.refresh')}
          </button>
        </div>
      </div>

      <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl space-y-3">
        <div className="flex flex-wrap items-end gap-4">
        <div className="flex flex-col gap-1.5">
            <label className="text-xs text-slate-400 font-medium" htmlFor="qd-from">
            <Filter className="w-3.5 h-3.5 inline mr-1" />
              Từ (UTC+7)
          </label>
          <input
              id="qd-from"
            type="datetime-local"
              value={draftFrom}
              onChange={(e) => setDraftFrom(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-600"
          />
        </div>
        <div className="flex flex-col gap-1.5">
            <label className="text-xs text-slate-400 font-medium" htmlFor="qd-to">Đến (UTC+7)</label>
          <input
              id="qd-to"
            type="datetime-local"
              value={draftTo}
              onChange={(e) => setDraftTo(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-600"
          />
        </div>
          <div className="flex items-center gap-2 pb-2">
          <input
            type="checkbox"
              id="qd-test"
              checked={draftTest}
              onChange={(e) => setDraftTest(e.target.checked)}
            className="w-4 h-4 accent-blue-500"
          />
            <label htmlFor="qd-test" className="text-sm text-slate-400 select-none cursor-pointer">
              Gồm dữ liệu thử nghiệm (mặc định tắt)
          </label>
        </div>
        <button
            type="button"
          onClick={handleApply}
            disabled={loading || !draftFrom || !draftTo}
          className="px-5 py-2 rounded-lg bg-blue-700 hover:bg-blue-600 disabled:opacity-40 text-white text-sm font-semibold transition-colors"
        >
            Áp dụng
          </button>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
          <span>Kỳ đang áp dụng: {fmtTime(applied.fromDate)} → {fmtTime(applied.toDate)}</span>
          <span>Đồng bộ gần nhất: {syncedAt ? fmtTime(syncedAt) : 'chưa đồng bộ'}</span>
          <span>Bộ lọc áp dụng đồng bộ cho biểu đồ, bảng và xuất file.</span>
        </div>
      </div>

      <div role="tablist" aria-label="Dashboard chất lượng" className="flex gap-2 border-b border-slate-800">
        {([
          { id: 'overview', label: 'Tổng quan' },
          { id: 'profiles', label: 'Hồ sơ đánh giá' },
          { id: 'diagnostics', label: 'Dữ liệu & chẩn đoán' },
        ] as { id: TabId; label: string }[]).map((x) => (
          <button
            key={x.id}
            role="tab"
            aria-selected={tab === x.id}
            type="button"
            onClick={() => setTab(x.id)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
                const order: TabId[] = ['overview', 'profiles', 'diagnostics'];
                const i = order.indexOf(tab);
                const next = e.key === 'ArrowRight' ? order[(i + 1) % 3] : order[(i + 2) % 3];
                setTab(next);
              }
            }}
            className={`px-4 py-2.5 text-sm font-semibold border-b-2 -mb-px focus:outline-none focus:ring-2 focus:ring-blue-500 rounded-t ${
              tab === x.id ? 'border-blue-500 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'
            }`}
          >
            {x.label}
        </button>
        ))}
      </div>

      {error && (
        <div className="flex items-center gap-3 p-4 bg-rose-950/50 border border-rose-900 rounded-xl text-rose-300 text-sm">
          <AlertCircle className="w-5 h-5 shrink-0" />
          <span>{error}</span>
          <button type="button" onClick={() => fetchAll(applied)} className="ml-auto underline">Tải lại</button>
        </div>
      )}

      {loading && !data && (
        <div className="flex items-center justify-center py-16" aria-live="polite">
          <RefreshCw className="w-8 h-8 text-blue-500 animate-spin" />
        </div>
      )}

      {data && tab === 'overview' && (
        <div className="space-y-4">
          <p className="text-sm text-slate-300 bg-slate-900 border border-slate-800 rounded-xl px-4 py-3">
            {fmtNum(data.usage.total_queries)} lượt hỏi · {fmtNum(data.usage.active_users)} người dùng · Kỳ {fmtTime(data.period.from)} → {fmtTime(data.period.to)}
          </p>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <section className="bg-slate-900 border border-slate-800 rounded-xl p-4" aria-label="Đánh giá của nhân viên">
              <div className="flex items-center justify-between gap-2 mb-1">
                <h2 className="text-sm font-bold text-slate-100">Đánh giá của nhân viên</h2>
                <div className="flex gap-1.5">
                  <button type="button" title="Xuất SVG" onClick={() => donutRef.current && exportNodeAsSvg(donutRef.current, 'phan-hoi-sales.svg', metaFor('Phản hồi Sales', totalRatings, 'đánh giá'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất biểu đồ phản hồi SVG">
                    <FileImage className="w-4 h-4" />
                  </button>
                  <button type="button" title="Xuất PNG" onClick={() => donutRef.current && exportNodeAsPng(donutRef.current, 'phan-hoi-sales.png', metaFor('Phản hồi Sales', totalRatings, 'đánh giá'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất biểu đồ phản hồi PNG">
                    <Download className="w-4 h-4" />
                  </button>
                </div>
              </div>
              <div ref={donutRef}>
                {totalRatings === 0 ? (
                  <div className="text-slate-400 text-sm py-6 text-center">
                    <Donut useful={0} notUseful={0} onSelect={(r) => jumpToProfiles({ rating: r })} />
                    <p className="mt-3">Chưa có đánh giá trong kỳ.</p>
                  </div>
                ) : (
                  <Donut useful={useful} notUseful={notUseful} onSelect={(r) => jumpToProfiles({ rating: r })} />
                )}
              </div>
              <div className="mt-4">
                <div className="flex justify-between text-xs text-slate-400 mb-1">
                  <span>Độ phủ đánh giá</span>
                  <span>{`${fmtNum(totalRatings)} / ${fmtNum(eligible)} câu đủ điều kiện`}</span>
                </div>
                <div className="h-2 rounded-full bg-slate-800 overflow-hidden" role="img" aria-label="Độ phủ đánh giá">
                  <div className="h-full bg-blue-500" style={{ width: eligible > 0 ? `${Math.min(100, (totalRatings / eligible) * 100)}%` : '0%' }} />
                </div>
                {totalRatings > 0 && totalRatings <= 5 && (
                  <p className="text-xs text-amber-400 mt-2">{totalRatings} đánh giá đã ghi nhận — không suy ra toàn hệ thống.</p>
                )}
              </div>
            </section>

            <section className="bg-slate-900 border border-slate-800 rounded-xl p-4" aria-label="Thời gian chờ câu trả lời">
              <div className="flex items-center justify-between gap-2 mb-1">
                <h2 className="text-sm font-bold text-slate-100">Thời gian chờ câu trả lời</h2>
                <div className="flex gap-1.5">
                  <button type="button" title="Xuất SVG" onClick={() => latencyRef.current && exportNodeAsSvg(latencyRef.current, 'phan-bo-thoi-gian.svg', metaFor('Phân bố thời gian', latencyStats.validN, 'ms'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất biểu đồ thời gian SVG">
                    <FileImage className="w-4 h-4" />
                  </button>
                  <button type="button" title="Xuất PNG" onClick={() => latencyRef.current && exportNodeAsPng(latencyRef.current, 'phan-bo-thoi-gian.png', metaFor('Phân bố thời gian', latencyStats.validN, 'ms'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất biểu đồ thời gian PNG">
                    <Download className="w-4 h-4" />
                  </button>
                </div>
            </div>
              {historyState === 'loading' && <p className="text-xs text-slate-500 py-8 text-center">Đang tải phép đo thời gian…</p>}
              {historyState === 'error' && <p className="text-xs text-rose-300 py-8 text-center">{historyError}</p>}
              {historyState === 'ready' && latencyStats.validN === 0 && (
                <p className="text-xs text-slate-400 py-8 text-center">Chưa đủ dữ liệu thời gian từng lượt — không dựng phân bố từ p50/p95.</p>
              )}
              {historyState === 'ready' && latencyStats.validN > 0 && (
                <div ref={latencyRef}>
                  <ResponsiveContainer width="100%" height={220}>
                    <BarChart data={latencyStats.counts} layout="vertical" margin={{ left: 8, right: 16 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis type="number" tick={{ fill: '#64748b', fontSize: 10 }} allowDecimals={false} />
                      <YAxis type="category" dataKey="label" tick={{ fill: '#cbd5e1', fontSize: 11 }} width={92} />
                    <Tooltip
                      contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', borderRadius: 8, fontSize: 12 }}
                      labelStyle={{ color: '#94a3b8' }}
                        formatter={(v) => [`${v} lượt`, 'Số lượt']}
                      />
                    <Bar dataKey="count" name="Số lượt" onClick={(d) => d && jumpToProfiles({ bin: (d as { id: string }).id })} cursor="pointer" label={{ position: 'right', fill: '#cbd5e1', fontSize: 11, formatter: (v: unknown) => (typeof v === 'number' ? v.toLocaleString('vi-VN') : String(v ?? '')) }}>
                        {latencyStats.counts.map((b) => (
                          <Cell key={b.id} fill={b.id === 'b300+' ? '#ef4444' : '#3b82f6'} />
                        ))}
                      </Bar>
                    </BarChart>
                </ResponsiveContainer>
                  <div className="grid grid-cols-2 gap-2 mt-3 text-xs text-slate-400">
                    <span>Số mẫu hợp lệ: <strong className="text-slate-200">{fmtNum(latencyStats.validN)}</strong></span>
                    <span>Thiếu phép đo: <strong className="text-slate-200">{fmtNum(latencyStats.missing)}</strong></span>
                    <span>Phép đo lỗi: <strong className="text-slate-200">{fmtNum(latencyStats.invalid)}</strong></span>
                    <span>Ngoài phạm vi (dự phòng/cần làm rõ/thiếu dữ liệu): <strong className="text-slate-200">{fmtNum(latencyStats.excludedOutcome)}</strong></span>
                    <span>{data.performance.latency_p95_ms == null ? 'Chưa có dữ liệu đo p95' : `95% lượt hoàn tất trong ${fmtMs(data.performance.latency_p95_ms)} (backend, ${fmtNum(data.performance.latency_samples)} mẫu Hoàn tất + Đã hiệu chỉnh)`}</span>
                  </div>
                  {latencyStats.slowest && (
                    <p className="mt-2 text-xs text-slate-300">
                      Lượt chờ lâu nhất: <strong className="text-slate-100">{fmtMs(latencyStats.slowest.ms)}</strong>{' '}
                      <button
                      type="button"
                      onClick={() => openDetail(latencyStats.slowest!.item)}
                      className="text-xs text-amber-300 hover:underline focus:outline-none focus:ring-2 focus:ring-amber-500 rounded"
                    >
                      Mở hồ sơ
                    </button>
                    </p>
                  )}
                  <p className="text-[11px] text-slate-500 mt-1">Phạm vi: lượt hoàn tất trong kỳ này · mẫu lịch sử {fmtNum(latencyStats.validN)}. Bấm một cột để mở đúng danh sách trong khoảng đó. Phản hồi dự phòng và cần làm rõ có đáp án hoàn tất không tính là lỗi; lỗi/timeout/hủy/thiếu phép đo hiện riêng.</p>
              </div>
            )}
          </section>
          </div>

          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4" aria-label="Sử dụng theo ngày">
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-sm font-bold text-slate-100">Sử dụng theo ngày</h2>
              <div className="flex gap-1.5">
                <button type="button" onClick={() => usageRef.current && exportNodeAsSvg(usageRef.current, 'su-dung-theo-ngay.svg', metaFor('Sử dụng theo ngày', eligible, 'lượt'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất sử dụng SVG">
                  <FileImage className="w-4 h-4" />
                </button>
                <button type="button" onClick={() => usageRef.current && exportNodeAsPng(usageRef.current, 'su-dung-theo-ngay.png', metaFor('Sử dụng theo ngày', eligible, 'lượt'))} className="p-1.5 text-slate-400 hover:text-white" aria-label="Xuất sử dụng PNG">
                  <Download className="w-4 h-4" />
                </button>
              </div>
            </div>
            <div ref={usageRef}>
              <ResponsiveContainer width="100%" height={160}>
                <BarChart data={usageDays}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="date" tick={{ fill: '#64748b', fontSize: 10 }} tickFormatter={(v: string) => v.slice(5)} interval="preserveStartEnd" />
                  <YAxis tick={{ fill: '#64748b', fontSize: 10 }} width={36} allowDecimals={false} />
                  <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #1e293b', borderRadius: 8, fontSize: 12 }} />
                  <Bar dataKey="count" name="Lượt hỏi" fill="#3b82f6" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <section className="bg-slate-900 border border-slate-800 rounded-xl p-4" aria-label="Những điều cần cải thiện">
              <h2 className="text-sm font-bold text-slate-100 mb-2">Những điều cần cải thiện</h2>
              {needGroups.down === 0 ? (
                <p className="text-xs text-slate-500">Chưa có lý do đánh giá hoặc thẩm định thực sự trong kỳ.</p>
              ) : (
              <ul className="text-xs text-slate-300 space-y-1.5">
                <li><button type="button" className="hover:underline" onClick={() => jumpToProfiles({ rating: 'down' })}>Chưa hữu ích theo nhân viên: {fmtNum(needGroups.down)} hồ sơ</button></li>
              </ul>
              )}
              <p className="text-[11px] text-slate-500 mt-2">Trạng thái xử lý (chưa đủ dữ liệu, phản hồi dự phòng, cần làm rõ) xem ở bộ lọc hồ sơ, không tính là lỗi.</p>
            </section>
            <section className="bg-slate-900 border border-slate-800 rounded-xl p-4" aria-label="Đánh giá gần đây">
              <h2 className="text-sm font-bold text-slate-100 mb-2">Đánh giá gần đây</h2>
              {recentRated.length === 0 ? (
                <p className="text-xs text-slate-500">Chưa có đánh giá trong kỳ.</p>
              ) : (
                <ul className="space-y-2">
                  {recentRated.map((m) => (
                    <li key={m.message_id} className="flex items-start gap-2 text-xs">
                      <span className={m.feedback_rating === 'up' ? 'text-teal-300' : 'text-amber-300'}>{m.feedback_rating === 'up' ? '👍' : '👎'}</span>
                      <span className="flex-1 min-w-0 text-slate-300 truncate">{m.query || '(trống)'}</span>
                      <button type="button" onClick={() => openDetail(m)} className="text-blue-400 hover:underline shrink-0">Chi tiết</button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </div>
      )}

      {data && tab === 'profiles' && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-3 items-center bg-slate-900 border border-slate-800 rounded-xl p-3">
            <input
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Tìm câu hỏi, đáp án, người hỏi…"
              aria-label="Tìm hồ sơ"
              className="flex-1 min-w-[200px] bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-blue-600"
            />
            <select value={ratingFilter} onChange={(e) => { setRatingFilter(e.target.value as typeof ratingFilter); setPage(1); }} aria-label="Lọc đánh giá" className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-sm text-white">
              <option value="all">Mọi đánh giá</option>
              <option value="up">Hữu ích</option>
              <option value="down">Chưa hữu ích</option>
              <option value="none">Chưa đánh giá</option>
            </select>
            <select value={outcomeFilter} onChange={(e) => { setOutcomeFilter(e.target.value); setPage(1); }} aria-label="Lọc kết quả xử lý" className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-sm text-white">
              <option value="all">Mọi kết quả xử lý</option>
              <option value="OK">Hoàn tất</option>
              <option value="CORRECTED">Đã hiệu chỉnh</option>
              <option value="FALLBACK">Phản hồi dự phòng</option>
              <option value="NO_DATA">Chưa đủ dữ liệu</option>
              <option value="NEEDS_CLARIFICATION">Cần làm rõ</option>
            </select>
            <select value={binFilter} onChange={(e) => { setBinFilter(e.target.value); setPage(1); }} aria-label="Lọc khoảng thời gian" className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-sm text-white">
              <option value="all">Mọi khoảng chờ</option>
              {LATENCY_BINS.map((b) => (
                <option key={b.id} value={b.id}>{b.label}</option>
              ))}
            </select>
          </div>

          {historyState === 'loading' && <p className="text-sm text-slate-400">Đang tải hồ sơ…</p>}
          {historyState === 'error' && <p className="text-sm text-rose-300">{historyError}</p>}
          {historyState === 'ready' && filteredProfiles.length === 0 && (
            <p className="text-sm text-slate-400 bg-slate-900 border border-slate-800 rounded-xl p-6 text-center">Không có hồ sơ nào khớp bộ lọc.</p>
          )}
          {historyState === 'ready' && filteredProfiles.length > 0 && (
            <>
              <div className="overflow-x-auto bg-slate-900 border border-slate-800 rounded-xl">
                <table className="w-full text-xs min-w-[760px]">
                  <thead>
                    <tr className="text-slate-500 border-b border-slate-800 text-left">
                      <th className="py-2 px-3 font-medium">Câu hỏi</th>
                      <th className="py-2 px-3 font-medium">Đánh giá</th>
                      <th className="py-2 px-3 font-medium">Kết quả xử lý</th>
                      <th className="py-2 px-3 font-medium">Chờ</th>
                      <th className="py-2 px-3 font-medium">Thời điểm</th>
                      <th className="py-2 px-3 font-medium" />
                    </tr>
                  </thead>
                  <tbody>
                    {pageItems.map((m) => (
                      <tr key={m.message_id} className="border-b border-slate-800/60 hover:bg-slate-800/40">
                        <td className="py-2 px-3 text-slate-200 max-w-[320px] truncate">{m.query || '(trống)'}</td>
                        <td className="py-2 px-3">{m.feedback_rating === 'up' ? '👍' : m.feedback_rating === 'down' ? '👎' : <span className="text-slate-500">Chưa có</span>}</td>
                        <td className="py-2 px-3 text-slate-400">{fmtOutcome(m.outcome)}</td>
                        <td className="py-2 px-3 text-slate-400">{fmtMs(m.latency_ms)}</td>
                        <td className="py-2 px-3 text-slate-500 whitespace-nowrap">{fmtTime(m.created_at)}</td>
                        <td className="py-2 px-3 text-right">
                          <button type="button" onClick={() => openDetail(m)} className="text-blue-400 hover:underline font-semibold">Chi tiết</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex items-center gap-3 text-xs text-slate-400 flex-wrap">
                <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="px-3 py-1.5 rounded border border-slate-700 disabled:opacity-40">Trước</button>
                <span>Trang {page.toLocaleString('vi-VN')} / {pageCount.toLocaleString('vi-VN')} · {fmtNum(filteredProfiles.length)} kết quả đang lọc</span>
                <span className="text-slate-500">Toàn hệ thống: {fmtNum(historyTotal)} hồ sơ</span>
                <button type="button" disabled={page >= pageCount} onClick={() => setPage((p) => Math.min(pageCount, p + 1))} className="px-3 py-1.5 rounded border border-slate-700 disabled:opacity-40">Sau</button>
              </div>
            </>
          )}
        </div>
      )}

      {data && tab === 'diagnostics' && (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <h2 className="text-sm font-bold text-slate-100 mb-2 flex items-center gap-2"><Activity className="w-4 h-4 text-blue-400" /> Cơ chế trả lời & trích dẫn</h2>
            <dl className="text-xs text-slate-300 space-y-1.5">
              <div className="flex justify-between gap-3"><dt>Có trích dẫn</dt><dd className="font-semibold">{fmtPct(data.quality.citation_rate)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Chưa đủ dữ liệu</dt><dd className="font-semibold">{fmtPct(data.quality.no_data_rate)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Nội dung đầu tiên (TTFT nội dung)</dt><dd>{data.performance.ttft_available ? `${fmtMs(data.performance.ttft_p50_ms)} / ${fmtMs(data.performance.ttft_p95_ms)}` : 'Chưa có dữ liệu đo'}</dd></div>
              <div className="flex justify-between gap-3"><dt>Sử dụng ngữ cảnh</dt><dd>{fmtPct(data.performance.context_utilisation)} (ngân sách nguồn {fmtNum(data.performance.b_eff)} token)</dd></div>
            </dl>
            <p className="text-[11px] text-slate-500 mt-2">Có trích dẫn không chứng minh trích dẫn hợp lệ. First SSE, nội dung đầu tiên và TTFT gateway là ba phép đo khác nhau.</p>
            <details className="mt-2 text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2">
              <summary className="cursor-pointer font-semibold text-slate-300">Thông tin kỹ thuật</summary>
              <div className="mt-2 space-y-1">
                <p>Mã trạng thái xử lý: Hoàn tất, Đã hiệu chỉnh, Phản hồi dự phòng, Cần làm rõ, Chưa đủ dữ liệu.</p>
                <p>Token prompt / hoàn tất và p50 chi tiết xem ở hồ sơ từng lượt.</p>
                <p>Kỳ đo {fmtTime(data.period.from)} → {fmtTime(data.period.to)} · gồm thử nghiệm: {applied.includeTest ? 'có' : 'không'}.</p>
              </div>
            </details>
          </section>
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <h2 className="text-sm font-bold text-slate-100 mb-2 flex items-center gap-2"><Database className="w-4 h-4 text-rose-400" /> Quản trị nguồn</h2>
            <dl className="text-xs text-slate-300 space-y-1.5">
              <div className="flex justify-between gap-3"><dt>Chờ duyệt</dt><dd className="font-semibold">{fmtNum(data.data_quality.pending_approval_docs)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Hết hiệu lực / thay thế</dt><dd className="font-semibold">{fmtNum(data.data_quality.expired_superseded_docs)}</dd></div>
            </dl>
            <p className="text-xs text-slate-400 font-medium mt-3 mb-1">Câu hỏi chưa đủ dữ liệu</p>
            {data.data_quality.top_no_data_queries.length === 0 ? (
              <p className="text-xs text-slate-500">Không có câu hỏi thiếu dữ liệu trong kỳ.</p>
            ) : (
              <ul className="space-y-1.5">
                {data.data_quality.top_no_data_queries.map((q, i) => (
                  <li key={i} className="flex gap-2 text-xs text-slate-400">
                    <span className="text-amber-400">{q.count.toLocaleString('vi-VN')}×</span>
                    <span className="line-clamp-2">{q.query}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <h2 className="text-sm font-bold text-slate-100 mb-2 flex items-center gap-2"><Clock className="w-4 h-4 text-amber-400" /> Hiệu năng chi tiết</h2>
            <dl className="text-xs text-slate-300 space-y-1.5">
              <div className="flex justify-between gap-3"><dt>Trung vị (Hoàn tất + Đã hiệu chỉnh)</dt><dd className="font-semibold">{fmtMs(data.performance.latency_p50_ms)}</dd></div>
              <div className="flex justify-between gap-3"><dt>95% lượt hoàn tất trong</dt><dd className="font-semibold">{data.performance.latency_p95_ms == null ? 'Chưa đủ dữ liệu' : fmtMs(data.performance.latency_p95_ms)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Mẫu hợp lệ kỳ này</dt><dd className="font-semibold">{fmtNum(latencyStats.validN)} · thiếu {fmtNum(latencyStats.missing)}</dd></div>
            </dl>
            <details className="mt-2 text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2">
              <summary className="cursor-pointer font-semibold text-slate-300">Thông tin kỹ thuật</summary>
              <div className="mt-2 space-y-1">
                <p>Phạm vi p95: Hoàn tất + Đã hiệu chỉnh, {fmtNum(latencyStats.validN)} mẫu.</p>
                <p>First SSE và TTFT nội dung đo riêng, không gộp.</p>
            </div>
            </details>
          </section>
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <h2 className="text-sm font-bold text-slate-100 mb-2 flex items-center gap-2"><MessageSquare className="w-4 h-4 text-emerald-400" /> Chỉnh sửa nội dung AI</h2>
            <p className="text-xs text-slate-400">Tổng {fmtNum(data.ai_edit.total_contents)} · đã sửa {fmtNum(data.ai_edit.edited_count)} · {fmtPct(data.ai_edit.edit_rate)}</p>
            {data.ai_edit.by_content_type.length === 0 ? (
              <p className="text-xs text-slate-500 mt-2">Chưa có dữ liệu nội dung.</p>
            ) : (
              <ul className="text-xs text-slate-300 mt-2 space-y-1">
                {data.ai_edit.by_content_type.map((r) => (
                  <li key={r.content_type} className="flex justify-between gap-3">
                    <span>{r.content_type}</span>
                    <span>{fmtNum(r.edited_count)}/{fmtNum(r.total)} · {fmtPct(r.edit_rate)}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}

      {detail && (
        <ModalShell
          title={`Hồ sơ ${detail.item.message_id.slice(-8)}`}
          subtitle={`${fmtOutcome(detail.item.outcome)} · ${fmtTime(detail.item.created_at)}`}
          onClose={() => setDetail(null)}
          className="max-w-3xl"
        >
          <div className="space-y-4 text-sm max-h-[70dvh] overflow-y-auto pr-1">
            <section>
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Câu hỏi nguyên văn</h3>
              <p className="text-slate-100 whitespace-pre-wrap">{detail.item.query || '(trống)'}</p>
              <p className="text-[11px] text-slate-500 mt-1">
                Chức năng: {fmtMode(detail.item.mode)} · Người hỏi: {detail.item.username || 'Chưa rõ'} · Bản dữ liệu v{detail.item.snapshot_version ?? '?'}
              </p>
            </section>
            <section>
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Đáp án gốc (đang hiển thị trên Web)</h3>
              <p className="text-slate-200 whitespace-pre-wrap bg-slate-950/60 border border-slate-800 rounded-lg p-3">{detail.item.content || '(trống)'}</p>
            </section>
          <section>
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Đáp án đề xuất</h3>
              <textarea
                value={fbSuggested}
                onChange={(e) => setFbSuggested(e.target.value)}
                rows={3}
                maxLength={8000}
                placeholder="Đáp án đề xuất thay cho đáp án gốc (tùy chọn)"
                aria-label="Đáp án đề xuất"
                className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-blue-600"
              />
            </section>
            <section>
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Nguồn đối chiếu</h3>
              {detail.traceLoading && <p className="text-xs text-slate-500">Đang tải truy vết…</p>}
              {detail.traceError && <p className="text-xs text-rose-300">{detail.traceError}</p>}
              {detail.trace && detail.trace.citations.length === 0 && <p className="text-xs text-slate-500">Không có trích dẫn.</p>}
              {detail.trace && detail.trace.citations.length > 0 && (
                <ul className="space-y-1.5">
                  {detail.trace.citations.map((c, i) => (
                    <li key={i} className="text-xs text-slate-300 border border-slate-800 rounded-lg p-2">
                      <span className="text-slate-500">{c.source_type} · {c.source_id}{c.version_no != null ? ` · v${c.version_no}` : ''}</span>
                      {c.title && <div>{c.title}</div>}
                      {c.snippet && <div className="text-slate-500 italic">{c.snippet}</div>}
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section>
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1">Nhận xét của người chấm</h3>
              <p className="text-xs text-slate-300">
                {detail.item.feedback_rating === 'up' ? '👍 Hữu ích' : detail.item.feedback_rating === 'down' ? '👎 Chưa hữu ích' : 'Chưa có đánh giá'}
              </p>
              <p className="text-[11px] text-slate-500 mt-1">Người chấm: {detail.fbReviewer || 'Chưa rõ'} · Thời điểm: {detail.fbAt ? fmtTime(detail.fbAt) : 'Chưa rõ'} · Phiên bản: {detail.fbVersion == null ? 'Chưa rõ' : `v${detail.fbVersion}`}</p>
              {detail.fbHistory.length > 0 ? (
                <ul className="mt-2 space-y-1.5">
                  {detail.fbHistory.slice().reverse().map((h, i) => (
                    <li key={i} className="text-[11px] text-slate-400 border border-slate-800 rounded-lg p-2">
                      <span>{h.rating === 'up' ? '👍 Hữu ích' : h.rating === 'down' ? '👎 Chưa hữu ích' : 'Đã xóa'} · {h.reviewer || 'Chưa rõ'} · {h.at ? fmtTime(String(h.at)) : 'Chưa rõ'}</span>
                      {h.comment && <div className="text-slate-300 mt-0.5 whitespace-pre-wrap">{h.comment}</div>}
                      {h.suggested_answer && <div className="text-slate-500 mt-0.5 whitespace-pre-wrap">Đề xuất: {h.suggested_answer}</div>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-[11px] text-slate-500 mt-1">Chưa có lịch sử phiên bản được lưu.</p>
              )}
            </section>
            <section className="border-t border-slate-800 pt-3">
              <h3 className="text-xs font-bold text-slate-200 mb-2">Bổ sung đánh giá</h3>
              <div className="flex gap-2 mb-2">
                <button
                  type="button"
                  onClick={() => setFbRating('up')}
                  aria-pressed={fbRating === 'up'}
                  className={`px-3 py-1.5 rounded-lg border text-xs font-semibold ${fbRating === 'up' ? 'bg-teal-600 text-white border-teal-500' : 'border-slate-700 text-slate-300'}`}
                >
                  <ThumbsUp className="w-3.5 h-3.5 inline mr-1" /> Hữu ích
                </button>
                <button
                  type="button"
                  onClick={() => setFbRating('down')}
                  aria-pressed={fbRating === 'down'}
                  className={`px-3 py-1.5 rounded-lg border text-xs font-semibold ${fbRating === 'down' ? 'bg-amber-600 text-white border-amber-500' : 'border-slate-700 text-slate-300'}`}
                >
                  <ThumbsDown className="w-3.5 h-3.5 inline mr-1" /> Chưa hữu ích
                </button>
              </div>
              <textarea
                value={fbComment}
                onChange={(e) => setFbComment(e.target.value)}
                rows={3}
                maxLength={2000}
                placeholder="Lý do / nhận xét (tùy chọn, tối đa 2000 ký tự)"
                aria-label="Nhận xét đánh giá"
                className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-blue-600"
              />
              {fbStatus === 'error' && <p className="text-xs text-rose-300 mt-1">{fbError}</p>}
              {fbStatus === 'success' && <p className="text-xs text-teal-300 mt-1">Đã lưu (backend đã xác nhận).</p>}
              <div className="flex items-center gap-2 mt-2 flex-wrap">
                <button
                  type="button"
                  onClick={submitFeedback}
                  disabled={!fbRating || fbStatus === 'pending'}
                  className="px-6 py-2.5 rounded-lg bg-blue-700 hover:bg-blue-600 disabled:opacity-40 text-white text-sm font-semibold whitespace-nowrap"
                >
                  {fbStatus === 'pending' ? 'Đang lưu…' : 'Lưu đánh giá'}
                </button>
                <span className="text-[11px] text-slate-500">Chỉ báo thành công khi backend xác nhận; lỗi giữ nguyên nội dung đang nhập.</span>
            </div>
          </section>
            <details className="text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-lg px-3 py-2">
              <summary className="cursor-pointer font-semibold text-slate-300">Thông tin kỹ thuật</summary>
              <p className="mt-2 text-[11px] text-slate-500 break-all">
                Tin {detail.item.message_id} · hội thoại {detail.trace?.conversation_id || detail.item.conversation_id || 'Chưa rõ'} · bản dựng ngữ cảnh {detail.trace?.context_build_id || 'Chưa rõ'} · chờ {fmtMs(detail.item.latency_ms)} · nội dung đầu tiên {fmtMs(detail.item.ttft_ms)}
              </p>
            </details>
            <button type="button" onClick={() => setDetail(null)} className="flex items-center gap-1 text-xs text-slate-400 hover:text-white">
              <X className="w-3.5 h-3.5" /> Đóng
            </button>
          </div>
        </ModalShell>
      )}
    </div>
  );
}

export default QualityDashboard;
