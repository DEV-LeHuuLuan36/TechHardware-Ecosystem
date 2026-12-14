import React, { useEffect, useState, useCallback, useMemo } from 'react';
import {
  Sparkles,
  RefreshCcw,
  AlertCircle,
  Search,
  Eye,
  X,
} from 'lucide-react';
import {
  knowledgeBaseAPI, docxSessionsAPI, documentVersionsAPI,
  getErrorMessage, type KBOverviewResponse, type KBCapacityResponse,
  type DocxSessionSummary,
} from '../services/api';
import { useTranslation } from '../context/I18nContext';
import { useAuth } from '../context/AuthContext';
import { canDo } from '../permissions';
import { Link } from 'react-router-dom';
import { sessionStatusKey } from '../utils/status';

// Day/hour in Vietnam timezone, 24h clock.
function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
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

const COUNT_LABELS: Record<string, string> = {
  product_groups: 'Nhóm sản phẩm',
  products: 'Biến thể',
  guides: 'Cẩm nang',
  policies: 'Chính sách',
  discount_tiers: 'Bậc chiết khấu',
  combos: 'Combo',
  others: 'Tài liệu khác',
  images: 'Ảnh',
};

export const Knowledge: React.FC = () => {
  const { t } = useTranslation();
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('knowledgeBase.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('knowledgeBase.subtitle')}</p>
        </div>
      </div>

      <KnowledgeBaseOverview />
    </div>
  );
};

const KnowledgeBaseOverview: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canRebuild = canDo(user?.role, 'knowledge', 'rebuild');
  const [overview, setOverview] = useState<KBOverviewResponse | null>(null);
  const [capacity, setCapacity] = useState<KBCapacityResponse | null>(null);
  const [history, setHistory] = useState<DocxSessionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [rebuilding, setRebuilding] = useState(false);
  const [rebuildNotice, setRebuildNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ovRes, capRes] = await Promise.all([
        knowledgeBaseAPI.overview(),
        knowledgeBaseAPI.capacity(),
      ]);
      setOverview(ovRes.data);
      setCapacity(capRes.data);
      try {
        const histRes = await docxSessionsAPI.list();
        setHistory(histRes.data || []);
      } catch (e) {
        console.warn('Failed to load session history', e);
        setHistory([]);
      }
    } catch (e: unknown) {
      setError(getErrorMessage(e, t('knowledgeBase.rebuildError')));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => { load(); }, [load]);

  const handleRebuild = async () => {
    setRebuilding(true);
    setRebuildNotice(null);
    setError(null);
    try {
      const res = await knowledgeBaseAPI.rebuild();
      setRebuildNotice(
        t('knowledgeBase.rebuildSuccess', {
          version: String(res.data?.snapshot_version ?? 0),
          tokens: String(res.data?.total_tokens ?? 0),
        }),
      );
      await load();
    } catch (e: unknown) {
      setError(getErrorMessage(e, t('knowledgeBase.rebuildError')));
    } finally {
      setRebuilding(false);
    }
  };

  if (loading && !overview) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center text-slate-400 text-sm">
        {t('common.loading')}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl text-xs text-rose-300">
          <AlertCircle className="inline w-4 h-4 mr-1.5" /> {error}
        </div>
      )}
      {rebuildNotice && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl text-xs text-emerald-300">
          <Sparkles className="inline w-4 h-4 mr-1.5" /> {rebuildNotice}
        </div>
      )}

      <SessionBanner overview={overview} />
      <SummaryStrip overview={overview} />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <IncludedDocsCard overview={overview} />
        <ProductsByCategoryCard overview={overview} />
      </div>

      <details className="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <summary className="cursor-pointer text-sm font-bold text-slate-100">{t('knowledgeBase.historyLabel')}</summary>
        <div className="mt-3">
          <SessionHistoryBlock history={history} />
        </div>
      </details>

      <details className="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <summary className="cursor-pointer text-sm font-bold text-slate-100">{t('knowledgeBase.excludedLabel')}</summary>
        <div className="mt-3">
          <ExcludedDocsBlock overview={overview} />
        </div>
      </details>

      <CapacityAdvanced
        capacity={capacity}
        rebuilding={rebuilding}
        onRebuild={handleRebuild}
        canRebuild={canRebuild}
      />
    </div>
  );
};

