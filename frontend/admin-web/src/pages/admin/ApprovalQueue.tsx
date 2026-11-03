import React, { useEffect, useState } from 'react';
import {
  CheckCircle2, XCircle, ShieldAlert, AlertCircle, Loader2,
  ChevronDown, ChevronUp, TriangleAlert,
} from 'lucide-react';
import {
  documentsAPI, documentVersionsAPI, docxSessionsAPI,
  getErrorMessage, type DocxSessionSummary, type DocxSessionDiffResponse,
} from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../context/I18nContext';

interface PendingItem {
  version_id: string;
  document_id: string;
  document_title: string;
  version_no: number;
  token_count: number;
  created_by: string;
  created_by_role: string;
  submitted_at: string;
}

                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           
export const ApprovalQueue: React.FC = () => {
  const { user: actor } = useAuth();
  const { t } = useTranslation();
  const [items, setItems] = useState<PendingItem[]>([]);
  const [pendingSession, setPendingSession] = useState<DocxSessionSummary | null>(null);
  const [sessionExpanded, setSessionExpanded] = useState(false);
  const [sessionBusy, setSessionBusy] = useState(false);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [modal, setModal] = useState<{
    item: PendingItem;
    decision: 'approve' | 'reject';
    note: string;
    submitting: boolean;
  } | null>(null);

  const loadPending = async () => {
    setLoading(true);
    try {
      const docsRes = await documentsAPI.list();
      const docs = docsRes.data || [];
      const collected: PendingItem[] = [];
      for (const doc of docs) {
        const verRes = await documentVersionsAPI.list(doc.id);
        for (const v of verRes.data || []) {
          if (v.status === 'PendingApproval') {
            collected.push({
              version_id: v.id,
              document_id: doc.id,
              document_title: doc.title,
              version_no: v.version_no,
              token_count: v.token_count,
              created_by: v.created_by,
              created_by_role: v.created_by_role,
              submitted_at: v.submitted_at,
            });
          }
        }
      }
      collected.sort((a, b) =>
        new Date(a.submitted_at).getTime() - new Date(b.submitted_at).getTime()
      );
      setItems(collected);

      try {
        const sessRes = await docxSessionsAPI.pending();
        setPendingSession(sessRes.data || null);
      } catch (err: any) {
        if (err?.response?.status !== 404) {
          console.error('Failed to load pending session', err);
        }
        setPendingSession(null);
      }
      setSessionError(null);
    } catch (err: any) {
      console.error('Failed to load approval queue', err);
      setError(getErrorMessage(err, t('approvalQueue.loadError')));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPending();
  }, []);

  const openModal = (item: PendingItem, decision: 'approve' | 'reject') => {
    setModal({ item, decision, note: '', submitting: false });
  };

  const submitDecision = async () => {
    if (!modal) return;
    if (modal.decision === 'reject' && !modal.note.trim()) {
      setError(t('approvalQueue.rejectNoteRequired'));
      return;
    }
    setError(null);
    setModal({ ...modal, submitting: true });
    try {
      await documentVersionsAPI.decide(
        modal.item.document_id,
        modal.item.version_id,
        { decision: modal.decision, note: modal.note || undefined }
      );
      setModal(null);
      await loadPending();
    } catch (err: any) {
      console.error('Decision error', err);
      setError(getErrorMessage(err, t('approvalQueue.decisionError')));
      setModal((m) => (m ? { ...m, submitting: false } : null));
    }
  };

  const decideSession = async (decision: 'approve' | 'reject', reason: string) => {
    if (!pendingSession) return;
    if (decision === 'reject' && !reason.trim()) {
      setSessionError(t('approvalQueue.rejectNoteRequired'));
      return;
    }
    setSessionBusy(true);
    setSessionError(null);
    try {
      if (decision === 'approve') {
        await docxSessionsAPI.approve(pendingSession.id);
      } else {
        await docxSessionsAPI.reject(pendingSession.id, reason.trim());
      }
      setSessionExpanded(false);
      await loadPending();
    } catch (err: any) {
      setSessionError(getErrorMessage(err, t('approvalQueue.decisionError')));
    } finally {
      setSessionBusy(false);
    }
  };

  const expireApproved = async (item: PendingItem) => {
    const reason = window.prompt(t('approvalQueue.expirePrompt'));
    try {
      await documentVersionsAPI.expire(item.document_id, item.version_id, {
        note: reason || undefined,
      });
      await loadPending();
    } catch (err: any) {
      alert(getErrorMessage(err, t('approvalQueue.expireError')));
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2">
          <ShieldAlert className="w-6 h-6 text-amber-400" /> {t('approvalQueue.title')}
        </h1>
        <p className="text-xs text-slate-400 mt-1">{t('approvalQueue.subtitle')}</p>
      </div>

      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {pendingSession && (
        <PendingSessionCard
          session={pendingSession}
          selfUsername={actor?.username}
          expanded={sessionExpanded}
          onToggleExpand={() => setSessionExpanded(v => !v)}
          onApprove={() => decideSession('approve', '')}
          onReject={(reason) => decideSession('reject', reason)}
          busy={sessionBusy}
          error={sessionError}
        />
      )}

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
                <th className="p-4 font-semibold">{t('approvalQueue.colDocument')}</th>
                <th className="p-4 font-semibold">{t('approvalQueue.colVersion')}</th>
                <th className="p-4 font-semibold">Tokens</th>
                <th className="p-4 font-semibold">{t('approvalQueue.colCreatedBy')}</th>
                <th className="p-4 font-semibold">{t('approvalQueue.colSubmittedAt')}</th>
                <th className="p-4 font-semibold text-right">{t('approvalQueue.colActions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-slate-500">
                    <Loader2 className="w-4 h-4 inline animate-spin mr-1" /> {t('common.loading')}
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-slate-500">
                    {t('approvalQueue.empty')}
                  </td>
                </tr>
              ) : (
                items.map((item) => {
                  const isSelf = item.created_by === actor?.username;
                  return (
                    <tr key={item.version_id} className="hover:bg-slate-800/40">
                      <td className="p-4 font-bold text-white">{item.document_title}</td>
                      <td className="p-4 font-mono">v{item.version_no}</td>
                      <td className="p-4 font-mono">{item.token_count}</td>
                      <td className="p-4">
                        <span className="inline-flex items-center gap-1.5">
                          {item.created_by}
                          {isSelf && (
                            <span
                              className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30"
                              title={t('approvalQueue.selfApproveTooltip')}
                            >
                              {t('approvalQueue.selfBadge')}
                            </span>
                          )}
                        </span>
                      </td>
                      <td className="p-4 text-slate-400">
                        {new Date(item.submitted_at).toLocaleString()}
                      </td>
                      <td className="p-4 text-right">
                        <div className="flex justify-end gap-2">
                          <button
                            onClick={() => openModal(item, 'approve')}
                            disabled={isSelf}
                            className={`px-2.5 py-1 text-[10px] font-bold rounded border flex items-center gap-1 ${
                              isSelf
                                ? 'bg-slate-800 text-slate-500 border-slate-700 cursor-not-allowed'
                                : 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/30'
                            }`}
                            title={isSelf ? t('approvalQueue.selfApproveTooltip') : t('approvalQueue.approve')}
                          >
                            <CheckCircle2 className="w-3 h-3" /> {t('approvalQueue.approve')}
                          </button>
                          <button
                            onClick={() => openModal(item, 'reject')}
                            className="px-2.5 py-1 text-[10px] font-bold rounded border bg-rose-500/20 text-rose-300 border-rose-500/30 hover:bg-rose-500/30 flex items-center gap-1"
                          >
                            <XCircle className="w-3 h-3" /> {t('approvalQueue.reject')}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {modal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-6 space-y-4">
            <h3 className="font-extrabold text-white text-sm">
              {modal.decision === 'approve' ? t('approvalQueue.approve') : t('approvalQueue.reject')} {t('approvalQueue.versionSuffix')}
            </h3>
            <div className="text-xs text-slate-400">
              <div><span className="text-slate-500">{t('approvalQueue.colDocument')}:</span> <span className="text-white font-semibold">{modal.item.document_title}</span></div>
              <div><span className="text-slate-500">{t('approvalQueue.colVersion')}:</span> <span className="text-white font-mono">v{modal.item.version_no}</span></div>
              <div><span className="text-slate-500">{t('approvalQueue.colCreatedBy')}:</span> <span className="text-white">{modal.item.created_by}</span></div>
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-300">
                {t('approvalQueue.noteLabel')} {modal.decision === 'reject' && <span className="text-rose-400">*</span>}
              </label>
              <textarea
                value={modal.note}
                onChange={(e) => setModal({ ...modal, note: e.target.value })}
                placeholder={modal.decision === 'approve' ? t('approvalQueue.noteOptional') : t('approvalQueue.noteRequired')}
                rows={3}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setModal(null)}
                disabled={modal.submitting}
                className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 text-xs font-bold border border-slate-700"
              >
                {t('common.cancel')}
              </button>
              <button
                onClick={submitDecision}
                disabled={modal.submitting}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold text-white ${
                  modal.decision === 'approve'
                    ? 'bg-emerald-600 hover:bg-emerald-500'
                    : 'bg-rose-600 hover:bg-rose-500'
                } disabled:bg-slate-800`}
              >
                {modal.submitting ? t('approvalQueue.submitting') : modal.decision === 'approve' ? t('approvalQueue.confirmApprove') : t('approvalQueue.confirmReject')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const PendingSessionCard: React.FC<{
  session: DocxSessionSummary;
  selfUsername?: string;
  expanded: boolean;
  onToggleExpand: () => void;
  onApprove: () => void;
  onReject: (reason: string) => void;
  busy: boolean;
  error: string | null;
}> = ({ session, selfUsername, expanded, onToggleExpand, onApprove, onReject, busy, error }) => {
  const { t } = useTranslation();
  const isSelf = session.uploaded_by === selfUsername;
  const [showReject, setShowReject] = useState(false);
  const [reason, setReason] = useState('');
  const [detail, setDetail] = useState<DocxSessionDiffResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // The diff and the parse errors are loaded only when the reviewer
  // opens the detail — the queue list stays cheap.
  useEffect(() => {
    if (!expanded || detail) return;
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    (async () => {
      try {
        const res = await docxSessionsAPI.diff(session.id);
        if (!cancelled) setDetail(res.data);
      } catch (err: any) {
        if (!cancelled) setDetailError(getErrorMessage(err, t('approvalQueueSession.diffError')));
      } finally {
        if (!cancelled) setDetailLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [expanded, detail, session.id, t]);

  const counts = session.counts || {};
  const fmt = (key: string, fallback: number) => counts[key] ?? fallback;
  const diff = detail?.diff_vs_current ?? null;
  const errors = detail?.errors ?? session.errors ?? [];
  const warnings = detail?.warnings ?? session.warnings ?? [];

  return (
    <div className="bg-slate-900 border border-amber-500/30 rounded-2xl shadow-xl overflow-hidden">
      <div className="p-5 flex flex-wrap items-start gap-4">
        <div className="flex-1 min-w-[260px]">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold uppercase tracking-wider text-amber-300">
              {t('approvalQueue.title')}
            </span>
            <span className="text-xs font-mono text-slate-400">#{session.session_no}</span>
          </div>
          <h2 className="text-lg font-bold text-white mt-1">
            {session.session_name || session.filename}
          </h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-3 text-xs">
            <SessionStat label={t('approvalQueueSession.uploadedBy')} value={session.uploaded_by || '—'} />
            <SessionStat
              label={t('approvalQueueSession.uploadedAt')}
              value={session.uploaded_at ? new Date(session.uploaded_at).toLocaleString() : '—'}
            />
            <SessionStat label={t('docxSessions.countsProductGroups')} value={String(fmt('product_groups', 0))} />
            <SessionStat label={t('docxSessions.countsVariants')} value={String(fmt('products', 0))} />
          </div>
          {isSelf && (
            <div className="mt-2 text-xs text-rose-300 flex items-center gap-1.5">
              <ShieldAlert className="w-3.5 h-3.5" /> {t('approvalQueueSession.selfBlocked')}
            </div>
          )}
        </div>

        <div className="flex flex-col items-end gap-2">
          <button
            type="button"
            onClick={onToggleExpand}
            className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-bold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
          >
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            {expanded ? t('approvalQueueSession.diffCollapse') : t('approvalQueueSession.diffExpand')}
          </button>
          <div className="flex gap-2">
            <button
              onClick={onApprove}
              disabled={busy || isSelf}
              className="px-3 py-1.5 text-xs font-bold rounded-lg border flex items-center gap-1 bg-emerald-500/20 text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/30 disabled:opacity-50 disabled:cursor-not-allowed"
              title={isSelf ? t('approvalQueueSession.selfBlocked') : t('approvalQueue.approve')}
            >
              <CheckCircle2 className="w-4 h-4" /> {t('approvalQueue.approve')}
            </button>
            <button
              onClick={() => setShowReject(v => !v)}
              disabled={busy}
              className="px-3 py-1.5 text-xs font-bold rounded-lg border bg-rose-500/20 text-rose-300 border-rose-500/30 hover:bg-rose-500/30 disabled:opacity-50"
            >
              <XCircle className="w-4 h-4 inline mr-1" /> {t('approvalQueue.reject')}
            </button>
          </div>
        </div>
      </div>

      {expanded && (
        <div className="border-t border-slate-800 p-5 space-y-3 bg-slate-950/40">
          {detailLoading && (
            <p className="text-xs text-slate-400 flex items-center gap-1.5">
              <Loader2 className="w-3.5 h-3.5 animate-spin" /> {t('common.loading')}
            </p>
          )}
          {detailError && (
            <p className="text-xs text-rose-300">{detailError}</p>
          )}

          {errors.length > 0 && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 space-y-1">
              <p className="text-xs font-semibold text-rose-300 flex items-center gap-1.5">
                <TriangleAlert className="w-3.5 h-3.5" />
                {t('approvalQueueSession.errorsLabel', { count: String(errors.length) })}
              </p>
              <ul className="text-[11px] text-rose-200/80 space-y-0.5 max-h-32 overflow-y-auto">
                {errors.map((e, i) => (
                  <li key={i}>
                    {e.row} · {e.column} — {e.message}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {warnings.length > 0 && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 space-y-1">
              <p className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                <TriangleAlert className="w-3.5 h-3.5" />
                {t('approvalQueueSession.warningsLabel', { count: String(warnings.length) })}
              </p>
              <ul className="text-[11px] text-amber-200/80 space-y-0.5 max-h-32 overflow-y-auto">
                {warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          <p className="text-xs font-semibold text-slate-300">
            {t('docxSessions.diffLabel')}
          </p>
          {diff && (
            <div className="grid grid-cols-2 md:grid-cols-3 gap-2 text-xs">
              <SessionStat
                label={t('docxSessions.countsProductGroups')}
                value={t('approvalQueueSession.diffProducts', {
                  add: String(diff.products_added),
                  remove: String(diff.products_removed),
                })}
              />
              <SessionStat
                label={t('docxSessions.countsGuides')}
                value={t('approvalQueueSession.diffGuides', {
                  add: String(diff.guides_added),
                  remove: String(diff.guides_removed),
                })}
              />
              <SessionStat
                label={t('docxSessions.countsPolicies')}
                value={t('approvalQueueSession.diffPolicies', {
                  add: String(diff.policies_added),
                  remove: String(diff.policies_removed),
                })}
              />
              <SessionStat
                label={t('docxSessions.countsTiers')}
                value={t('approvalQueueSession.diffTiers', {
                  add: String(diff.discount_tiers_added_count),
                  remove: String(diff.discount_tiers_removed_count),
                })}
              />
              <SessionStat
                label={t('docxSessions.countsCombos')}
                value={t('approvalQueueSession.diffCombos', {
                  add: String(diff.combos_added_count),
                  remove: String(diff.combos_removed_count),
                })}
              />
            </div>
          )}

          {diff && diff.products_changed.length > 0 && (
            <div className="rounded-lg border border-slate-700 bg-slate-900 p-3 space-y-1">
              <p className="text-xs font-semibold text-slate-300">
                {t('approvalQueueSession.changedLabel', {
                  count: String(diff.products_changed.length),
                })}
              </p>
              <ul className="text-[11px] text-slate-400 space-y-0.5 max-h-40 overflow-y-auto">
                {diff.products_changed.map((c) => (
                  <li key={c.product_code}>
                    <span className="font-mono text-slate-200">{c.product_code}</span>
                    {c.added_skus.length > 0 && (
                      <span className="text-emerald-300 ml-2">
                        +{c.added_skus.length} SKU
                      </span>
                    )}
                    {c.removed_skus.length > 0 && (
                      <span className="text-rose-300 ml-2">
                        -{c.removed_skus.length} SKU
                      </span>
                    )}
                    {c.changed.map((ch) => (
                      <span key={ch.sku} className="ml-2 text-amber-300">
                        {ch.sku}: {ch.fields.join(', ')}
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {showReject && (
        <div className="border-t border-slate-800 p-5 space-y-2 bg-slate-950/40">
          <label className="text-xs font-semibold text-slate-300">
            {t('approvalQueue.rejectModalReason')}
          </label>
          <textarea
            value={reason}
            onChange={e => setReason(e.target.value)}
            rows={2}
            className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs focus:outline-none focus:ring-1 focus:ring-rose-500"
          />
          <div className="flex justify-end gap-2">
            <button
              onClick={() => { setShowReject(false); setReason(''); }}
              className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 text-xs font-bold border border-slate-700"
            >
              {t('common.cancel')}
            </button>
            <button
              onClick={() => { onReject(reason); setShowReject(false); }}
              disabled={busy || !reason.trim()}
              className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:bg-slate-800 text-white text-xs font-bold"
            >
              {t('approvalQueue.confirmReject')}
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="border-t border-rose-500/30 p-3 bg-rose-500/10 text-xs text-rose-300">
          {error}
        </div>
      )}
    </div>
  );
};

const SessionStat: React.FC<{ label: string; value: string }> = ({ label, value }) => (
  <div className="rounded bg-slate-900 border border-slate-800 p-2">
    <div className="text-[10px] uppercase text-slate-400 tracking-wide">{label}</div>
    <div className="text-xs text-slate-100 mt-0.5 break-words">{value}</div>
  </div>
);

export default ApprovalQueue;
