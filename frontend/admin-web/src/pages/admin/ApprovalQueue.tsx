import React, { useEffect, useState } from 'react';
import {
  CheckCircle2, XCircle, ShieldAlert, AlertCircle, Loader2,
} from 'lucide-react';
import { documentsAPI, documentVersionsAPI } from '../../services/api';
import { useAuth } from '../../context/AuthContext';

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

/**
 * ApprovalQueue — T1.2 UC-D04, D06 (Sales Manager view).
 *
 * Lists every document version that is currently in ``PendingApproval``,
 * sorted oldest-first so the manager works through them in arrival order.
 *
 * BR-02 enforcement: when ``created_by`` equals the current user's
 * username, the Approve button is disabled with a tooltip explaining
 * the rule. The backend will also reject the request with 409 if the
 * check is bypassed, but we surface it in the UI so the user knows
 * before they click.
 */
export const ApprovalQueue: React.FC = () => {
  const { user: actor } = useAuth();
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
      setError(err.response?.data?.detail || 'Không thể tải hàng đợi.');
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
      setError('Vui lòng nhập lý do từ chối.');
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
      setError(err.response?.data?.detail || 'Không thể xử lý quyết định.');
      setModal((m) => (m ? { ...m, submitting: false } : null));
    }
  };

  const expireApproved = async (item: PendingItem) => {
    const reason = window.prompt('Lý do hết hiệu lực (tuỳ chọn):');
    try {
      await documentVersionsAPI.expire(item.document_id, item.version_id, {
        note: reason || undefined,
      });
      await loadPending();
    } catch (err: any) {
      alert(err.response?.data?.detail || 'Không thể đánh dấu hết hiệu lực.');
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight flex items-center gap-2">
          <ShieldAlert className="w-6 h-6 text-amber-400" /> Hàng đợi phê duyệt
        </h1>
        <p className="text-xs text-slate-400 mt-1">
          Duyệt hoặc từ chối các phiên bản tài liệu đang chờ (sắp xếp theo thời điểm gửi).
        </p>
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
                <th className="p-4 font-semibold">Tài liệu</th>
                <th className="p-4 font-semibold">Phiên bản</th>
                <th className="p-4 font-semibold">Tokens</th>
                <th className="p-4 font-semibold">Người tạo</th>
                <th className="p-4 font-semibold">Gửi lúc</th>
                <th className="p-4 font-semibold text-right">Hành động</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-300">
              {loading ? (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-slate-500">
                    <Loader2 className="w-4 h-4 inline animate-spin mr-1" /> Đang tải...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-slate-500">
                    Không có tài liệu nào đang chờ duyệt.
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
                              title="BR-02: bạn không thể tự duyệt phiên bản của chính mình"
                            >
                              BẠN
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
                            title={isSelf ? 'BR-02: không thể tự duyệt' : 'Duyệt phiên bản'}
                          >
                            <CheckCircle2 className="w-3 h-3" /> Duyệt
                          </button>
                          <button
                            onClick={() => openModal(item, 'reject')}
                            className="px-2.5 py-1 text-[10px] font-bold rounded border bg-rose-500/20 text-rose-300 border-rose-500/30 hover:bg-rose-500/30 flex items-center gap-1"
                          >
                            <XCircle className="w-3 h-3" /> Từ chối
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
              {modal.decision === 'approve' ? 'Duyệt' : 'Từ chối'} phiên bản
            </h3>
            <div className="text-xs text-slate-400">
              <div><span className="text-slate-500">Tài liệu:</span> <span className="text-white font-semibold">{modal.item.document_title}</span></div>
              <div><span className="text-slate-500">Phiên bản:</span> <span className="text-white font-mono">v{modal.item.version_no}</span></div>
              <div><span className="text-slate-500">Người tạo:</span> <span className="text-white">{modal.item.created_by}</span></div>
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-300">
                Ghi chú {modal.decision === 'reject' && <span className="text-rose-400">*</span>}
              </label>
              <textarea
                value={modal.note}
                onChange={(e) => setModal({ ...modal, note: e.target.value })}
                placeholder={modal.decision === 'approve' ? 'Không bắt buộc' : 'Bắt buộc khi từ chối'}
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
                Huỷ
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
                {modal.submitting ? 'Đang xử lý...' : modal.decision === 'approve' ? 'Xác nhận duyệt' : 'Xác nhận từ chối'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ApprovalQueue;