// A. Thanh phiên đang dùng: tên nguồn, phiên, ngày cập nhật, trạng thái.
const SessionBanner: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  if (!overview) return null;
  const current = overview.current_session;
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-2xl px-5 py-4 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs">
      <div>
        <span className="text-slate-500">Tài liệu nguồn: </span>
        <span className="text-slate-100 font-semibold">Phiên #{current?.session_no ?? '—'} · {current?.session_name || current?.filename || '—'}</span>
      </div>
      <div>
        <span className="text-slate-500">Bản dữ liệu: </span>
        <span className="font-mono text-cyan-300" title={`Bản dữ liệu v${overview.snapshot_version} sinh từ Phiên duyệt #${current?.session_no ?? '—'}${current?.session_name ? ` (${current.session_name})` : ''}`}>v{overview.snapshot_version}</span>
      </div>
      <div>
        <span className="text-slate-500">Cập nhật: </span>
        <span className="text-slate-200">{fmtDateTime(overview.snapshot_built_at)}</span>
      </div>
      <div>
        <span className="text-slate-500">Trạng thái: </span>
        <span className="text-slate-200">
          {t(`docxSessions.status.${sessionStatusKey(current?.status)}`)}
        </span>
      </div>
      <Link to="/docx-sessions" className="ml-auto text-[11px] text-cyan-300 hover:underline font-semibold">
        Xem phiên dữ liệu
      </Link>
    </div>
  );
};

// B. Tổng hợp gọn, phân biệt nhóm sản phẩm / biến thể, snapshot / phục vụ.
const SummaryStrip: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  if (!overview) return null;
  const counts = overview.counts || {};
  const kinds = overview.documents_by_kind || {};
  const groups = counts.product_groups ?? 0;
  const variants = overview.variants_total ?? counts.products ?? 0;
  const guides = kinds.guide ?? counts.guides ?? 0;
  const policies = kinds.policy ?? counts.policies ?? 0;
  const imagesInDocx = overview.images_in_docx ?? counts.images ?? 0;
  const imagesSaved = overview.images_persisted ?? 0;
  const cells: Array<[string, number]> = [
    ['Nhóm sản phẩm', Number(groups) || 0],
    ['Biến thể', Number(variants) || 0],
    ['Cẩm nang', Number(guides) || 0],
    ['Chính sách', Number(policies) || 0],
    ['Ảnh đã lưu', Number(imagesSaved) || 0],
  ];
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5">
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-center">
        {cells.map(([label, v]) => (
          <div key={label} className="bg-slate-950 border border-slate-800 rounded-xl py-3">
            <div className="text-xl font-extrabold text-white">{v.toLocaleString('vi-VN')}</div>
            <div className="text-[11px] text-slate-400 mt-0.5">{label}</div>
          </div>
        ))}
      </div>
      <p className="text-[11px] text-slate-500 mt-2">
        Số liệu từ bản dữ liệu v{overview.snapshot_version}; sản phẩm đang phục vụ: {overview.products_in_current_session.toLocaleString('vi-VN')} trong phiên, {overview.products_out_of_current_session.toLocaleString('vi-VN')} ngoài phiên.
      </p>
      <p className="text-[11px] text-slate-500 mt-1" title="DOCX parser đếm shape ảnh trong tài liệu nguồn; chỉ ảnh gắn được SKU mới được lưu vào uploads/products và DB">
        Ảnh trong tài liệu nguồn: {Number(imagesInDocx).toLocaleString('vi-VN')} · Ảnh đã lưu (ổ đĩa + DB): {Number(imagesSaved).toLocaleString('vi-VN')}{Number(imagesInDocx) > Number(imagesSaved) ? ' — chênh lệch do ảnh thiếu SKU/không gắn được dòng sản phẩm, không nhập lại toàn phiên để chữa' : ''}
      </p>
    </div>
  );
};

const IncludedDocsCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const [kind, setKind] = useState('all');
  const [view, setView] = useState<{ title: string; content: string } | null>(null);
  const [viewLoading, setViewLoading] = useState(false);
  const docs = useMemo(() => overview?.included_documents || [], [overview]);
  const KIND_LABEL: Record<string, string> = {
    guide: t('knowledgeBase.kind_guide'),
    policy: t('knowledgeBase.kind_policy'),
    other: t('knowledgeBase.kind_other'),
  };
  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return docs.filter((d) => {
      if (kind !== 'all' && (d.kind || 'other') !== kind) return false;
      if (needle && !(d.title || '').toLowerCase().includes(needle)) return false;
      return true;
    });
  }, [docs, q, kind]);

  const openContent = async (docId: string, versionId: string, title: string) => {
    setViewLoading(true);
    try {
      const res = await documentVersionsAPI.get(docId, versionId);
      setView({ title, content: res.data.content_text || t('documents.viewContentEmpty') });
    } catch (e) {
      setView({ title, content: getErrorMessage(e, t('documents.viewContentError')) });
    } finally {
      setViewLoading(false);
    }
  };

  if (!overview) return <InfoCard title="…">{null}</InfoCard>;
  return (
    <InfoCard title="Tài liệu đang sử dụng">
      <div className="flex gap-2 mb-2">
        <div className="relative flex-1">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2.5" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Tìm theo tên tài liệu…"
            aria-label="Tìm tài liệu đang dùng"
            className="w-full pl-8 pr-2 py-2 bg-slate-950 border border-slate-700 rounded-lg text-xs text-white placeholder-slate-500 focus:outline-none focus:border-blue-600"
          />
        </div>
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          aria-label="Lọc loại tài liệu"
          className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-xs text-slate-200"
        >
          <option value="all">Mọi loại</option>
          <option value="guide">{t('knowledgeBase.kind_guide')}</option>
          <option value="policy">{t('knowledgeBase.kind_policy')}</option>
          <option value="other">{t('knowledgeBase.kind_other')}</option>
        </select>
      </div>
      <div className="space-y-1 text-xs max-h-64 overflow-y-auto pr-1">
        {filtered.length === 0 && <div className="text-slate-500">Không có tài liệu khớp.</div>}
        {filtered.slice(0, 60).map((d) => (
          <div key={d.version_id} className="flex items-center gap-2 border-b border-slate-800/50 last:border-b-0 py-1.5">
            <span className="flex-1 min-w-0 truncate text-slate-200" title={d.title}>{d.title}</span>
            <span className="text-slate-500 text-[10px] whitespace-nowrap">{KIND_LABEL[d.kind || 'other'] || d.kind}</span>
            <span className="font-mono text-slate-500 text-[10px] whitespace-nowrap">v{d.version_no} · {d.token_count.toLocaleString('vi-VN')} tok</span>
            <button
              type="button"
              onClick={() => openContent(d.doc_id, d.version_id, d.title)}
              className="p-1.5 text-slate-400 hover:text-cyan-300"
              title="Xem nội dung"
              aria-label={`Xem nội dung ${d.title}`}
            >
              <Eye className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>
      {viewLoading && <p className="text-[11px] text-slate-500 mt-2">Đang tải nội dung…</p>}
      {view && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80" onClick={() => setView(null)}>
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-2xl w-full max-h-[80vh] flex flex-col" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
              <h4 className="text-sm font-bold text-white truncate">{view.title}</h4>
              <button type="button" onClick={() => setView(null)} className="p-1 text-slate-400 hover:text-white" aria-label="Đóng nội dung">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-4 overflow-y-auto text-xs text-slate-200 whitespace-pre-wrap">{view.content}</div>
          </div>
        </div>
      )}
    </InfoCard>
  );
};

const ProductsByCategoryCard: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  const [scope, setScope] = useState<'current' | 'all'>('current');
  if (!overview) return <InfoCard title="…">{null}</InfoCard>;
  const grouped = overview.products_by_category || {};
  const entries = Object.entries(grouped)
    .map(([key, value]) => {
      const v = typeof value === 'object' && value !== null
        ? (value as { name: string; count: number; in_session?: number; out_of_session?: number })
        : { name: '', count: 0, in_session: 0, out_of_session: 0 };
      const shown = scope === 'current' ? (v.in_session ?? 0) : v.count;
      return [key, { ...v, shown }] as const;
    })
    .sort((a, b) => b[1].shown - a[1].shown);
  const max = Math.max(1, ...entries.map(([, v]) => v.shown));
  return (
    <InfoCard title={t('knowledgeBase.productsByCategoryLabel')}>
      <div className="flex items-center gap-2 mb-2 text-[11px]">
        <button
          type="button"
          onClick={() => setScope('current')}
          aria-pressed={scope === 'current'}
          className={`px-2 py-1 rounded-lg border font-semibold ${scope === 'current' ? 'bg-cyan-600/20 border-cyan-500/50 text-cyan-200' : 'border-slate-700 text-slate-400'}`}
        >
          Trong phiên ({overview.products_in_current_session.toLocaleString('vi-VN')})
        </button>
        <button
          type="button"
          onClick={() => setScope('all')}
          aria-pressed={scope === 'all'}
          className={`px-2 py-1 rounded-lg border font-semibold ${scope === 'all' ? 'bg-cyan-600/20 border-cyan-500/50 text-cyan-200' : 'border-slate-700 text-slate-400'}`}
        >
          Toàn hệ thống ({overview.products_total.toLocaleString('vi-VN')})
        </button>
      </div>
      <div className="space-y-1.5 text-xs max-h-64 overflow-y-auto pr-1">
        {entries.length === 0 && <div className="text-slate-500">—</div>}
        {entries.map(([key, info]) => {
          const unresolved = !info.name;
          return (
            <div key={key} title={unresolved ? `ID: ${key}` : `Trong phiên: ${(info.in_session ?? 0).toLocaleString('vi-VN')} · Ngoài phiên: ${(info.out_of_session ?? 0).toLocaleString('vi-VN')}`}>
              <div className="flex justify-between gap-2">
                <span className="truncate text-slate-200">
                  {unresolved ? t('knowledgeBase.noCategory') : info.name}
                </span>
                <span className="font-mono text-cyan-300">{info.shown.toLocaleString('vi-VN')}</span>
              </div>
              <div className="h-1.5 bg-slate-800 rounded-full overflow-hidden mt-0.5">
                <div className="h-full bg-cyan-500" style={{ width: `${Math.round((info.shown / max) * 100)}%` }} />
              </div>
            </div>
          );
        })}
        <div className="pt-2 mt-2 border-t border-slate-800 text-[10px] text-slate-500">
          {t('products.title')}: {overview.products_in_current_session.toLocaleString('vi-VN')} ({t('knowledgeBase.productsInSession')}) · {overview.products_out_of_current_session.toLocaleString('vi-VN')} ({t('knowledgeBase.productsOutOfSession')})
        </div>
      </div>
    </InfoCard>
  );
};

