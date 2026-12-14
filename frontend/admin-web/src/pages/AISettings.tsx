import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Bot,
  CheckCircle2,
  RefreshCcw,
  ShieldCheck,
  Database,
} from 'lucide-react';
import { aiAPI, knowledgeBaseAPI } from '../services/api';
import { useTranslation } from '../context/I18nContext';

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return 'Chưa rõ';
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

export const AISettings: React.FC = () => {
  const { t } = useTranslation();
  const [config, setConfig] = useState<any>(null);
  const [kb, setKb] = useState<{ snapshot_version: number; built_at: string | null; total_tokens: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshSuccess, setRefreshSuccess] = useState(false);

  const fetchAll = async () => {
    setLoading(true);
    try {
      const [cfg, ov] = await Promise.all([
        aiAPI.getConfig().then((r) => r.data).catch(() => null),
        knowledgeBaseAPI.overview().then((r) => r.data).catch(() => null),
      ]);
      setConfig(cfg);
      if (ov) setKb({ snapshot_version: ov.snapshot_version, built_at: ov.snapshot_built_at, total_tokens: ov.total_tokens });
      setCheckedAt(new Date().toISOString());
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleRefreshContext = async () => {
    setRefreshing(true);
    try {
      await aiAPI.refreshContext();
      setRefreshSuccess(true);
      setTimeout(() => setRefreshSuccess(false), 3000);
      await fetchAll();
    } catch (err) {
      console.error('Failed to refresh context', err);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">
            {t('aiSettings.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('aiSettings.subtitle')}</p>
        </div>
        <button
          onClick={handleRefreshContext}
          disabled={refreshing}
          title="Làm mới thông tin hiển thị, không dựng lại dữ liệu"
          className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 rounded-xl text-xs font-bold transition-all flex items-center gap-2 cursor-pointer shadow"
        >
          <RefreshCcw className={`w-3.5 h-3.5 text-cyan-400 ${refreshing ? 'animate-spin' : ''}`} />
          <span>{refreshing ? t('aiSettings.refreshing') : t('aiSettings.refresh')}</span>
        </button>
      </div>

      {refreshSuccess && (
        <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
          <CheckCircle2 className="w-4 h-4" />
          <span>{t('aiSettings.refreshSuccess')}</span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2">
              <Bot className="w-5 h-5 text-cyan-400" />
              <h3 className="font-bold text-white text-sm">Trạng thái dịch vụ</h3>
            </div>
            <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded border border-emerald-500/20 flex items-center gap-1">
              <CheckCircle2 className="w-3 h-3" /> {loading ? 'Đang kiểm tra…' : config ? t('aiSettings.statusActive') : 'Chưa rõ'}
            </span>
          </div>
          <div className="space-y-3 text-xs">
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Mô hình đang sử dụng</span>
              <span className="font-mono text-cyan-400 font-bold">
                {config?.ollama_model || 'llama3.1:8b'}
              </span>
            </div>
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">{t('aiSettings.rowHost')}</span>
              <span className="font-mono text-slate-300">
                {config?.ollama_base_url || 'http://127.0.0.1:11434'}
              </span>
            </div>
            <p className="text-[11px] text-slate-500">Lần kiểm tra gần nhất: {checkedAt ? fmtTime(checkedAt) : 'Chưa kiểm tra'}</p>
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800">
            <div className="flex items-center gap-2">
              <Database className="w-5 h-5 text-cyan-400" />
              <h3 className="font-bold text-white text-sm">Nguồn tri thức</h3>
            </div>
            <Link to="/knowledge" className="text-[11px] text-cyan-300 hover:underline font-semibold">
              Xem kho tri thức
            </Link>
          </div>
          <div className="space-y-3 text-xs">
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Bản dữ liệu đang dùng</span>
              <span className="font-mono text-cyan-300">v{kb?.snapshot_version ?? '?'}</span>
            </div>
            <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
              <span className="text-slate-400">Cập nhật</span>
              <span className="text-slate-200">{fmtTime(kb?.built_at)}</span>
            </div>
            <p className="text-[11px] text-slate-500">
              Số token {(kb?.total_tokens ?? 0).toLocaleString('vi-VN')} thuộc bản dữ liệu trên. Dựng lại dữ liệu thực hiện ở trang Kho tri thức.
            </p>
          </div>
        </div>
      </div>

      <details className="bg-slate-900 border border-slate-800 rounded-2xl p-6 text-xs text-slate-300">
        <summary className="cursor-pointer font-bold text-white text-sm">Thiết lập nâng cao</summary>
        <div className="mt-3 space-y-2">
          <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
            <span className="text-slate-400">Ngữ cảnh chạy (num_ctx)</span>
            <span className="font-mono text-slate-200">{config?.num_ctx ?? 16384} (chỉ đọc)</span>
          </div>
          <div className="flex justify-between p-3 bg-slate-950 rounded-lg border border-slate-800">
            <span className="text-slate-400">Kiểm tra dữ liệu trước khi trả lời</span>
            <span className="font-bold text-emerald-400 flex items-center gap-1">
              <ShieldCheck className="w-3.5 h-3.5" /> Bật
            </span>
          </div>
          <p className="text-[11px] text-slate-500">Các ô trên chỉ đọc. Mọi thay đổi cấu hình do quản trị hệ thống thực hiện, không đổi ngầm khi mở trang.</p>
        </div>
      </details>
    </div>
  );
};
