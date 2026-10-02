import React, { useEffect, useState } from 'react';
import {
  ShieldAlert, CheckCircle2, XCircle, Loader2,
  AlertCircle, RefreshCw,
} from 'lucide-react';
import { policiesAPI, DiscountPolicy, getErrorMessage } from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../context/I18nContext';

const S: Record<string, string> = {
  Draft: 'bg-slate-500/15 text-slate-300 border border-slate-500/30',
  PendingApproval: 'bg-amber-500/15 text-amber-400 border border-amber-500/30',
  Approved: 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30',
  Rejected: 'bg-rose-500/15 text-rose-400 border border-rose-500/30',
};

                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 
export const PolicyApproval: React.FC = () => {
  const { user: actor } = useAuth();
  const { t } = useTranslation();
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Decision modal
  const [modal, setModal] = useState<{
    item: any;
    decision: 'approve' | 'reject';
    note: string;
    submitting: boolean;
    overlapWarning?: { superseded_policy_title: string };
  } | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const res = await policiesAPI.listPending();
      setItems(res.data || []);
    } catch (err: any) {
      setError(getErrorMessage(err, t('policyApproval.loadError')));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const openApprove = (item: any) => {
    setModal({ item, decision: 'approve', note: '', submitting: false });
  };

  const openReject = (item: any) => {
    setModal({ item, decision: 'reject', note: '', submitting: false });
  };

  const confirmDecision = async () => {
    if (!modal) return;
    if (modal.decision === 'reject' && !modal.note.trim()) {
      setError(t('policyApproval.rejectNoteRequired'));
      return;
    }
    setError(null);
    setModal({ ...modal, submitting: true });
    const api = modal.item._type === 'price_list'
      ? policiesAPI.decidePriceList
      : policiesAPI.decideDiscountPolicy;
    try {
      const res = await api(modal.item.id, {
        decision: modal.decision,
        note: modal.note || undefined,
      });
      // Check for overlap warning in response
      const warning = (res.data as any)._overlap_warning;
      if (warning) {
        setModal({
          ...modal,
          submitting: false,
          overlapWarning: { superseded_policy_title: warning.superseded_policy_title },
        });
        return;
      }
      setModal(null);
      await load();
    } catch (err: any) {
      const detail = getErrorMessage(err);
      if (detail.includes('BR-03')) {
        setError(`BR-03: ${detail}`);
      } else {
        setError(detail || 'Xử lý thất bại.');
      }
      setModal(m => m ? { ...m, submitting: false } : null);
    }
  };

  const confirmWithOverlap = async () => {
    // User confirmed the auto-supersede. Re-call with same payload.
    if (!modal) return;
    setModal({ ...modal, submitting: true, overlapWarning: undefined });
    const api = modal.item._type === 'price_list'
      ? policiesAPI.decidePriceList
      : policiesAPI.decideDiscountPolicy;
    try {
      await api(modal.item.id, {
        decision: 'approve',
        note: modal.note || undefined,
      });
      setModal(null);
      await load();
    } catch (err: any) {
      setError(getErrorMessage(err, t('policyApproval.confirmError')));
      setModal(m => m ? { ...m, submitting: false } : null);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-white flex items-center gap-2">
          <ShieldAlert className="w-6 h-6 text-amber-400" />
          {t('policyApproval.title')}
        </h1>
        <p className="text-xs text-slate-400 mt-1">{t('policyApproval.subtitle')}</p>
      </div>

      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="flex justify-end">
        <button
          onClick={load}
          className="flex items-center gap-1.5 px-3 py-1.5 text-xs text-slate-400 hover:text-white border border-slate-700 rounded-lg"
        >
          <RefreshCw className="w-3.5 h-3.5" /> {t('common.refresh')}
        </button>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
              <th className="p-4 font-semibold">{t('policyApproval.colType')}</th>
              <th className="p-4 font-semibold">{t('policyManager.colTitle')}</th>
              <th className="p-4 font-semibold">{t('policyApproval.colScope')}</th>
              <th className="p-4 font-semibold">{t('policyApproval.colCreatedBy')}</th>
              <th className="p-4 font-semibold">{t('policyApproval.colSubmittedAt')}</th>
              <th className="p-4 font-semibold text-right">{t('policyApproval.colActions')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-slate-300">
            {loading ? (
              <tr>
                <td colSpan={6} className="p-8 text-center text-slate-500">
                  <Loader2 className="w-4 h-4 inline animate-spin mr-1" /> {t('common.loading')}
                </td>
              </tr>
            ) : error ? (
              <tr>
                <td colSpan={6} className="p-8 text-center text-rose-300">
                  {error}
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={6} className="p-8 text-center text-slate-500">
                  {t('policyApproval.empty')}
                </td>
              </tr>
            ) : (
              items.map(item => {
                const isSelf = item.created_by === actor?.username;
                return (
                  <tr key={`${item._type}-${item.id}`} className="hover:bg-slate-800/40">
                    <td className="p-4">
                      <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${
                        item._type === 'price_list'
                          ? 'bg-blue-500/15 text-blue-300 border-blue-500/30'
                          : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                      }`}>
                        {item._type === 'price_list' ? t('policyManager.tabPriceList') : t('policyManager.tabDiscount')}
                      </span>
                    </td>
                    <td className="p-4 font-bold text-white">{item.title}</td>
                    <td className="p-4 text-slate-400 text-[10px]">
                      {item.product_ids?.length > 0
                        ? `${item.product_ids.length} ${t('policyApproval.products')}`
                        : item.category_ids?.length > 0
                          ? `${item.category_ids.length} ${t('policyApproval.categories')}`
                          : <span className="italic text-slate-600">{t('policyApproval.globalScope')}</span>}
                    </td>
                    <td className="p-4">
                      <span className="flex items-center gap-1.5">
                        {item.created_by}
                        {isSelf && (
                          <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30"
                            title={t('policyApproval.selfTooltip')}>
                            {t('policyApproval.selfBadge')}
                          </span>
                        )}
                      </span>
                    </td>
                    <td className="p-4 text-slate-400">
                      {item.submitted_at
                        ? new Date(item.submitted_at).toLocaleString()
                        : '—'}
                    </td>
                    <td className="p-4 text-right">
                      <div className="flex justify-end gap-2">
                        <button
                          onClick={() => openApprove(item)}
                          disabled={isSelf}
                          title={isSelf ? t('policyApproval.selfTooltip') : t('policyApproval.approve')}
                          className={`px-2.5 py-1 text-[10px] font-bold rounded border flex items-center gap-1 ${
                            isSelf
                              ? 'bg-slate-800 text-slate-500 border-slate-700 cursor-not-allowed'
                              : 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/30'
                          }`}
                        >
                          <CheckCircle2 className="w-3 h-3" /> {t('policyApproval.approve')}
                        </button>
                        <button
                          onClick={() => openReject(item)}
                          className="px-2.5 py-1 text-[10px] font-bold rounded border bg-rose-500/20 text-rose-300 border-rose-500/30 hover:bg-rose-500/30 flex items-center gap-1"
                        >
                          <XCircle className="w-3 h-3" /> {t('policyApproval.reject')}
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

      {/* Decision Modal */}
      {modal && !modal.overlapWarning && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-6 space-y-4">
            <h3 className="font-extrabold text-white text-sm">
              {modal.decision === 'approve' ? t('policyApproval.approve') : t('policyApproval.reject')} {t('policyApproval.policySuffix')}
            </h3>
            <div className="text-xs text-slate-400 space-y-1">
              <div><span className="text-slate-500">{t('policyApproval.colType')}:</span> {modal.item._type === 'price_list' ? t('policyManager.tabPriceList') : t('policyManager.tabDiscount')}</div>
              <div><span className="text-slate-500">{t('policyManager.colTitle')}:</span> <span className="text-white">{modal.item.title}</span></div>
              <div><span className="text-slate-500">{t('policyApproval.colCreatedBy')}:</span> {modal.item.created_by}</div>
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">
                {t('policyApproval.noteLabel')} {modal.decision === 'reject' && <span className="text-rose-400">*</span>}
              </label>
              <textarea
                value={modal.note}
                onChange={e => setModal({ ...modal, note: e.target.value })}
                placeholder={modal.decision === 'approve' ? t('policyApproval.noteOptional') : t('policyApproval.noteRequired')}
                rows={3}
                className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs focus:outline-none focus:ring-1 focus:ring-blue-500"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setModal(null)} disabled={modal.submitting}
                className="px-3 py-1.5 bg-slate-800 text-slate-300 text-xs font-bold rounded-lg hover:bg-slate-700">
                {t('common.cancel')}
              </button>
              <button onClick={confirmDecision} disabled={modal.submitting}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold text-white ${
                  modal.decision === 'approve'
                    ? 'bg-emerald-600 hover:bg-emerald-500'
                    : 'bg-rose-600 hover:bg-rose-500'
                } disabled:bg-slate-800`}>
                {modal.submitting ? t('policyApproval.submitting') : modal.decision === 'approve' ? t('policyApproval.confirmApprove') : t('policyApproval.confirmReject')}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Overlap Confirmation Modal */}
      {modal && modal.overlapWarning && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="w-full max-w-md bg-slate-900 border border-amber-500/50 rounded-2xl shadow-2xl p-6 space-y-4">
            <h3 className="font-extrabold text-amber-400 text-sm flex items-center gap-2">
              <ShieldAlert className="w-4 h-4" />
              Chồng lấn toàn phạm vi
            </h3>
            <div className="text-xs text-slate-300">
              Chính sách <strong className="text-white">{modal.overlapWarning.superseded_policy_title}</strong>{' '}
              sẽ tự động được đánh dấu <strong className="text-slate-400">Superseded</strong> khi bạn duyệt.
              Đây là hành vi đúng theo BR-03.
            </div>
            <div className="text-[10px] text-slate-500 italic">
              BR-03: Khi một chính sách mới được duyệt có phạm vi trùng hoàn toàn với chính sách đã duyệt,
              chính sách cũ sẽ tự động bị đánh dấu Superseded.
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setModal(null)}
                className="px-3 py-1.5 bg-slate-800 text-slate-300 text-xs font-bold rounded-lg hover:bg-slate-700">
                Huỷ
              </button>
              <button onClick={confirmWithOverlap} disabled={modal.submitting}
                className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold rounded-lg disabled:bg-slate-800">
                {modal.submitting ? 'Đang xử lý...' : 'Tiếp tục duyệt'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default PolicyApproval;