const ExcludedDocsBlock: React.FC<{ overview: KBOverviewResponse | null }> = ({ overview }) => {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const excluded = overview?.excluded_documents || [];
  const pageSize = 20;
  const pageCount = Math.max(1, Math.ceil(excluded.length / pageSize));
  const rows = excluded.slice((page - 1) * pageSize, page * pageSize);
  return (
    <div>
      <h4 className="text-xs font-bold text-slate-200 mb-2">{t('knowledgeBase.excludedLabel')} ({excluded.length.toLocaleString('vi-VN')})</h4>
      {excluded.length === 0 ? (
        <p className="text-xs text-slate-500">{t('knowledgeBase.excludedEmpty')}</p>
      ) : (
        <>
          <div className="space-y-1 text-xs">
            {rows.map((d) => (
              <div key={d.version_id} className="grid grid-cols-[1fr_auto] gap-2 items-center py-1 border-b border-slate-800/40 last:border-b-0">
                <span className="truncate text-slate-300" title={d.title}>
                  {d.title}
                  <span className="ml-1 text-[10px] text-slate-500">({t(`knowledgeBase.kind_${d.kind || 'other'}`)})</span>
                </span>
                <span className="text-[10px] text-slate-500 truncate max-w-[220px]" title={d.reason}>{d.reason}</span>
              </div>
            ))}
          </div>
          {pageCount > 1 && (
            <div className="flex items-center gap-2 mt-2 text-[11px] text-slate-400">
              <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="px-2 py-1 border border-slate-700 rounded disabled:opacity-40">Trước</button>
              <span>Trang {page.toLocaleString('vi-VN')} / {pageCount.toLocaleString('vi-VN')}</span>
              <button type="button" disabled={page >= pageCount} onClick={() => setPage((p) => Math.min(pageCount, p + 1))} className="px-2 py-1 border border-slate-700 rounded disabled:opacity-40">Sau</button>
            </div>
          )}
        </>
      )}
    </div>
  );
};

