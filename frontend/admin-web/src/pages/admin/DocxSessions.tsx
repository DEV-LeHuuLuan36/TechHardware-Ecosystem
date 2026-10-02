import React, { useState } from 'react';
import {
  Upload,
  FileText,
  AlertCircle,
  CheckCircle2,
  RefreshCw,
} from 'lucide-react';
import {
  docxSessionsAPI,
  DocxPreviewResponse,
  downloadFile,
  getErrorMessage,
  getErrorCategory,
  getErrorCategoryLabel,
} from '../../services/api';
import { useTranslation } from '../../context/I18nContext';
import { useAuth } from '../../context/AuthContext';
import { canDo } from '../../permissions';

/** DOCX session upload page.
 *
 * - SALES_MANAGER + SYSTEM_ADMIN: full upload + submit + preview.
 * - PRODUCT_ADMIN: read-only (template + current session download).
 *   Upload/preview/submit controls are hidden.
 */
export const DocxSessions: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canUpload = canDo(user?.role, 'docxSessions', 'upload');

  const [file, setFile] = useState<File | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<File[]>([]);
  const [sessionName, setSessionName] = useState('');
  const [preview, setPreview] = useState<DocxPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submittedNo, setSubmittedNo] = useState<number | null>(null);

  const MAX_ATTACH = 10;
  const MAX_ATTACH_BYTES = 10 * 1024 * 1024;
  const ALLOWED_EXT = ['.pdf', '.docx', '.txt', '.md'];
  const tooBig = attachedFiles.some((f) => f.size > MAX_ATTACH_BYTES);
  const badExt = attachedFiles.some(
    (f) => !ALLOWED_EXT.some((ext) => f.name.toLowerCase().endsWith(ext))
  );
  const attachDisabled = attachedFiles.length > MAX_ATTACH || tooBig || badExt;

  const handlePreview = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    setSubmittedNo(null);
    try {
      const { data } = await docxSessionsAPI.preview(file, sessionName || undefined, attachedFiles);
      setPreview(data);
    } catch (e: any) {
      const cat = getErrorCategory(e);
      setError(getErrorCategoryLabel(cat, t) + ' — ' + getErrorMessage(e, t('docxSessions.submitError')));
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = async () => {
    if (!file) return;
    setSubmitting(true);
    setError(null);
    try {
      const { data } = await docxSessionsAPI.submit(file, sessionName || undefined, attachedFiles);
      if (data?.ok && data.session) {
        setSubmittedNo(data.session.session_no || 0);
        setPreview(null);
        setFile(null);
        setAttachedFiles([]);
        setSessionName('');
      } else {
        setError(getErrorMessage(data, t('docxSessions.submitError')));
      }
    } catch (e: any) {
      setError(getErrorMessage(e, t('docxSessions.submitError')));
    } finally {
      setSubmitting(false);
    }
  };

  const handleDownloadTemplate = async () => {
    setError(null);
    const result = await downloadFile('/docx-sessions/template', {
      fallbackName: 'session_template.docx',
      errorLabel: t('docxSessions.downloadError'),
    });
    if (result.ok === false) {
      setError(result.message);
    }
  };

  const handleDownloadCurrent = async () => {
    setError(null);
    const result = await downloadFile('/docx-sessions/current/download', {
      fallbackName: 'current_session.docx',
      errorLabel: t('docxSessions.downloadError'),
    });
    if (result.ok === false) {
      setError(result.message);
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
        <h2 className="text-base font-semibold text-slate-100">
          {t('docxSessions.sectionTitle')}
        </h2>
        <p className="text-xs text-slate-400">
          {t('docxSessions.sectionSubtitle', {
            sm: t('roles.SALES_MANAGER'),
            admin: t('roles.SYSTEM_ADMIN'),
          })}
        </p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={handleDownloadTemplate}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 border border-slate-600"
          >
            <FileText size={14} /> {t('docxSessions.downloadTemplate')}
          </button>
          <button
            type="button"
            onClick={handleDownloadCurrent}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 border border-slate-600"
          >
            <FileText size={14} /> {t('docxSessions.downloadCurrent')}
          </button>
        </div>
        {canUpload && (
          <>
            <label className="block text-xs font-medium text-slate-300 mt-2">
              {t('docxSessions.sessionNameLabel')}
            </label>
            <input
              type="text"
              value={sessionName}
              onChange={e => setSessionName(e.target.value)}
              placeholder={t('docxSessions.sessionNamePlaceholder')}
              className="w-full bg-slate-800 text-slate-200 text-sm rounded px-3 py-2 border border-slate-600 focus:border-cyan-400 focus:outline-none"
            />
            <label className="block text-xs font-medium text-slate-300 mt-2">
              {t('docxSessions.chooseFile')}
            </label>
            <input
              type="file"
              accept=".docx"
              onChange={e => {
                setFile(e.target.files?.[0] ?? null);
                setPreview(null);
                setSubmittedNo(null);
              }}
              className="block w-full text-sm text-slate-300
                file:mr-3 file:py-2 file:px-4
                file:rounded-md file:border-0 file:text-sm file:font-medium
                file:bg-cyan-500/15 file:text-cyan-300 hover:file:bg-cyan-500/25"
            />
            <label className="block text-xs font-medium text-slate-300 mt-3">
              {t('docxSessions.attachedLabel', { max: String(MAX_ATTACH) })}
            </label>
            <input
              type="file"
              multiple
              accept=".pdf,.docx,.txt,.md"
              onChange={e => {
                const next = Array.from(e.target.files || []);
                setAttachedFiles(next);
                setPreview(null);
              }}
              className="block w-full text-sm text-slate-300
                file:mr-3 file:py-2 file:px-4
                file:rounded-md file:border-0 file:text-sm file:font-medium
                file:bg-slate-700 file:text-slate-200 hover:file:bg-slate-600"
            />
            {attachedFiles.length > 0 && (
              <ul className="mt-2 space-y-1 text-[11px] text-slate-400">
                {attachedFiles.map((f) => (
                  <li key={f.name} className="flex items-center gap-2">
                    <FileText size={12} className="text-cyan-400" />
                    <span className="font-mono">{f.name}</span>
                    <span>({Math.round(f.size / 1024)} KB)</span>
                  </li>
                ))}
              </ul>
            )}
            {attachedFiles.length > MAX_ATTACH && (
              <p className="text-rose-400 text-[11px] mt-1">
                {t('docxSessions.attachedTooMany', { max: String(MAX_ATTACH) })}
              </p>
            )}
            {tooBig && (
              <p className="text-rose-400 text-[11px] mt-1">
                {t('docxSessions.attachedTooLarge', { mb: '10' })}
              </p>
            )}
            {badExt && (
              <p className="text-rose-400 text-[11px] mt-1">
                {t('docxSessions.attachedBadExt')}
              </p>
            )}
            <button
              disabled={!file || busy || attachDisabled}
              onClick={handlePreview}
              className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700 text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
            >
              {busy ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
              {t('docxSessions.preview')}
            </button>
          </>
        )}
      </div>

      {error && (
        <div className="rounded-md bg-rose-500/10 border border-rose-500/40 px-4 py-3 text-sm text-rose-300">
          <AlertCircle className="inline mr-2" size={16} /> {error}
        </div>
      )}

      {submittedNo !== null && (
        <div className="rounded-md bg-emerald-500/10 border border-emerald-500/40 px-4 py-3 text-sm text-emerald-300">
          <CheckCircle2 className="inline mr-2" size={16} />
          {t('docxSessions.submitted', { no: String(submittedNo) })}
        </div>
      )}

      {preview && (
        <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
          <h3 className="text-sm font-semibold text-slate-100">
            {preview.filename} · {preview.counts.product_groups} {t('docxSessions.countsProductGroups')}
          </h3>

          {/* Counts grid */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
            <DocxStat label={t('docxSessions.countsProductGroups')} value={preview.counts.product_groups} />
            <DocxStat label={t('docxSessions.countsVariants')} value={preview.counts.products} />
            <DocxStat label={t('docxSessions.countsGuides')} value={preview.counts.guides} />
            <DocxStat label={t('docxSessions.countsPolicies')} value={preview.counts.policies} />
            <DocxStat label={t('docxSessions.countsTiers')} value={preview.counts.discount_tiers} />
            <DocxStat label={t('docxSessions.countsCombos')} value={preview.counts.combos} />
            <DocxStat label={t('docxSessions.countsOthers')} value={preview.counts.others} />
            <DocxStat label="Images" value={preview.counts.images} />
          </div>

          {preview.errors.length > 0 && (
            <div className="rounded-md bg-rose-500/10 border border-rose-500/30 p-3">
              <p className="text-rose-300 text-sm font-medium">
                {t('docxSessions.errorsLabel', { count: String(preview.errors.length) })}
              </p>
              <ul className="text-xs text-rose-200/80 mt-2 space-y-1 max-h-40 overflow-y-auto">
                {preview.errors.slice(0, 20).map((e, i) => (
                  <li key={i}>Row {e.row} · {e.column} — {e.message}</li>
                ))}
              </ul>
            </div>
          )}

          {preview.attached_documents && preview.attached_documents.length > 0 && (
            <div className="rounded-md bg-cyan-500/10 border border-cyan-500/30 p-3 space-y-1">
              <p className="text-cyan-300 text-sm font-medium">
                {t('docxSessions.attachedPreview', {
                  count: String(preview.attached_documents.length),
                })}
              </p>
              <ul className="text-xs text-cyan-200/80 space-y-1 max-h-40 overflow-y-auto">
                {preview.attached_documents.map((d, i) => (
                  <li key={i}>
                    {d.title} <span className="text-slate-500">— {d.filename} ({Math.round((d.size_bytes || 0) / 1024)} KB)</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {preview.warnings.length > 0 && (
            <div className="rounded-md bg-amber-500/10 border border-amber-500/30 p-3">
              <p className="text-amber-300 text-sm font-medium">
                {t('docxSessions.warningsLabel', { count: String(preview.warnings.length) })}
              </p>
              <ul className="text-xs text-amber-200/80 mt-2 space-y-1 max-h-40 overflow-y-auto">
                {preview.warnings.slice(0, 20).map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Diff block */}
          <div className="rounded-md bg-slate-950/60 border border-slate-700 p-3 space-y-2">
            <p className="text-xs font-semibold text-slate-300">
              {t('docxSessions.diffLabel')}
            </p>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-2 text-xs">
              <DiffStat
                label={t('docxSessions.countsProductGroups')}
                add={preview.diff_vs_current.product_count_delta}
                remove={0}
                kind="products"
              />
              <DiffStat
                label={t('docxSessions.countsGuides')}
                add={preview.diff_vs_current.guides_count_delta}
                remove={0}
                kind="guides"
              />
              <DiffStat
                label={t('docxSessions.countsPolicies')}
                add={preview.diff_vs_current.policies_count_delta}
                remove={0}
                kind="policies"
              />
              <DiffStat
                label={t('docxSessions.countsTiers')}
                add={preview.diff_vs_current.discount_tier_count_delta}
                remove={0}
                kind="tiers"
              />
              <DiffStat
                label={t('docxSessions.countsCombos')}
                add={preview.diff_vs_current.combos_count_delta}
                remove={0}
                kind="combos"
              />
            </div>
          </div>

          {canUpload && (
            <div className="flex items-center gap-2 pt-1">
              <button
                onClick={handleSubmit}
                disabled={submitting || preview.errors.length > 0}
                className="ml-auto rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-700 text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
              >
                {submitting ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
                {submitting ? '…' : t('docxSessions.submit')}
              </button>
            </div>
          )}
        </div>
      )}

      {!preview && !error && !file && (
        <p className="text-xs text-slate-500">{t('docxSessions.previewIdle')}</p>
      )}
    </div>
  );
};

const DocxStat: React.FC<{ label: string; value: number }> = ({ label, value }) => (
  <div className="rounded bg-slate-800/60 p-2">
    <div className="text-[10px] uppercase text-slate-400 tracking-wide">{label}</div>
    <div className="text-base font-semibold text-cyan-300">{value}</div>
  </div>
);

const DiffStat: React.FC<{
  label: string;
  add: number;
  remove: number;
  kind: 'products' | 'guides' | 'policies' | 'tiers' | 'combos';
}> = ({ label, add, remove, kind }) => {
  const { t } = useTranslation();
  const sign = (n: number) => (n > 0 ? `+${n}` : `${n}`);
  const fmtKey = `docxSessions.diff${
    kind.charAt(0).toUpperCase() + kind.slice(1)
  }`;
  return (
    <div className="rounded bg-slate-900 border border-slate-700 p-2">
      <div className="text-[10px] uppercase text-slate-400 tracking-wide">{label}</div>
      <div className="text-xs font-mono text-slate-200 mt-1">
        {sign(add)} / {sign(remove)}
      </div>
      <div className="text-[10px] text-slate-500">{t(fmtKey, { add: String(add), remove: String(remove) })}</div>
    </div>
  );
};

export default DocxSessions;
