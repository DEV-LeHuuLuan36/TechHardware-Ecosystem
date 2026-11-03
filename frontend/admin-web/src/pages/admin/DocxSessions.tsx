import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Upload,
  FileText,
  AlertCircle,
  CheckCircle2,
  RefreshCw,
  X,
  History,
  Send,
  Clock,
} from 'lucide-react';
import {
  docxSessionsAPI,
  DocxPreviewResponse,
  DocxClassifyFile,
  DocxSessionSummary,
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
 * Single file picker (mục 3):
 * - one button accepts multiple files (DOCX / PDF / TXT / MD);
 * - server classifies each file as "session" (DOCX whose body
 *   contains "PHẦN 1 – CATALOGUE") or "attachment";
 * - the FE renders a badge per file, lets the user remove individual
 *   entries, and blocks the submit until exactly one session file is
 *   present.
 *
 * Roles:
 * - SALES_MANAGER + SYSTEM_ADMIN: full upload + submit + preview.
 * - PRODUCT_ADMIN: read-only (template + current session download).
 *
 * "Phiên của tôi" lists the sessions the caller uploaded together with
 * their status and, for a rejected one, the reason the reviewer gave.
 */
export const DocxSessions: React.FC = () => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const canUpload = canDo(user?.role, 'docxSessions', 'upload');
  const canResubmit = canDo(user?.role, 'docxSessions', 'resubmit');

  const [sessionName, setSessionName] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [classify, setClassify] = useState<DocxClassifyFile[] | null>(null);
  const [classifying, setClassifying] = useState(false);
  const [classifyError, setClassifyError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const [preview, setPreview] = useState<DocxPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submittedNo, setSubmittedNo] = useState<number | null>(null);

  const [mySessions, setMySessions] = useState<DocxSessionSummary[]>([]);
  const [mySessionsLoading, setMySessionsLoading] = useState(false);
  const [mySessionsError, setMySessionsError] = useState<string | null>(null);
  const [resubmittingId, setResubmittingId] = useState<string | null>(null);

  const MAX_FILES = 11;
  const MAX_BYTES = 10 * 1024 * 1024;
  const ALLOWED_EXT = ['.pdf', '.docx', '.txt', '.md'];

  const sessionEntry = classify?.find((c) => c.role === 'session') ?? null;
  const attachEntries = classify?.filter((c) => c.role !== 'session') ?? [];

  const loadMySessions = useCallback(async () => {
    setMySessionsLoading(true);
    setMySessionsError(null);
    try {
      const { data } = await docxSessionsAPI.list();
      const rows = data || [];
      setMySessions(
        user?.username ? rows.filter((s) => s.uploaded_by === user.username) : rows,
      );
    } catch (e: any) {
      setMySessionsError(getErrorMessage(e, t('docxSessions.mySessionsError')));
    } finally {
      setMySessionsLoading(false);
    }
  }, [t, user?.username]);

  useEffect(() => {
    loadMySessions();
  }, [loadMySessions]);

  const handleResubmit = async (id: string) => {
    setResubmittingId(id);
    setError(null);
    try {
      await docxSessionsAPI.resubmit(id);
      await loadMySessions();
    } catch (e: any) {
      setError(getErrorMessage(e, t('docxSessions.resubmitError')));
    } finally {
      setResubmittingId(null);
    }
  };

  const handlePick = async (picked: File[]) => {
    setPreview(null);
    setError(null);
    setSubmittedNo(null);
    setClassifyError(null);
    setClassify(null);
    const merged = [...files, ...picked];
    setFiles(merged);
    if (merged.length === 0) return;
    setClassifying(true);
    try {
      const { data } = await docxSessionsAPI.classifyFiles(merged);
      setClassify(data.files);
    } catch (e: any) {
      setClassifyError(getErrorMessage(e, t('docxSessions.submitError')));
    } finally {
      setClassifying(false);
    }
  };

  const removeFile = (name: string) => {
    setFiles((prev) => prev.filter((f) => f.name !== name));
    setClassify((prev) => (prev ? prev.filter((c) => c.filename !== name) : prev));
    setPreview(null);
  };

  const sessionFile = sessionEntry ? files.find((f) => f.name === sessionEntry.filename) : null;
  const attachmentFiles = attachEntries
    .map((entry) => files.find((f) => f.name === entry.filename))
    .filter((f): f is File => Boolean(f));

  const blockReason: string | null = (() => {
    if (!classify) return null;
    const sessions = classify.filter((c) => c.role === 'session');
    if (sessions.length === 0) {
      return t('docxSessions.filePickerNoSession');
    }
    if (sessions.length > 1) {
      return t('docxSessions.filePickerTooManySessions');
    }
    return null;
  })();

  const tooMany = files.length > MAX_FILES;
  const tooBig = files.some((f) => f.size > MAX_BYTES);
  const badExt = files.some(
    (f) => !ALLOWED_EXT.some((ext) => f.name.toLowerCase().endsWith(ext)),
  );
  const attachCount = attachmentFiles.length;
  const tooManyAttach = attachCount > 10;
  const submitBlocked = Boolean(blockReason) || tooMany || tooBig || badExt || tooManyAttach;

  const handlePreview = async () => {
    if (!sessionFile) return;
    setBusy(true);
    setError(null);
    setSubmittedNo(null);
    try {
      const { data } = await docxSessionsAPI.preview(
        sessionFile,
        sessionName || undefined,
        attachmentFiles,
      );
      setPreview(data);
    } catch (e: any) {
      const cat = getErrorCategory(e);
      setError(
        getErrorCategoryLabel(cat, t) +
          ' — ' +
          getErrorMessage(e, t('docxSessions.submitError')),
      );
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = async () => {
    if (!sessionFile) return;
    setSubmitting(true);
    setError(null);
    try {
      const { data } = await docxSessionsAPI.submit(
        sessionFile,
        sessionName || undefined,
        attachmentFiles,
      );
      if (data?.ok && data.session) {
        setSubmittedNo(data.session.session_no || 0);
        setPreview(null);
        setFiles([]);
        setClassify(null);
        setSessionName('');
        if (inputRef.current) inputRef.current.value = '';
        await loadMySessions();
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

  const statusLine = t('docxSessions.filePickerStatusLine', {
    session: sessionEntry ? sessionEntry.filename : t('docxSessions.filePickerNoSession'),
    attach: String(attachCount),
  });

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
              onChange={(e) => setSessionName(e.target.value)}
              placeholder={t('docxSessions.sessionNamePlaceholder')}
              className="w-full bg-slate-800 text-slate-200 text-sm rounded px-3 py-2 border border-slate-600 focus:border-cyan-400 focus:outline-none"
            />
            <label className="block text-xs font-medium text-slate-300 mt-3">
              {t('docxSessions.filePickerLabel')}
            </label>
            <p className="text-[11px] text-slate-500 mt-1">
              {t('docxSessions.filePickerHint')}
            </p>
            {}
            <div className="flex items-center gap-3 mt-2">
              <button
                type="button"
                onClick={() => inputRef.current?.click()}
                className="inline-flex items-center gap-2 px-3 py-2 rounded-md bg-cyan-500/15 hover:bg-cyan-500/25 text-xs font-medium text-cyan-200 border border-cyan-500/40"
              >
                <FileText size={14} /> {t('docxSessions.filePickerButton')}
              </button>
              <span className="text-[11px] text-slate-400">
                {t('docxSessions.filePickerSelected', { n: String(files.length) })}
              </span>
              <input
                ref={inputRef}
                type="file"
                multiple
                accept=".docx,.pdf,.txt,.md"
                className="hidden"
                onChange={(e) => {
                  const next = Array.from(e.target.files || []);
                  if (next.length) handlePick(next);
                  e.target.value = '';
                }}
              />
            </div>

            {classifying && (
              <p className="text-[11px] text-slate-400 mt-2">
                {t('docxSessions.filePickerPendingDetect')}
              </p>
            )}
            {classifyError && (
              <p className="text-rose-400 text-[11px] mt-1">{classifyError}</p>
            )}
            {classify && classify.length > 0 && (
              <ul className="mt-2 space-y-1 text-[11px] text-slate-300">
                {classify.map((entry) => {
                  const isSession = entry.role === 'session';
                  return (
                    <li
                      key={entry.filename}
                      className="flex items-center gap-2 bg-slate-900/60 border border-slate-700 rounded px-2 py-1"
                    >
                      <FileText size={12} className="text-cyan-400 shrink-0" />
                      <span className="font-mono truncate" title={entry.filename}>
                        {entry.filename}
                      </span>
                      <span className="text-slate-500 shrink-0">
                        ({Math.round(entry.size_bytes / 1024)} KB)
                      </span>
                      <span
                        className={
                          'text-[10px] font-bold px-1.5 py-0.5 rounded border shrink-0 ' +
                          (isSession
                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                            : 'bg-slate-700/40 text-slate-300 border-slate-600')
                        }
                      >
                        {isSession
                          ? t('docxSessions.filePickerSessionBadge')
                          : t('docxSessions.filePickerAttachBadge')}
                      </span>
                      {entry.error && (
                        <span className="text-rose-400 text-[10px] shrink-0">
                          ({entry.error})
                        </span>
                      )}
                      <button
                        type="button"
                        onClick={() => removeFile(entry.filename)}
                        className="ml-auto inline-flex items-center gap-1 text-[10px] text-slate-400 hover:text-rose-300"
                      >
                        <X size={12} /> {t('docxSessions.filePickerRemove')}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            {classify && (
              <p className="text-[11px] text-slate-400 mt-2">{statusLine}</p>
            )}
            {blockReason && (
              <p className="text-rose-400 text-[11px] mt-1">{blockReason}</p>
            )}
            {tooMany && (
              <p className="text-rose-400 text-[11px] mt-1">
                {t('docxSessions.attachedTooMany', { max: String(10) })}
              </p>
            )}
            {tooManyAttach && (
              <p className="text-rose-400 text-[11px] mt-1">
                {t('docxSessions.attachedTooMany', { max: String(10) })}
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
              disabled={submitBlocked || busy || !sessionFile}
              onClick={handlePreview}
              className="rounded-md bg-cyan-600 hover:bg-cyan-500 disabled:bg-slate-700 text-white text-sm font-medium px-4 py-2 inline-flex items-center gap-2"
            >
              {busy ? <RefreshCw size={16} className="animate-spin" /> : <Upload size={16} />}
              {t('docxSessions.preview')}
            </button>
          </>
        )}
      </div>

      {canUpload && (
        <div className="rounded-lg bg-slate-900/40 border border-slate-700 p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-100">
              {t('docxSessions.mySessionsTitle')}
            </h3>
            <button
              type="button"
              onClick={loadMySessions}
              className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-cyan-300"
            >
              <RefreshCw size={12} className={mySessionsLoading ? 'animate-spin' : ''} />
              {t('docxSessions.mySessionsRefresh')}
            </button>
          </div>

          {mySessionsError && (
            <p className="text-rose-400 text-[11px]">{mySessionsError}</p>
          )}
          {!mySessionsError && mySessions.length === 0 && !mySessionsLoading && (
            <p className="text-[11px] text-slate-500">{t('docxSessions.mySessionsEmpty')}</p>
          )}
          {mySessions.length > 0 && (
            <ul className="space-y-2">
              {mySessions.map((s) => (
                <li
                  key={s.id}
                  className="rounded border border-slate-700 bg-slate-900/60 px-3 py-2 space-y-1"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-medium text-slate-100">
                      #{s.session_no} · {s.session_name || s.filename}
                    </span>
                    <span
                      className={
                        'text-[10px] font-bold px-1.5 py-0.5 rounded border ' +
                        sessionStatusClass(s.status)
                      }
                    >
                      {t(`docxSessions.status.${statusKey(s.status)}`)}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {t('docxSessions.mySessionsMeta', {
                      uploader: s.uploaded_by,
                      at: formatDateTime(s.uploaded_at),
                    })}
                  </div>
                  {s.status === 'Rejected' && s.rejection_reason && (
                    <p className="text-[11px] text-rose-300">
                      {t('docxSessions.mySessionsRejectReason', {
                        reason: s.rejection_reason,
                      })}
                    </p>
                  )}
                  {canResubmit && s.status === 'Rejected' && (
                    <button
                      type="button"
                      onClick={() => handleResubmit(s.id)}
                      disabled={resubmittingId === s.id}
                      className="inline-flex items-center gap-1 rounded-md bg-amber-600 hover:bg-amber-500 disabled:bg-slate-700 text-white text-[11px] font-medium px-3 py-1.5"
                    >
                      {resubmittingId === s.id ? (
                        <RefreshCw size={12} className="animate-spin" />
                      ) : (
                        <Send size={12} />
                      )}
                      {t('docxSessions.resubmit')}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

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
            {preview.filename} · {preview.counts.product_groups}{' '}
            {t('docxSessions.countsProductGroups')}
          </h3>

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
                  <li key={i}>
                    Row {e.row} · {e.column} — {e.message}
                  </li>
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
                    {d.title}{' '}
                    <span className="text-slate-500">
                      — {d.filename} ({Math.round((d.size_bytes || 0) / 1024)} KB)
                    </span>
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

      {!preview && !error && files.length === 0 && (
        <p className="text-xs text-slate-500">{t('docxSessions.previewIdle')}</p>
      )}
    </div>
  );
};

/** Maps a backend session status to a stable i18n key suffix. */
function statusKey(status: string): string {
  switch (status) {
    case 'PendingApproval':
      return 'pending';
    case 'Approved':
      return 'approved';
    case 'Rejected':
      return 'rejected';
    case 'Current':
      return 'current';
    case 'Superseded':
      return 'superseded';
    default:
      return 'unknown';
  }
}

function sessionStatusClass(status: string): string {
  switch (status) {
    case 'Approved':
    case 'Current':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
    case 'PendingApproval':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/30';
    case 'Rejected':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/30';
    default:
      return 'bg-slate-700/40 text-slate-300 border-slate-600';
  }
}

function formatDateTime(value: string | null): string {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString('vi-VN');
}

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
      <div className="text-[10px] text-slate-500">
        {t(fmtKey, { add: String(add), remove: String(remove) })}
      </div>
    </div>
  );
};

export default DocxSessions;