/**
 * T4.2 — Content Studio (Soạn nội dung tư vấn).
 *
 * Wires the frontend to ``POST /api/v1/content/consult`` (UC-I03) and
 * the two companion routes ``PATCH`` (UC-I04) + ``GET`` (list).
 *
 * Flow:
 *   1. Sales picks one of three content types, types a query, clicks "Tạo nội dung".
 *   2. The backend calls CAA -> LLM -> Post-Validator, then saves both
 *      ``content_generated`` (AI output, never mutated) and
 *      ``content_final`` (initially the same; editable).
 *   3. Sales can edit the textarea freely, then click "Lưu bản sửa" to PATCH.
 *   4. The right-hand panel lists drafts so Sales can re-open and copy.
 */
import React, { useEffect, useState } from 'react';
import {
  ClipboardCopy,
  Loader2,
  Save,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { contentAPI } from '../services/api';

type ContentType = 'customer_reply' | 'quote_email' | 'cskh_script';
type Tone = 'friendly' | 'formal' | 'concise';

interface DraftItem {
  id: string;
  content_type: ContentType;
  title: string | null;
  source_query: string;
  content_generated: string;
  content_final: string | null;
  created_at: string;
  edited_at: string | null;
  snapshot_version: number;
}

const CONTENT_TYPE_LABEL: Record<ContentType, string> = {
  customer_reply: 'Trả lời khách hàng',
  quote_email: 'Báo giá số lượng lớn',
  cskh_script: 'Kịch bản CSKH / Zalo',
};

const TONE_LABEL: Record<Tone, string> = {
  friendly: 'Thân thiện',
  formal: 'Trang trọng',
  concise: 'Ngắn gọn',
};

export const ContentStudio: React.FC = () => {
  const [contentType, setContentType] = useState<ContentType>('customer_reply');
  const [tone, setTone] = useState<Tone>('friendly');
  const [sourceQuery, setSourceQuery] = useState('');
  const [editableContent, setEditableContent] = useState('');
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [generatedSnapshot, setGeneratedSnapshot] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftItem[]>([]);

  useEffect(() => {
    void loadDrafts();
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 2200);
    return () => clearTimeout(t);
  }, [toast]);

  async function loadDrafts() {
    try {
      const res = await contentAPI.list(20);
      const items = (res.data.items || []) as DraftItem[];
      setDrafts(items);
    } catch {
      // Silent — list failure is non-blocking on first load.
    }
  }

  async function handleGenerate() {
    const query = sourceQuery.trim();
    if (!query || query.length < 5) {
      setError('Nhập ít nhất 5 ký tự mô tả yêu cầu.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await contentAPI.consult({
        content_type: contentType,
        source_query: query,
        tone,
      });
      const data = res.data;
      setGeneratedSnapshot(data.content_generated || '');
      setEditableContent(data.content_generated || '');
      setCurrentId(data.id);
      await loadDrafts();
      if (data.outcome === 'NO_DATA') {
        setToast(
          'Hệ thống chưa có dữ liệu duyệt cho câu hỏi này (BR-08).',
        );
      } else {
        setToast('Đã tạo bản nháp.');
      }
    } catch (e: any) {
      setError(
        e?.response?.data?.detail ||
          'Không tạo được nội dung. Thử lại hoặc kiểm tra Ollama.',
      );
    } finally {
      setLoading(false);
    }
  }

  async function handleSave() {
    if (!currentId) return;
    setSaving(true);
    try {
      await contentAPI.patch(currentId, {
        content: editableContent,
        title: null,
      });
      setToast('Đã lưu bản Sales sửa.');
      await loadDrafts();
    } catch (e: any) {
      setError(e?.response?.data?.detail || 'Lưu thất bại.');
    } finally {
      setSaving(false);
    }
  }

  async function handleCopy() {
    if (!editableContent) return;
    try {
      await navigator.clipboard.writeText(editableContent);
      setToast('Đã sao chép vào clipboard.');
    } catch {
      setError('Trình duyệt chặn copy. Bôi đen và Ctrl+C thủ công.');
    }
  }

  function handleLoadDraft(d: DraftItem) {
    setCurrentId(d.id);
    setContentType(d.content_type);
    setGeneratedSnapshot(d.content_generated);
    setEditableContent(d.content_final || d.content_generated);
    setSourceQuery(d.source_query);
    setToast('Đã mở bản nháp.');
  }

  function handleClear() {
    setCurrentId(null);
    setEditableContent('');
    setGeneratedSnapshot('');
    setSourceQuery('');
    setError(null);
  }

  const wasEdited =
    !!currentId &&
    !!generatedSnapshot &&
    editableContent !== generatedSnapshot;

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          Soạn nội dung tư vấn
        </div>
        <h1 className="text-3xl font-bold text-white">Soạn nội dung bằng AI</h1>
        <p className="text-sm text-slate-400">
          AI sinh bản nháp từ dữ liệu đã duyệt trong hệ thống. Sales có thể sửa trực tiếp
          rồi lưu hoặc sao chép để gửi khách.
        </p>
      </header>

      {toast && (
        <div className="rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-sm px-4 py-2">
          {toast}
        </div>
      )}
      {error && (
        <div className="rounded-lg bg-red-500/10 border border-red-500/30 text-red-300 text-sm px-4 py-2">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* ===== LEFT: input form ===== */}
        <div className="space-y-4 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Loại nội dung
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              {(Object.keys(CONTENT_TYPE_LABEL) as ContentType[]).map((ct) => (
                <button
                  key={ct}
                  type="button"
                  onClick={() => setContentType(ct)}
                  className={`text-xs font-medium px-3 py-2 rounded-lg border transition-colors ${
                    contentType === ct
                      ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {CONTENT_TYPE_LABEL[ct]}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Giọng văn
            </label>
            <div className="flex gap-2">
              {(Object.keys(TONE_LABEL) as Tone[]).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTone(t)}
                  className={`text-xs font-medium px-3 py-1.5 rounded-full border transition-colors ${
                    tone === t
                      ? 'bg-violet-500/15 border-violet-500/40 text-violet-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {TONE_LABEL[t]}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Yêu cầu / câu hỏi của khách
            </label>
            <textarea
              value={sourceQuery}
              onChange={(e) => setSourceQuery(e.target.value)}
              rows={5}
              placeholder={
                contentType === 'quote_email'
                  ? 'VD: Khách doanh nghiệp cần 30 iPhone 18 Pro 256GB, giao trong tháng 10.'
                  : contentType === 'cskh_script'
                  ? 'VD: Khách mua 14 ngày hỏi thủ tục đổi trả khi màn hình sọc.'
                  : 'VD: Khách hỏi iPhone 18 Pro 256GB giá bao nhiêu, bảo hành ra sao.'
              }
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
            />
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={handleGenerate}
              disabled={loading}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 disabled:bg-cyan-700 text-slate-950 font-semibold text-sm transition-colors"
            >
              {loading ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Đang tạo...
                </>
              ) : (
                <>
                  <Sparkles className="w-4 h-4" />
                  Tạo nội dung
                </>
              )}
            </button>
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              Xoá form
            </button>
          </div>
        </div>

        {/* ===== RIGHT: editable result ===== */}
        <div className="space-y-3 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div className="flex items-center justify-between">
            <label className="block text-xs uppercase tracking-wide text-slate-400">
              Bản nháp (có thể sửa trực tiếp)
            </label>
            {currentId && (
              <span className="text-[10px] text-slate-500 font-mono">
                #{currentId.slice(-6)}
                {wasEdited && ' · đã sửa'}
              </span>
            )}
          </div>
          <textarea
            value={editableContent}
            onChange={(e) => setEditableContent(e.target.value)}
            rows={18}
            placeholder="Bản nháp sẽ xuất hiện ở đây sau khi bấm Tạo nội dung."
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500 font-mono"
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={handleSave}
              disabled={!currentId || saving}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:bg-emerald-900 disabled:text-emerald-400 text-slate-950 font-semibold text-sm transition-colors"
            >
              {saving ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Save className="w-4 h-4" />
              )}
              Lưu bản sửa
            </button>
            <button
              type="button"
              onClick={handleCopy}
              disabled={!editableContent}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:bg-slate-900 disabled:text-slate-500 text-slate-100 text-sm transition-colors"
            >
              <ClipboardCopy className="w-4 h-4" />
              Sao chép
            </button>
          </div>
        </div>
      </div>

      {/* ===== Drafts list ===== */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-slate-200 uppercase tracking-wide">
          Nội dung đã soạn gần đây
        </h2>
        {drafts.length === 0 ? (
          <p className="text-sm text-slate-500 italic">
            Chưa có bản nháp nào. Bấm "Tạo nội dung" để bắt đầu.
          </p>
        ) : (
          <ul className="divide-y divide-slate-800 bg-slate-900/40 border border-slate-800 rounded-xl">
            {drafts.map((d) => (
              <li key={d.id}>
                <button
                  type="button"
                  onClick={() => handleLoadDraft(d)}
                  className="w-full text-left px-4 py-3 hover:bg-slate-800/40 transition-colors"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="text-[10px] px-2 py-0.5 rounded-full bg-cyan-500/10 border border-cyan-500/30 text-cyan-300 font-semibold whitespace-nowrap">
                        {CONTENT_TYPE_LABEL[d.content_type]}
                      </span>
                      <span className="text-sm text-slate-200 truncate">
                        {d.title || d.source_query.slice(0, 80)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-slate-500 whitespace-nowrap">
                      {d.edited_at && (
                        <span className="text-emerald-400">đã sửa</span>
                      )}
                      <span>{new Date(d.created_at).toLocaleString('vi-VN')}</span>
                    </div>
                  </div>
                  {d.content_final && d.content_final !== d.content_generated && (
                    <p className="text-xs text-slate-500 mt-1 line-clamp-2">
                      Bản Sales sửa: {d.content_final.slice(0, 120)}…
                    </p>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
};

export default ContentStudio;
