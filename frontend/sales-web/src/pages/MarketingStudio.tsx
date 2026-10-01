                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       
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
import { useTranslation } from '../context/I18nContext';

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

const TYPE_LABEL_KEY: Record<MarketingType, string> = {
  marketing_post: 'marketingStudio.typePost',
  marketing_description: 'marketingStudio.typeDescription',
};

const TONE_LABEL_KEY: Record<Tone, string> = {
  friendly: 'marketingStudio.toneFriendly',
  formal: 'marketingStudio.toneFormal',
  concise: 'marketingStudio.toneConcise',
  persuasive: 'marketingStudio.tonePersuasive',
  informative: 'marketingStudio.toneInformative',
  playful: 'marketingStudio.tonePlayful',
};

const CHANNEL_LABEL_KEY: Record<Channel, string> = {
  facebook: 'marketingStudio.channelFacebook',
  website: 'marketingStudio.channelWebsite',
  zalo: 'marketingStudio.channelZalo',
};

export const MarketingStudio: React.FC = () => {
  const { t } = useTranslation();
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
    const timer = setTimeout(() => setToast(null), 2400);
    return () => clearTimeout(timer);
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
      setError(t('marketingStudio.minQuery'));
      return;
    }
    if (contentType === 'marketing_post') {
      if (selectedProductIds.length === 0) {
        setError(t('marketingStudio.errorNoProductPost'));
        return;
      }
    } else {
      if (!targetProductId) {
        setError(t('marketingStudio.errorNoProductDescription'));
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
          setToast(t('marketingStudio.toastNoData'));
        } else if (data.outcome === 'CORRECTED') {
          const sw = data.spec_warnings || [];
          const n = sw.length;
          setToast(
            n > 0
              ? t('marketingStudio.toastCorrectedWith', '{n}').replace('{n}', String(n))
              : t('marketingStudio.toastCorrectedSilent'),
          );
        } else if ((data.spec_warnings || []).length > 0) {
          setToast(t('marketingStudio.toastWarn', '{n}').replace('{n}', String(data.spec_warnings.length)));
        } else {
          setToast(t('marketingStudio.toastCreated'));
        }
      } catch (e: any) {
        const detail = getErrorMessage(e);
        if (e?.response?.status === 422 && detail) {
          setError(t('marketingStudio.error422', '422: {detail}').replace('{detail}', detail));
        } else {
          setError(detail || t('marketingStudio.errorGenerate'));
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
      setToast(t('marketingStudio.toastSaved'));
      await loadDrafts();
    } catch (e: any) {
      setError(getErrorMessage(e, t('marketingStudio.errorSave')));
    } finally {
      setSaving(false);
    }
  }

  async function handleCopy() {
    if (!editableContent) return;
    try {
      await navigator.clipboard.writeText(editableContent);
      setToast(t('marketingStudio.toastCopied'));
    } catch {
      setError(t('marketingStudio.errorCopy'));
    }
  }

  function handleLoadDraft(d: DraftItem) {
    setCurrentId(d.id);
    setContentType(d.content_type);
    setGeneratedSnapshot(d.content_generated);
    setEditableContent(d.content_final || d.content_generated);
    setSourceQuery(d.source_query);
    setSpecWarnings(d.spec_warnings || []);
    setToast(t('marketingStudio.toastLoaded'));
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

  const placeholder =
    contentType === 'marketing_post'
      ? t('marketingStudio.placeholderPost')
      : t('marketingStudio.placeholderDescription');

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6 flex-1 flex flex-col min-h-0">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-violet-500/10 border border-violet-500/30 text-violet-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          {t('marketingStudio.badge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('marketingStudio.title')}</h1>
        <p className="text-sm text-slate-400">
          {t('marketingStudio.subtitle')}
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
            {t('marketingStudio.warnTitle', '{n}').replace('{n}', String(specWarnings.length))} {t('marketingStudio.warnBody')}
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
              {t('marketingStudio.labelContentType')}
            </label>
            <div className="grid grid-cols-2 gap-2">
              {(Object.keys(TYPE_LABEL_KEY) as MarketingType[]).map((ct) => (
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
                  {t(TYPE_LABEL_KEY[ct])}
                </button>
              ))}
            </div>
          </div>

          {contentType === 'marketing_post' && (
            <div>
              <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
                {t('marketingStudio.labelChannel')}
              </label>
              <div className="flex gap-2">
                {(Object.keys(CHANNEL_LABEL_KEY) as Channel[]).map((c) => (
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
                    {t(CHANNEL_LABEL_KEY[c])}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('marketingStudio.labelTone')}
            </label>
            <div className="flex flex-wrap gap-2">
              {(Object.keys(TONE_LABEL_KEY) as Tone[]).map((tk) => (
                <button
                  key={tk}
                  type="button"
                  onClick={() => setTone(tk)}
                  className={`text-xs font-medium px-3 py-1.5 rounded-full border transition-colors ${
                    tone === tk
                      ? 'bg-violet-500/15 border-violet-500/40 text-violet-300'
                      : 'bg-slate-800/40 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  {t(TONE_LABEL_KEY[tk])}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('marketingStudio.labelTargetProduct')} <span className="text-amber-400">{t('marketingStudio.required')}</span>
            </label>
            {productsLoading ? (
              <div className="text-xs text-slate-500 italic px-1">
                {t('marketingStudio.productsLoading')}
              </div>
            ) : (
              <>
                {contentType === 'marketing_description' ? (
                  <select
                    value={targetProductId}
                    onChange={(e) => setTargetProductId(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-violet-500"
                  >
                    <option value="">{t('marketingStudio.selectProduct')}</option>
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
                        {t('marketingStudio.productsEmpty')}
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
              {t('marketingStudio.labelSourceQuery')}
            </label>
            <textarea
              value={sourceQuery}
              onChange={(e) => setSourceQuery(e.target.value)}
              rows={4}
              placeholder={placeholder}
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
                  {t('marketingStudio.generating')}
                </>
              ) : (
                <>
                  <Sparkles className="w-4 h-4" />
                  {t('marketingStudio.generate')}
                </>
              )}
            </button>
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              {t('marketingStudio.clear')}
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
                {t('marketingStudio.draftLabel')}
              </label>
              {currentId && (
                <span className="text-[10px] text-slate-500 font-mono">
                  #{currentId.slice(-6)}
                  {wasEdited && ` · ${t('marketingStudio.editedSuffix')}`}
                </span>
              )}
            </div>
            <textarea
              value={editableContent}
              onChange={(e) => setEditableContent(e.target.value)}
              rows={14}
              placeholder={t('marketingStudio.draftPlaceholder')}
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
                {t('marketingStudio.save')}
              </button>
              <button
                type="button"
                onClick={handleCopy}
                disabled={!editableContent}
                className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:bg-slate-900 disabled:text-slate-500 text-slate-100 text-sm transition-colors"
              >
                <ClipboardCopy className="w-4 h-4" />
                {t('marketingStudio.copy')}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* ===== Drafts list ===== */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-slate-200 uppercase tracking-wide">
          {t('marketingStudio.recentTitle')}
        </h2>
        {drafts.length === 0 ? (
          <p className="text-sm text-slate-500 italic">
            {t('marketingStudio.empty')}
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
                        {t(TYPE_LABEL_KEY[d.content_type])}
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
                        <span className="text-emerald-400">{t('marketingStudio.editedTag')}</span>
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
