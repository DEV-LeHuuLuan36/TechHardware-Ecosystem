/**
 * T4.3 — Marketing Studio (Sinh nội dung marketing có ràng buộc).
 *
 * Same shape as ContentStudio (T4.2) but:
 *   - Two content types: ``marketing_post`` (Facebook) and
 *     ``marketing_description`` (mô tả sản phẩm).
 *   - ``marketing_post`` requires ``selected_product_ids``; the
 *     backend returns 422 if missing. We surface that to the user.
 *   - ``marketing_description`` requires a single ``target_product_id``
 *     (also 422 if missing). We render a product picker that drives
 *     both the request body and the SpecPreviewCard so Sales can see
 *     EXACTLY which specs the BR-09 validator will allow before
 *     clicking "Tạo nội dung".
 *   - The validator's BR-09 warnings land in ``spec_warnings`` on the
 *     response. We render them as a yellow badge list above the
 *     editable draft so Sales can fix the LLM's mistakes before
 *     publishing.
 */
import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ClipboardCopy,
  Loader2,
  Save,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { contentAPI, productsAPI, getErrorMessage } from '../services/api';
import { SpecPreviewCard } from '../components/SpecPreviewCard';

type MarketingType = 'marketing_post' | 'marketing_description';
type Tone =
  | 'friendly'
  | 'formal'
  | 'concise'
  | 'persuasive'
  | 'informative'
  | 'playful';
type Channel = 'facebook' | 'website' | 'zalo';

interface DraftItem {
  id: string;
  content_type: MarketingType;
  title: string | null;
  source_query: string;
  content_generated: string;
  content_final: string | null;
  created_at: string;
  edited_at: string | null;
  snapshot_version: number;
  spec_warnings: string[];
}

interface ProductOption {
  id: string;
  name: string;
  brand: string;
  model_family: string;
}

const TYPE_LABEL: Record<MarketingType, string> = {
  marketing_post: 'Bài Facebook',
  marketing_description: 'Mô tả sản phẩm',
};

const TONE_LABEL: Record<Tone, string> = {
  friendly: 'Thân thiện',
  formal: 'Trang trọng',
  concise: 'Ngắn gọn',
  persuasive: 'Thuyết phục',
  informative: 'Thông tin',
  playful: 'Vui nhộn',
};

const CHANNEL_LABEL: Record<Channel, string> = {
  facebook: 'Facebook / Fanpage',
  website: 'Website',
  zalo: 'Zalo OA',
};

