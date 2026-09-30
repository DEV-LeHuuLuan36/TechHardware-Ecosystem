                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  
import React, { useEffect, useState } from 'react';
import {
  ClipboardCopy,
  Loader2,
  Save,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { contentAPI, getErrorMessage } from '../services/api';
import { useTranslation } from '../context/I18nContext';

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

const CONTENT_TYPE_LABEL_KEY: Record<ContentType, string> = {
  customer_reply: 'contentStudio.typeCustomerReply',
  quote_email: 'contentStudio.typeQuoteEmail',
  cskh_script: 'contentStudio.typeCskhScript',
};

/** Map unknown / legacy content_type values to a safe label key. */
function contentTypeLabelKey(value: unknown): string {
  if (typeof value === 'string' && value in CONTENT_TYPE_LABEL_KEY) {
    return CONTENT_TYPE_LABEL_KEY[value as ContentType];
  }
  return 'contentStudio.unknownType';
}

const TONE_LABEL_KEY: Record<Tone, string> = {
  friendly: 'contentStudio.toneFriendly',
  formal: 'contentStudio.toneFormal',
  concise: 'contentStudio.toneConcise',
};

export const ContentStudio: React.FC = () => {
  const { t } = useTranslation();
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
      setError(t('contentStudio.minQuery'));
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
        setToast(t('contentStudio.toastNoData'));
      } else {
        setToast(t('contentStudio.toastCreated'));
      }
    } catch (e: any) {
      setError(getErrorMessage(e, t('contentStudio.errorGenerate')));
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
      setToast(t('contentStudio.toastSaved'));
      await loadDrafts();
    } catch (e: any) {
      setError(getErrorMessage(e, t('contentStudio.errorSave')));
    } finally {
      setSaving(false);
    }
  }

  async function handleCopy() {
    if (!editableContent) return;
    try {
      await navigator.clipboard.writeText(editableContent);
      setToast(t('contentStudio.toastCopied'));
    } catch {
      setError(t('contentStudio.errorCopy'));
    }
  }

  function handleLoadDraft(d: DraftItem) {
    setCurrentId(d.id);
    setContentType(d.content_type);
    setGeneratedSnapshot(d.content_generated);
    setEditableContent(d.content_final || d.content_generated);
    setSourceQuery(d.source_query);
    setToast(t('contentStudio.toastLoaded'));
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

  const placeholder =
    contentType === 'quote_email'
      ? t('contentStudio.placeholderQuote')
      : contentType === 'cskh_script'
        ? t('contentStudio.placeholderCskh')
        : t('contentStudio.placeholderReply');

  return (
    <div className="max-w-6xl mx-auto px-4 py-8 space-y-6">
      <header className="space-y-1">
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
          <Sparkles className="w-3.5 h-3.5" />
          {t('contentStudio.badge')}
        </div>
        <h1 className="text-3xl font-bold text-white">{t('contentStudio.title')}</h1>
        <p className="text-sm text-slate-400">
          {t('contentStudio.subtitle')}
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
              {t('contentStudio.labelContentType')}
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              {(Object.keys(CONTENT_TYPE_LABEL_KEY) as ContentType[]).map((ct) => (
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
                  {t(contentTypeLabelKey(ct))}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs uppercase tracking-wide text-slate-400 mb-2">
              {t('contentStudio.labelTone')}
            </label>
            <div className="flex gap-2">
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
              {t('contentStudio.labelSourceQuery')}
            </label>
            <textarea
              value={sourceQuery}
              onChange={(e) => setSourceQuery(e.target.value)}
              rows={5}
              placeholder={placeholder}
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
                  {t('contentStudio.generating')}
                </>
              ) : (
                <>
                  <Sparkles className="w-4 h-4" />
                  {t('contentStudio.generate')}
                </>
              )}
            </button>
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              {t('contentStudio.clear')}
            </button>
          </div>
        </div>

        {/* ===== RIGHT: editable result ===== */}
        <div className="space-y-3 bg-slate-900/40 border border-slate-800 rounded-xl p-5">
          <div className="flex items-center justify-between">
            <label className="block text-xs uppercase tracking-wide text-slate-400">
              {t('contentStudio.draftLabel')}
            </label>
            {currentId && (
              <span className="text-[10px] text-slate-500 font-mono">
                #{currentId.slice(-6)}
                {wasEdited && ` · ${t('contentStudio.editedSuffix')}`}
              </span>
            )}
          </div>
          <textarea
            value={editableContent}
            onChange={(e) => setEditableContent(e.target.value)}
            rows={18}
            placeholder={t('contentStudio.draftPlaceholder')}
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
              {t('contentStudio.save')}
            </button>
            <button
              type="button"
              onClick={handleCopy}
              disabled={!editableContent}
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:bg-slate-900 disabled:text-slate-500 text-slate-100 text-sm transition-colors"
            >
              <ClipboardCopy className="w-4 h-4" />
              {t('contentStudio.copy')}
            </button>
          </div>
        </div>
      </div>

      {/* ===== Drafts list ===== */}
      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-slate-200 uppercase tracking-wide">
          {t('contentStudio.recentTitle')}
        </h2>
        {drafts.length === 0 ? (
          <p className="text-sm text-slate-500 italic">
            {t('contentStudio.empty')}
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
                        {t(contentTypeLabelKey(d.content_type))}
                      </span>
                      <span className="text-sm text-slate-200 truncate">
                        {d.title || d.source_query.slice(0, 80)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-slate-500 whitespace-nowrap">
                      {d.edited_at && (
                        <span className="text-emerald-400">{t('contentStudio.editedTag')}</span>
                      )}
                      <span>{new Date(d.created_at).toLocaleString('vi-VN')}</span>
                    </div>
                  </div>
                  {d.content_final && d.content_final !== d.content_generated && (
                    <p className="text-xs text-slate-500 mt-1 line-clamp-2">
                      {t('contentStudio.editedPrefix', 'Bản Sales sửa: {excerpt}…')
                        .replace('{excerpt}', d.content_final.slice(0, 120))}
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