const SessionHistoryBlock: React.FC<{ history: DocxSessionSummary[] }> = ({ history }) => {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const pageSize = 10;
  const pageCount = Math.max(1, Math.ceil(history.length / pageSize));
  const rows = history.slice((page - 1) * pageSize, page * pageSize);
  return (
    <div>
      <h4 className="text-xs font-bold text-slate-200 mb-2">{t('knowledgeBase.historyLabel')} ({history.length.toLocaleString('vi-VN')})</h4>
      {history.length === 0 ? (
        <p className="text-xs text-slate-500">{t('knowledgeBase.historyEmpty')}</p>
      ) : (
        <>
          <div className="space-y-1">
            {rows.map((s) => (
              <div key={s.session_no} className="border-b border-slate-800/40 last:border-b-0 py-1">
                <SessionLine session={s} />
              </div>
            ))}
          </div>
          {pageCount > 1 && (
            <div className="flex items-center gap-2 mt-2 text-[11px] text-slate-400">
              <button type="button" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} className="px-2 py-1 border border-slate-700 rounded disabled:opacity-40">Trước</button>
              <span>Trang {page.toLocaleString('vi-VN')} / {pageCount.toLocaleString('vi-VN')}</span>
              <button type="button" disabled={page >= pageCount} onClick={() => setPage((p) => Math.min(pageCount, p + 1))} className="px-2 py-1 border border-slate-700 rounded disabled:opacity-40">Sau</button>
            </div>
          )}
        </>
      )}
    </div>
  );
};

const SessionLine: React.FC<{ session: DocxSessionSummary; highlight?: boolean }> = ({ session, highlight }) => (
  <div className={`text-xs ${highlight ? 'text-slate-100' : 'text-slate-300'}`}>
    <div className="font-bold">#{session.session_no} — {session.session_name || session.filename}</div>
    <div className="text-[10px] text-slate-500">
      {session.uploaded_by} · {fmtDateTime(session.uploaded_at)}
    </div>
    <div className="text-[10px] text-slate-400">
      {Object.entries(session.counts || {}).map(([k, v]) => `${COUNT_LABELS[k] || k}:${Number(v).toLocaleString('vi-VN')}`).join(' · ')}
    </div>
  </div>
);

// Dung lượng ngữ cảnh nằm trong thông tin nâng cao, đúng mẫu số.
const CapacityAdvanced: React.FC<{
  capacity: KBCapacityResponse | null;
  rebuilding: boolean;
  onRebuild: () => void;
  canRebuild: boolean;
}> = ({ capacity, rebuilding, onRebuild, canRebuild }) => {
  const { t } = useTranslation();
  if (!capacity) return null;
  const pct = Math.min(100, Math.max(0, capacity.usage_percent));
  return (
    <details className="bg-slate-900 border border-slate-800 rounded-2xl p-5 text-xs text-slate-300">
      <summary className="cursor-pointer font-bold text-white text-sm">Thông tin nâng cao</summary>
      <div className="mt-3 space-y-2">
        <div className="font-mono text-slate-100">
          {capacity.total_tokens.toLocaleString('vi-VN')} / {capacity.configured_context_limit.toLocaleString('vi-VN')} token
        </div>
        <div className="h-3 bg-slate-800 rounded-full overflow-hidden border border-slate-700">
          <div className={`h-full ${capacity.warning ? 'bg-rose-500' : 'bg-cyan-500'}`} style={{ width: `${pct}%` }} />
        </div>
        <p className="text-[11px] text-slate-500">
          Tỉ lệ trên ngân sách nguồn đang chạy (num_ctx {capacity.configured_context_limit.toLocaleString('vi-VN')}, dự trữ {capacity.b_eff.toLocaleString('vi-VN')} token hiệu dụng). Giới hạn lý thuyết của model {capacity.model_max_tokens.toLocaleString('vi-VN')} token chỉ để tham khảo.
        </p>
        <div className="flex items-center justify-between pt-2 border-t border-slate-800">
          <span className="text-slate-400">Chế độ dựng ngữ cảnh dự kiến: <span className="font-mono text-cyan-300">{capacity.predicted_mode}</span></span>
          {canRebuild && (
            <button
              type="button"
              onClick={onRebuild}
              disabled={rebuilding}
              title="Dựng lại bản dữ liệu tri thức (tác vụ nặng)"
              className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 text-white text-xs font-bold inline-flex items-center gap-1.5"
            >
              {rebuilding ? <RefreshCcw className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
              {rebuilding ? t('knowledgeBase.rebuilding') : t('knowledgeBase.rebuildButton')}
            </button>
          )}
        </div>
      </div>
    </details>
  );
};

const InfoCard: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 shadow-xl">
    <h3 className="text-sm font-bold text-slate-100 mb-3">{title}</h3>
    {children}
  </div>
);

export default Knowledge;
