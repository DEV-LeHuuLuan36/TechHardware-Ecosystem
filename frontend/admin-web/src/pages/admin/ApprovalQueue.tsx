import React, { useEffect, useState } from 'react';
import {
  CheckCircle2, XCircle, ShieldAlert, AlertCircle, Loader2,
} from 'lucide-react';
import { documentsAPI, documentVersionsAPI, getErrorMessage } from '../../services/api';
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
      // List all documents, then for each one fetch its versions and
      // pick out the PendingApproval rows. A more efficient approach
      // would be a backend endpoint that returns a flat list, but the
      // dataset is small enough for now.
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
      // Sort oldest first
      collected.sort((a, b) =>
        new Date(a.submitted_at).getTime() - new Date(b.submitted_at).getTime()
      );
      setItems(collected);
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

export default ApprovalQueue;