export const MarketingStudio: React.FC = () => {
  const [contentType, setContentType] = useState<MarketingType>('marketing_post');
  const [tone, setTone] = useState<Tone>('persuasive');
  const [channel, setChannel] = useState<Channel>('facebook');
  const [sourceQuery, setSourceQuery] = useState('');
  const [targetProductId, setTargetProductId] = useState<string>('');
  const [selectedProductIds, setSelectedProductIds] = useState<string[]>([]);
  const [products, setProducts] = useState<ProductOption[]>([]);
  const [productsLoading, setProductsLoading] = useState(false);
  const [editableContent, setEditableContent] = useState('');
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [generatedSnapshot, setGeneratedSnapshot] = useState('');
  const [specWarnings, setSpecWarnings] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<DraftItem[]>([]);

  // Load the first 50 products for the picker — enough for picker UX
  // without pulling the entire catalogue (60 products seeded).
  useEffect(() => {
    void (async () => {
      setProductsLoading(true);
      try {
        const res = await productsAPI.list({ limit: 50 });
        const items = (res.data.items || []) as any[];
        setProducts(items.map((p) => ({
          id: p.id,
          name: p.name,
          brand: p.brand,
          model_family: p.model_family,
        })));
      } catch {
        // Non-blocking — picker will just be empty.
      } finally {
        setProductsLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    void loadDrafts();
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 2400);
    return () => clearTimeout(t);
  }, [toast]);

  async function loadDrafts() {
    try {
      const res = await contentAPI.list(50);
      const items = ((res.data.items || []) as DraftItem[]).filter(
        (d) =>
          d.content_type === 'marketing_post' ||
          d.content_type === 'marketing_description',
      );
      setDrafts(items);
    } catch {
      // Silent — list failure is non-blocking.
    }
  }

  const activeProductId =
    contentType === 'marketing_description'
      ? targetProductId
      : selectedProductIds[0] || '';

  const activeProduct = useMemo(
    () => products.find((p) => p.id === activeProductId),
    [products, activeProductId],
  );

  function handleGenerate() {
    const query = sourceQuery.trim();
    if (!query || query.length < 5) {
      setError('Nhập ít nhất 5 ký tự mô tả yêu cầu.');
      return;
    }
    if (contentType === 'marketing_post') {
      if (selectedProductIds.length === 0) {
        setError(
          'Bài Facebook cần ít nhất một sản phẩm đích để BR-09 validator ' +
            'đối chiếu thông số. Hãy chọn sản phẩm bên dưới.',
        );
        return;
      }
    } else {
      if (!targetProductId) {
        setError('Mô tả sản phẩm cần đúng một sản phẩm đích.');
        return;
      }
    }
    setLoading(true);
    setError(null);
    setSpecWarnings([]);
    void (async () => {
      try {
        const res = await contentAPI.consult({
          content_type: contentType,
          source_query: query,
          tone,
          channel: contentType === 'marketing_post' ? channel : undefined,
          selected_product_ids:
            contentType === 'marketing_post'
              ? selectedProductIds
              : targetProductId
              ? [targetProductId]
              : undefined,
          target_product_id:
            contentType === 'marketing_description'
              ? targetProductId
              : undefined,
        });
        const data = res.data;
        setGeneratedSnapshot(data.content_generated || '');
        setEditableContent(data.content_generated || '');
        setCurrentId(data.id);
        setSpecWarnings(data.spec_warnings || []);
        await loadDrafts();
        if (data.outcome === 'NO_DATA') {
          setToast('Hệ thống chưa có dữ liệu duyệt cho câu hỏi này (BR-08).');
        } else if (data.outcome === 'CORRECTED') {
          // T4.3-fix — BR-09 BLOCKING behaviour. The validator physically
          // rewrote fabricated specs (A14 Bionic → A19 Pro, 128GB →
          // 256GB / 512GB) and escalated outcome to CORRECTED. Sales
          // must see the message changed, not just a count.
          const sw = data.spec_warnings || [];
          const n = sw.length;
          setToast(
            n > 0
              ? `Đã sửa ${n} thông số không khớp dữ liệu.`
              : 'Đã tự sửa nội dung theo dữ liệu hệ thống.',
          );
        } else if ((data.spec_warnings || []).length > 0) {
          setToast(
            `Đã tạo bản nháp, ${data.spec_warnings.length} cảnh báo BR-09.`,
          );
        } else {
          setToast('Đã tạo bản nháp.');
        }
      } catch (e: any) {
        const detail = getErrorMessage(e);
        if (e?.response?.status === 422 && detail) {
          setError(`422: ${detail}`);
        } else {
          setError(detail || 'Không tạo được nội dung. Thử lại hoặc kiểm tra Ollama.');
        }
      } finally {
        setLoading(false);
      }
    })();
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
      setError(getErrorMessage(e, 'Lưu thất bại.'));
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
    setSpecWarnings(d.spec_warnings || []);
    setToast('Đã mở bản nháp.');
  }

  function handleClear() {
    setCurrentId(null);
    setEditableContent('');
    setGeneratedSnapshot('');
    setSourceQuery('');
    setSpecWarnings([]);
    setError(null);
  }

  function toggleProduct(id: string) {
    setSelectedProductIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  }

  const wasEdited =
    !!currentId &&
    !!generatedSnapshot &&
    editableContent !== generatedSnapshot;

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-violet-500/10 border border-violet-500/30 text-violet-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          Soạn nội dung marketing
        </div>
        <h1 className="text-3xl font-bold text-white">Marketing có ràng buộc</h1>
        <p className="text-sm text-slate-400">
          AI sinh bài Facebook và mô tả sản phẩm từ dữ liệu đã duyệt.
          Mọi thông số kỹ thuật được Post-Validator BR-09 đối chiếu với
          <span className="text-violet-300"> sản phẩm đích</span> — không phải cả R-set.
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
      {specWarnings.length > 0 && (
        <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-200 text-sm px-4 py-3 space-y-1">
          <div className="flex items-center gap-2 font-semibold">
            <AlertTriangle className="w-4 h-4" />
            {specWarnings.length} cảnh báo BR-09 — thông số có thể bị bịa
          </div>
          <ul className="list-disc pl-6 text-xs space-y-0.5">
            {specWarnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* ===== LEFT: input form ===== */}
        <div className="space-y-4 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Loại nội dung
            </label>
            <div className="grid grid-cols-2 gap-2">
              {(Object.keys(TYPE_LABEL) as MarketingType[]).map((ct) => (
                <button
                  key={ct}
                  type="button"
                  onClick={() => setContentType(ct)}
                  className={`text-xs font-medium px-3 py-2 rounded-lg border transition-colors ${
                    contentType === ct
                      ? 'bg-violet-500/15 border-violet-500/40 text-violet-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {TYPE_LABEL[ct]}
                </button>
              ))}
            </div>
          </div>

          {contentType === 'marketing_post' && (
            <div>
              <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
                Kênh đăng
              </label>
              <div className="flex gap-2">
                {(Object.keys(CHANNEL_LABEL) as Channel[]).map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setChannel(c)}
                    className={`text-xs font-medium px-3 py-1.5 rounded-full border transition-colors ${
                      channel === c
                        ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300'
                        : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                    }`}
                  >
                    {CHANNEL_LABEL[c]}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Giọng văn
            </label>
            <div className="flex flex-wrap gap-2">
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
              Sản phẩm đích <span className="text-amber-400">(bắt buộc)</span>
            </label>
            {productsLoading ? (
              <div className="text-xs text-slate-500 italic px-1">
                Đang tải danh sách sản phẩm…
              </div>
            ) : (
              <>
                {contentType === 'marketing_description' ? (
                  <select
                    value={targetProductId}
                    onChange={(e) => setTargetProductId(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-violet-500"
                  >
                    <option value="">— chọn sản phẩm —</option>
                    {products.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="max-h-40 overflow-y-auto bg-slate-950 border border-slate-700 rounded-lg p-2 space-y-1">
                    {products.length === 0 ? (
                      <div className="text-xs text-slate-500 italic px-1">
                        Không có sản phẩm. Kiểm tra seed.
                      </div>
                    ) : (
                      products.map((p) => (
                        <label
                          key={p.id}
                          className="flex items-center gap-2 text-xs text-slate-200 hover:bg-slate-800/40 px-2 py-1 rounded cursor-pointer"
                        >
                          <input
                            type="checkbox"
                            checked={selectedProductIds.includes(p.id)}
                            onChange={() => toggleProduct(p.id)}
                            className="accent-violet-500"
                          />
                          <span className="truncate">{p.name}</span>
                          <span className="text-slate-500 ml-auto">
                            {p.brand}
                          </span>
                        </label>
                      ))
                    )}
                  </div>
                )}
              </>
            )}
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              Yêu cầu / chủ đề
            </label>
            <textarea
              value={sourceQuery}
              onChange={(e) => setSourceQuery(e.target.value)}
              rows={4}
              placeholder={
                contentType === 'marketing_post'
                  ? 'VD: Bài Facebook quảng cáo iPhone 18 Pro nhân dịp ra mắt.'
                  : 'VD: Mô tả sản phẩm cho trang chi tiết iPhone 18 Pro.'
              }
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-violet-500"
            />
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={handleGenerate}
              disabled={loading}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-violet-500 hover:bg-violet-400 disabled:bg-violet-700 text-slate-950 font-semibold text-sm transition-colors"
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

        {/* ===== RIGHT: editable result + SpecPreviewCard ===== */}
        <div className="space-y-4">
          <SpecPreviewCard
            productId={activeProductId}
            productName={activeProduct?.name || null}
            brand={activeProduct?.brand || null}
          />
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
              rows={14}
              placeholder="Bản nháp sẽ xuất hiện ở đây sau khi bấm Tạo nội dung."
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-violet-500 font-mono"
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
      </div>

      {/* ===== Drafts list ===== */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-slate-200 uppercase tracking-wide">
          Bản nháp marketing gần đây
        </h2>
        {drafts.length === 0 ? (
          <p className="text-sm text-slate-500 italic">
            Chưa có bản nháp marketing nào.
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
                      <span className="text-[10px] px-2 py-0.5 rounded-full bg-violet-500/10 border border-violet-500/30 text-violet-300 font-semibold whitespace-nowrap">
                        {TYPE_LABEL[d.content_type]}
                      </span>
                      <span className="text-sm text-slate-200 truncate">
                        {d.title || d.source_query.slice(0, 80)}
                      </span>
                      {d.spec_warnings && d.spec_warnings.length > 0 && (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-300 whitespace-nowrap">
                          ⚠ {d.spec_warnings.length} BR-09
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-slate-500 whitespace-nowrap">
                      {d.edited_at && (
                        <span className="text-emerald-400">đã sửa</span>
                      )}
                      <span>{new Date(d.created_at).toLocaleString('vi-VN')}</span>
                    </div>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
};

export default MarketingStudio;
