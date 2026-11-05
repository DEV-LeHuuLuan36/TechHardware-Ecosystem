import React, { useEffect, useRef, useState } from 'react';
import {
  BadgePercent, Plus, Send, X, AlertCircle,
  Loader2, FileUp, FileDown,
} from 'lucide-react';
import {
  policiesAPI, DiscountPolicy, PriceList, DiscountTier,
  policyImportAPI, PolicyPreviewResponse, PolicyImportRow,
  getErrorMessage, downloadFile,
} from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../context/I18nContext';
import { canDo } from '../../permissions';
import { Link } from 'react-router-dom';
import { formatDate, formatVND } from '../../utils/format';
import { POLICY_STATUS_LABEL_KEY } from '../../utils/status';

const S: Record<string, string> = {
  Draft: 'bg-slate-500/15 text-slate-300 border border-slate-500/30',
  PendingApproval: 'bg-amber-500/15 text-amber-400 border border-amber-500/30',
  Approved: 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30',
  Rejected: 'bg-rose-500/15 text-rose-400 border border-rose-500/30',
  Superseded: 'bg-slate-700/30 text-slate-400 border border-slate-600/30',
  Expired: 'bg-slate-700/30 text-slate-500 border border-slate-700/30',
};

const F = 'w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs focus:outline-none focus:ring-1 focus:ring-blue-500';

function TierPreview({ tiers }: { tiers: DiscountTier[] }) {
  const lookup = (qty: number): DiscountTier | null => {
    const sorted = [...tiers].sort((a, b) => a.min_qty - b.min_qty);
    for (const t of sorted) {
      if (qty < t.min_qty) return null;
      if (t.max_qty === null || qty <= t.max_qty) return t;
    }
    return null;
  };
  return (
    <div className="p-3 bg-slate-950/50 border border-slate-800 rounded-lg text-[10px] text-slate-400 space-y-1">
      <div className="font-semibold text-slate-300 mb-1">Bảng chiết khấu theo số lượng (BR-04 — SL → %):</div>
      {([1, 4, 5, 9, 10, 100] as number[]).map(qty => {
        const hit = lookup(qty);
        return (
          <div key={qty} className="flex gap-4">
            <span className="w-8">qty={qty}</span>
            <span className={hit ? 'text-emerald-300' : 'text-slate-600'}>
              {hit ? `${hit.percent}%` : '— không có bậc'}
            </span>
          </div>
        );
      })}
    </div>
  );
}

                                                                                                                                                                                                                         
export const PolicyManager: React.FC = () => {
  const { user: actor } = useAuth();
  const { t } = useTranslation();
  const [tab, setTab] = useState<'pl' | 'dp'>('pl');

  const [priceLists, setPriceLists] = useState<PriceList[]>([]);
  const [discountPolicies, setDiscountPolicies] = useState<DiscountPolicy[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [priceListsError, setPriceListsError] = useState<string | null>(null);
  const [discountPoliciesError, setDiscountPoliciesError] = useState<string | null>(null);

  const [showPL, setShowPL] = useState(false);
  const [plForm, setPlForm] = useState({
    title: '', product_id: '', list_price: 0,
    effective_from: new Date().toISOString().slice(0, 10),
    effective_to: '', notes: '',
  });
  const [plSubmitting, setPlSubmitting] = useState(false);

  const [showDP, setShowDP] = useState(false);
  const [dpForm, setDpForm] = useState({
    title: '',
    product_ids: [] as string[],
    category_ids: [] as string[],
    tiers: [{ min_qty: 1, max_qty: null, percent: 0 }] as DiscountTier[],
    effective_from: new Date().toISOString().slice(0, 10),
    effective_to: '',
  });
  const [tierErr, setTierErr] = useState<string | null>(null);
  const [dpSubmitting, setDpSubmitting] = useState(false);

  const load = async () => {
    setLoading(true);
    setPriceListsError(null);
    setDiscountPoliciesError(null);
    setError(null);
    const [plRes, dpRes] = await Promise.allSettled([
      policiesAPI.listPriceLists(),
      policiesAPI.listDiscountPolicies(),
    ]);
    if (plRes.status === 'fulfilled') {
      setPriceLists(plRes.value.data ?? []);
    } else {
      setPriceLists([]);
      setPriceListsError(getErrorMessage(plRes.reason, t('policyManager.loadError')));
    }
    if (dpRes.status === 'fulfilled') {
      setDiscountPolicies(dpRes.value.data ?? []);
    } else {
      setDiscountPolicies([]);
      setDiscountPoliciesError(getErrorMessage(dpRes.reason, t('policyManager.loadError')));
    }
    setLoading(false);
  };

  useEffect(() => { load(); }, []);


  const openPL = () => {
    setPlForm({
      title: '', product_id: '', list_price: 0,
      effective_from: new Date().toISOString().slice(0, 10),
      effective_to: '', notes: '',
    });
    setShowPL(true);
  };

  const savePL = async () => {
    setPlSubmitting(true);
    try {
      const p = {
        title: plForm.title,
        product_id: plForm.product_id,
        list_price: plForm.list_price,
        effective_from: plForm.effective_from,
        effective_to: plForm.effective_to || null,
        notes: plForm.notes || null,
      };
      await policiesAPI.createPriceList(p as any);
      setShowPL(false);
      await load();
    } catch (e: any) {
      setError(getErrorMessage(e, t('policyManager.saveError')));
    } finally {
      setPlSubmitting(false);
    }
  };

  const sendPL = async (id: string) => {
    await policiesAPI.submitPriceList(id);
    await load();
  };

  const decidePL = async (id: string, decision: 'approve' | 'reject') => {
    setError(null);
    try {
      const note = decision === 'reject'
        ? window.prompt(t('policyManager.rejectReasonPrompt', 'Lý do từ chối:'), '')
        : undefined;
      if (decision === 'reject' && !note?.trim()) return;
      await policiesAPI.decidePriceList(id, { decision, note });
      await load();
    } catch (e: any) {
      setError(getErrorMessage(e, t('policyManager.saveError')));
    }
  };

  const decideDP = async (id: string, decision: 'approve' | 'reject') => {
    setError(null);
    try {
      const note = decision === 'reject'
        ? window.prompt(t('policyManager.rejectReasonPrompt', 'Lý do từ chối:'), '')
        : undefined;
      if (decision === 'reject' && !note?.trim()) return;
      await policiesAPI.decideDiscountPolicy(id, { decision, note });
      await load();
    } catch (e: any) {
      setError(getErrorMessage(e, t('policyManager.saveError')));
    }
  };


  const openDP = () => {
    setDpForm({
      title: '', product_ids: [], category_ids: [],
      tiers: [{ min_qty: 1, max_qty: null, percent: 0 }],
      effective_from: new Date().toISOString().slice(0, 10),
      effective_to: '',
    });
    setTierErr(null);
    setShowDP(true);
  };

  const addTier = () => {
    setDpForm(f => ({
      ...f,
      tiers: [...f.tiers, { min_qty: 1, max_qty: null, percent: 0 }],
    }));
    setTierErr(null);
  };

  const removeTier = (i: number) => {
    setDpForm(f => ({ ...f, tiers: f.tiers.filter((_: unknown, idx: number) => idx !== i) }));
    setTierErr(null);
  };

  const validateTiers = (tiers: DiscountTier[]): string => {
    if (!tiers.length) return 'Cần ít nhất 1 bậc.';
    for (const t of tiers) {
      if (t.min_qty < 1) return 'min_qty phải >= 1';
      if (t.percent < 0 || t.percent > 100) return 'percent phải 0..100';
      if (t.max_qty !== null && t.max_qty < t.min_qty) return 'max_qty phải >= min_qty';
    }
    const sorted = [...tiers].sort((a, b) => a.min_qty - b.min_qty);
    for (let i = 0; i < sorted.length - 1; i++) {
      const a = sorted[i];
      const b = sorted[i + 1];
      if (a.max_qty !== null && a.max_qty >= b.min_qty) {
        return `Bậc chồng lấn: [${a.min_qty}..${a.max_qty}] và [${b.min_qty}..]`;
      }
    }
    return '';
  };

  const saveDP = async () => {
    const err = validateTiers(dpForm.tiers);
    if (err) { setTierErr(err); return; }
    setDpSubmitting(true);
    try {
      const p = {
        title: dpForm.title,
        product_ids: dpForm.product_ids,
        category_ids: dpForm.category_ids,
        tiers: dpForm.tiers,
        effective_from: dpForm.effective_from,
        effective_to: dpForm.effective_to || null,
      };
      await policiesAPI.createDiscountPolicy(p as any);
      setShowDP(false);
      await load();
    } catch (e: any) {
      setError(getErrorMessage(e, t('policyManager.saveError')));
    } finally {
      setDpSubmitting(false);
    }
  };

  const sendDP = async (id: string) => {
    await policiesAPI.submitDiscountPolicy(id);
    await load();
  };

  const [showImport, setShowImport] = useState<null | 'pl' | 'dp'>(null);

  const canCreate = canDo(actor?.role, 'pricing', 'create');
  const canApprove = canDo(actor?.role, 'pricing', 'approve');

  return (
    <div className="space-y-6">
      {}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2">
            <BadgePercent className="w-6 h-6 text-amber-400" />
            {t('policyManager.title')}
          </h1>
          <p className="text-xs text-slate-400 mt-1">{t('policyManager.subtitle')}</p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setTab('pl')}
            className={`px-4 py-2 text-xs font-bold rounded-xl border transition-colors ${
              tab === 'pl' ? 'bg-blue-600 text-white border-blue-500' : 'bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            {t('policyManager.tabPriceList')}
          </button>
          <button
            onClick={() => setTab('dp')}
            className={`px-4 py-2 text-xs font-bold rounded-xl border transition-colors ${
              tab === 'dp' ? 'bg-amber-600 text-white border-amber-500' : 'bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800'
            }`}
          >
            {t('policyManager.tabDiscount')}
          </button>
          {canCreate && tab === 'pl' && (
            <button
              onClick={openPL}
              className="px-4 py-2 text-xs font-bold rounded-xl bg-blue-600 hover:bg-blue-500 text-white border border-blue-500 inline-flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" /> {t('policyManager.addPriceList', 'Thêm bảng giá')}
            </button>
          )}
          {canCreate && tab === 'dp' && (
            <button
              onClick={openDP}
              className="px-4 py-2 text-xs font-bold rounded-xl bg-amber-600 hover:bg-amber-500 text-white border border-amber-500 inline-flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" /> {t('policyManager.addDiscountPolicy', 'Thêm chính sách')}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {}
      {tab === 'pl' && (
        <div className="space-y-4">
          <div className="text-xs text-slate-500 italic text-right">
            {t('policyManager.docxSourcedNote')}{' '}
            <Link to="/docx-sessions" className="text-cyan-400 hover:text-cyan-300 font-semibold">
              {t('policyManager.docxSourcedLink')}
            </Link>
          </div>
          {priceListsError && (
            <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{priceListsError}</span>
            </div>
          )}
          <Table
            columns={[t('policyManager.colTitle'), t('policyManager.colProductId'), t('policyManager.colPrice'), t('policyManager.colEffective'), t('policyManager.colStatus'), t('policyManager.colCreatedBy'), '']}
            loading={loading}
            rows={priceLists}
            error={error}
            renderRow={(pl) => (
              <>
                <td className="p-4 text-white font-bold">{pl.title}</td>
                <td className="p-4 text-slate-400 font-mono">{pl.product_id}</td>
                <td className="p-4 text-emerald-300 font-mono">{formatVND(pl.list_price)}</td>
                <td className="p-4 text-slate-400">
                  {formatDate(pl.effective_from)}
                  {pl.effective_to ? ` — ${formatDate(pl.effective_to)}` : ' — ∞'}
                </td>
                <td className="p-4">
                  <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${S[pl.status] || ''}`}>
                    {t(POLICY_STATUS_LABEL_KEY[pl.status] || 'policyManager.statusApproved')}
                  </span>
                </td>
                <td className="p-4 text-slate-400">{pl.created_by}</td>
                <td className="p-4 text-right">
                  <div className="flex justify-end items-center gap-1.5">
                    {pl.status === 'Draft' && pl.created_by === actor?.username && (
                      <button onClick={() => sendPL(pl.id)}
                        className="flex items-center gap-1 px-2 py-1 text-[10px] bg-amber-500/20 text-amber-300 hover:bg-amber-500/30 border border-amber-500/30 rounded font-bold">
                        <Send className="w-3 h-3" /> {t('policyManager.submit')}
                      </button>
                    )}
                    {canApprove && pl.status === 'PendingApproval' && pl.created_by !== actor?.username && (
                      <>
                        <button onClick={() => decidePL(pl.id, 'approve')}
                          className="px-2 py-1 text-[10px] bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/30 border border-emerald-500/30 rounded font-bold">
                          {t('policyManager.approve', 'Duyệt')}
                        </button>
                        <button onClick={() => decidePL(pl.id, 'reject')}
                          className="px-2 py-1 text-[10px] bg-rose-500/20 text-rose-300 hover:bg-rose-500/30 border border-rose-500/30 rounded font-bold">
                          {t('policyManager.reject', 'Từ chối')}
                        </button>
                      </>
                    )}
                  </div>
                </td>
              </>
            )}
          />
        </div>
      )}

      {}
      {tab === 'dp' && (
        <div className="space-y-4">
          <div className="text-xs text-slate-500 italic text-right">
            {t('policyManager.docxSourcedNote')}{' '}
            <Link to="/docx-sessions" className="text-cyan-400 hover:text-cyan-300 font-semibold">
              {t('policyManager.docxSourcedLink')}
            </Link>
          </div>
          {discountPoliciesError && (
            <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{discountPoliciesError}</span>
            </div>
          )}
          <Table
            columns={[t('policyManager.colTitle'), t('policyManager.colScope'), t('policyManager.colTiers'), t('policyManager.colEffective'), t('policyManager.colStatus'), t('policyManager.colCreatedBy'), '']}
            loading={loading}
            rows={discountPolicies}
            error={error}
            renderRow={(dp) => (
              <>
                <td className="p-4 text-white font-bold">{dp.title}</td>
                <td className="p-4 text-slate-400 text-[10px]">
                  {dp.product_ids.length > 0
                    ? `${dp.product_ids.length} sản phẩm`
                    : dp.category_ids.length > 0
                      ? `${dp.category_ids.length} danh mục`
                      : <span className="italic text-slate-600">Toàn cục</span>}
                </td>
                <td className="p-4 text-slate-300 font-mono">{dp.tiers?.length ?? 0}</td>
                <td className="p-4 text-slate-400">
                  {formatDate(dp.effective_from)}
                  {dp.effective_to ? ` — ${formatDate(dp.effective_to)}` : ' — ∞'}
                </td>
                <td className="p-4">
                  <span className={`text-[10px] font-bold px-2 py-0.5 rounded border ${S[dp.status] || ''}`}>
                    {t(POLICY_STATUS_LABEL_KEY[dp.status] || 'policyManager.statusApproved')}
                  </span>
                  {dp.status === 'Rejected' && dp.rejection_note && (
                    <div className="text-[10px] text-rose-300 mt-0.5 italic">"{dp.rejection_note}"</div>
                  )}
                </td>
                <td className="p-4 text-slate-400">{dp.created_by}</td>
                <td className="p-4 text-right">
                  <div className="flex justify-end items-center gap-1.5">
                    {dp.status === 'Draft' && dp.created_by === actor?.username && (
                      <button onClick={() => sendDP(dp.id)}
                        className="flex items-center gap-1 px-2 py-1 text-[10px] bg-amber-500/20 text-amber-300 hover:bg-amber-500/30 border border-amber-500/30 rounded font-bold">
                        <Send className="w-3 h-3" /> {t('policyManager.submit')}
                      </button>
                    )}
                    {canApprove && dp.status === 'PendingApproval' && dp.created_by !== actor?.username && (
                      <>
                        <button onClick={() => decideDP(dp.id, 'approve')}
                          className="px-2 py-1 text-[10px] bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/30 border border-emerald-500/30 rounded font-bold">
                          {t('policyManager.approve', 'Duyệt')}
                        </button>
                        <button onClick={() => decideDP(dp.id, 'reject')}
                          className="px-2 py-1 text-[10px] bg-rose-500/20 text-rose-300 hover:bg-rose-500/30 border border-rose-500/30 rounded font-bold">
                          {t('policyManager.reject', 'Từ chối')}
                        </button>
                      </>
                    )}
                  </div>
                </td>
              </>
            )}
          />
        </div>
      )}

      {}
      {showPL && (
        <Modal title="Tạo bảng giá" onClose={() => setShowPL(false)}>
          <div className="space-y-4">
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Tiêu đề</span>
              <input className={F} value={plForm.title}
                onChange={e => setPlForm(f => ({ ...f, title: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Product ID</span>
              <input className={F} value={plForm.product_id}
                onChange={e => setPlForm(f => ({ ...f, product_id: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Giá niêm yết (VND)</span>
              <input type="number" className={F} value={plForm.list_price} min={0}
                onChange={e => setPlForm(f => ({ ...f, list_price: parseFloat(e.target.value) || 0 }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Từ ngày</span>
              <input type="date" className={F} value={plForm.effective_from}
                onChange={e => setPlForm(f => ({ ...f, effective_from: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Đến ngày (không bắt buộc)</span>
              <input type="date" className={F} value={plForm.effective_to}
                onChange={e => setPlForm(f => ({ ...f, effective_to: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Ghi chú</span>
              <textarea className={`${F} resize-none`} rows={2} value={plForm.notes}
                onChange={e => setPlForm(f => ({ ...f, notes: e.target.value }))} />
            </label>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowPL(false)}
                className="px-4 py-2 bg-slate-800 text-slate-300 text-xs font-bold rounded-lg hover:bg-slate-700">
                Huỷ
              </button>
              <button onClick={savePL} disabled={plSubmitting}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-lg disabled:bg-slate-800 disabled:text-slate-500">
                {plSubmitting ? 'Đang lưu...' : 'Lưu'}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {}
      {showDP && (
        <Modal title="Tạo chính sách chiết khấu" onClose={() => setShowDP(false)}>
          <div className="space-y-4">
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Tiêu đề</span>
              <input className={F} value={dpForm.title}
                onChange={e => setDpForm(f => ({ ...f, title: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">
                Product IDs (phẩy, trống = toàn cục)
              </span>
              <input className={F} placeholder="P1,P2"
                value={dpForm.product_ids.join(',')}
                onChange={e => setDpForm(f => ({
                  ...f,
                  product_ids: e.target.value.split(',').map(s => s.trim()).filter(Boolean),
                }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Category IDs (phẩy)</span>
              <input className={F} placeholder="C1,C2"
                value={dpForm.category_ids.join(',')}
                onChange={e => setDpForm(f => ({
                  ...f,
                  category_ids: e.target.value.split(',').map(s => s.trim()).filter(Boolean),
                }))} />
            </label>

            {}
            <div>
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-semibold text-slate-300">Các bậc chiết khấu</span>
                <button onClick={addTier}
                  className="text-xs text-amber-400 hover:text-amber-300 flex items-center gap-1">
                  <Plus className="w-3 h-3" /> Thêm bậc
                </button>
              </div>
              <div className="space-y-2">
                {dpForm.tiers.map((tier, i) => (
                  <div key={i} className="flex items-center gap-2 text-xs">
                    <span className="text-slate-600 w-4 shrink-0">{i + 1}.</span>
                    <input type="number" className={`${F} w-16`} placeholder="Từ"
                      min={1} value={tier.min_qty}
                      onChange={e => {
                        const v = parseInt(e.target.value, 10);
                        setDpForm(f => ({
                          ...f,
                          tiers: f.tiers.map((t, idx) =>
                            idx === i ? { ...t, min_qty: v || 1 } : t
                          ),
                        }));
                        setTierErr(null);
                      }} />
                    <span className="text-slate-600">—</span>
                    <input type="number" className={`${F} w-16`} placeholder="Đến (∞)"
                      min={1} value={tier.max_qty ?? ''}
                      onChange={e => {
                        const v = parseInt(e.target.value, 10);
                        setDpForm(f => ({
                          ...f,
                          tiers: f.tiers.map((t, idx) =>
                            idx === i ? { ...t, max_qty: isNaN(v) ? null : v } : t
                          ),
                        }));
                        setTierErr(null);
                      }} />
                    <input type="number" className={`${F} w-14`} placeholder="%"
                      min={0} max={100} value={tier.percent}
                      onChange={e => {
                        const v = parseFloat(e.target.value);
                        setDpForm(f => ({
                          ...f,
                          tiers: f.tiers.map((t, idx) =>
                            idx === i ? { ...t, percent: v || 0 } : t
                          ),
                        }));
                        setTierErr(null);
                      }} />
                    <span className="text-slate-600">%</span>
                    {dpForm.tiers.length > 1 && (
                      <button onClick={() => removeTier(i)}
                        className="text-rose-400 hover:text-rose-300 ml-auto">
                        <X className="w-4 h-4" />
                      </button>
                    )}
                  </div>
                ))}
                {tierErr && (
                  <div className="text-rose-400 text-[10px] flex items-center gap-1">
                    <AlertCircle className="w-3 h-3" /> {tierErr}
                  </div>
                )}
              </div>
            </div>

            <TierPreview tiers={dpForm.tiers} />

            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Từ ngày</span>
              <input type="date" className={F} value={dpForm.effective_from}
                onChange={e => setDpForm(f => ({ ...f, effective_from: e.target.value }))} />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-300 mb-1 block">Đến ngày (không bắt buộc)</span>
              <input type="date" className={F} value={dpForm.effective_to}
                onChange={e => setDpForm(f => ({ ...f, effective_to: e.target.value }))} />
            </label>

            <div className="flex justify-end gap-2">
              <button onClick={() => setShowDP(false)}
                className="px-4 py-2 bg-slate-800 text-slate-300 text-xs font-bold rounded-lg hover:bg-slate-700">
                Huỷ
              </button>
              <button onClick={saveDP} disabled={dpSubmitting}
                className="px-4 py-2 bg-amber-600 hover:bg-amber-500 text-white text-xs font-bold rounded-lg disabled:bg-slate-800 disabled:text-slate-500">
                {dpSubmitting ? 'Đang lưu...' : 'Lưu'}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {showImport && (
        <ImportPolicyModal
          kind={showImport === 'pl' ? 'price_list' : 'discount_policy'}
          onClose={() => setShowImport(null)}
          onImported={async () => { setShowImport(null); await load(); }}
        />
      )}

      {}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 text-xs text-slate-400">
        {t('policyManager.docxSourcedNote')}{' '}
        <Link to="/docx-sessions" className="text-cyan-300 hover:text-cyan-200 underline">
          {t('policyManager.docxSourcedLink')}
        </Link>
      </div>
    </div>
  );
};


function Table({
  columns,
  loading,
  rows,
  error,
  renderRow,
}: {
  columns: string[];
  loading: boolean;
  rows: any[];
  error?: string | null;
  renderRow: (row: any) => React.ReactNode;
}) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
              {columns.map((col, i) => (
                <th key={i} className="p-4 font-semibold">{col}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-slate-300">
            {loading ? (
              <tr>
                <td colSpan={columns.length} className="p-8 text-center text-slate-500">
                  <Loader2 className="w-4 h-4 inline animate-spin mr-1" /> Đang tải...
                </td>
              </tr>
            ) : error ? (
              <tr>
                <td colSpan={columns.length} className="p-8 text-center text-rose-300">
                  {error}
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="p-8 text-center text-slate-500">
                  Chưa có dữ liệu.
                </td>
              </tr>
            ) : (
              rows.map((row, i) => (
                <tr key={row.id ?? i} className="hover:bg-slate-800/40">
                  {renderRow(row)}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ImportPolicyModal({
  kind, onClose, onImported,
}: {
  kind: 'price_list' | 'discount_policy';
  onClose: () => void;
  onImported: () => void | Promise<void>;
}) {
  const { t } = useTranslation();
  const fileInput = useRef<HTMLInputElement>(null);
  const [filename, setFilename] = useState<string | null>(null);
  const [preview, setPreview] = useState<PolicyPreviewResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ created: number; detail: Array<{ row_title?: string; ok: boolean; reason?: string; id?: string }> } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const onPick = async (file: File) => {
    setFilename(file.name);
    setPreview(null);
    setErr(null);
    setDone(null);
    setBusy(true);
    try {
      const res = await policyImportAPI.preview(kind, file);
      setPreview(res.data);
    } catch (e: any) {
      setErr(getErrorMessage(e, t('policyManager.importPreviewError')));
    } finally {
      setBusy(false);
    }
  };

  const onCommit = async () => {
    if (!preview) return;
    setBusy(true);
    setErr(null);
    try {
      const rows: PolicyImportRow[] = preview.preview_rows
        .filter((r) => r.title && r.effective_from)
        .map((r) => ({
          title: r.title!,
          product_id: r.product_id ?? null,
          product_ids: r.product_ids ?? null,
          category_ids: r.category_ids ?? null,
          list_price: r.list_price ?? null,
          effective_from: r.effective_from!,
          effective_to: r.effective_to ?? null,
          tiers: r.tiers ?? null,
          notes: r.notes ?? null,
        }));
      const res = await policyImportAPI.commit(kind, rows);
      setDone(res.data);
      await onImported();
    } catch (e: any) {
      setErr(getErrorMessage(e, t('policyManager.importCommitError')));
    } finally {
      setBusy(false);
    }
  };

  const onDownloadSample = () => {
    const blob = policyImportAPI.sampleExcel(kind);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = kind === 'price_list' ? 'sample_price_list.csv' : 'sample_discount_policy.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  const onDownloadTemplate = async (format: 'xlsx' | 'docx') => {
    const kindPath = kind === 'price_list' ? 'price_list' : 'discount_policy';
    const result = await downloadFile(
      `/ingestion/policy/template?kind=${kindPath}&format=${format}`,
      {
        fallbackName: `${kindPath}_template.${format}`,
        errorLabel: t('policyManager.importPreviewError'),
      },
    );
    if (!result.ok) {
      setErr(result.message);
    }
  };

  const previewRows = preview?.preview_rows ?? [];
  const rowErrors = preview?.row_errors ?? [];
  const hasErrors = rowErrors.length > 0;

  return (
    <Modal
      title={kind === 'price_list' ? t('policyManager.importPriceListTitle') : t('policyManager.importDiscountTitle')}
      onClose={onClose}
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInput}
            type="file"
            accept=".xlsx,.xls,.csv,.docx,.pdf"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) onPick(f);
            }}
          />
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            disabled={busy}
            className="flex items-center gap-2 px-3 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-xs font-bold rounded-lg"
          >
            <FileUp className="w-4 h-4" /> {t('policyManager.chooseFile')}
          </button>
          <button
            type="button"
            onClick={onDownloadSample}
            className="flex items-center gap-2 px-3 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold rounded-lg border border-slate-700"
          >
            <FileDown className="w-4 h-4" /> {t('policyManager.downloadSample')}
          </button>
          <button
            type="button"
            onClick={() => onDownloadTemplate('xlsx')}
            data-testid="policy-template-xlsx"
            className="flex items-center gap-2 px-3 py-2 bg-emerald-700 hover:bg-emerald-600 text-white text-xs font-bold rounded-lg border border-emerald-800"
          >
            <FileDown className="w-4 h-4" /> {t('policyManager.downloadTemplateXlsx')}
          </button>
          <button
            type="button"
            onClick={() => onDownloadTemplate('docx')}
            data-testid="policy-template-docx"
            className="flex items-center gap-2 px-3 py-2 bg-sky-700 hover:bg-sky-600 text-white text-xs font-bold rounded-lg border border-sky-800"
          >
            <FileDown className="w-4 h-4" /> {t('policyManager.downloadTemplateDocx')}
          </button>
          {filename && <span className="text-xs text-slate-400">{filename}</span>}
        </div>

        {err && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-lg text-xs text-rose-300 flex items-center gap-2">
            <AlertCircle className="w-4 h-4" />
            <span>{err}</span>
          </div>
        )}

        {busy && !preview && (
          <div className="text-xs text-slate-400 flex items-center gap-2">
            <Loader2 className="w-4 h-4 animate-spin" /> {t('policyManager.previewing')}
          </div>
        )}

        {preview && (
          <>
            <div className="text-[11px] text-slate-400">
              {t('policyManager.previewSummary', {
                n: String(preview.row_count),
                cols: preview.detected_columns.join(', '),
              })}
            </div>
            {hasErrors && (
              <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-lg text-xs text-rose-300 space-y-1 max-h-32 overflow-auto">
                {rowErrors.slice(0, 10).map((e, i) => (
                  <div key={i}>
                    {t('policyManager.rowError', { row: e.row, column: e.column, message: e.message })}
                  </div>
                ))}
                {rowErrors.length > 10 && (
                  <div className="italic">… {t('policyManager.moreErrors', { n: String(rowErrors.length - 10) })}</div>
                )}
              </div>
            )}
            <div className="overflow-x-auto max-h-64 overflow-y-auto border border-slate-800 rounded-lg">
              <table className="w-full text-left text-[11px]">
                <thead className="bg-slate-950 text-slate-400 sticky top-0">
                  <tr>
                    {(preview.detected_columns.length ? preview.detected_columns : ['title', 'product_id', 'list_price', 'effective_from', 'effective_to']).map((c) => (
                      <th key={c} className="px-2 py-1.5">{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800 text-slate-300">
                  {previewRows.slice(0, 20).map((r, i) => (
                    <tr key={i}>
                      {preview.detected_columns.map((c) => (
                        <td key={c} className="px-2 py-1.5">{String((r as any)[c] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {done && (
              <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-lg text-xs text-emerald-300 space-y-1">
                <div>{t('policyManager.importedCount', { n: String(done.created) })}</div>
                {done.detail.filter((d) => !d.ok).map((d, i) => (
                  <div key={i}>• {d.row_title}: {d.reason}</div>
                ))}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={onClose}
                className="px-4 py-2 bg-slate-800 text-slate-300 text-xs font-bold rounded-lg hover:bg-slate-700"
              >
                {t('common.close')}
              </button>
              <button
                onClick={onCommit}
                disabled={busy || hasErrors || previewRows.length === 0 || done !== null}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 disabled:text-slate-500 text-white text-xs font-bold rounded-lg"
              >
                {busy ? t('policyManager.importing') : t('policyManager.importN', { n: String(previewRows.length) })}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

function Modal({
  title, onClose, children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
      <div className="w-full max-w-lg bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-6 space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="font-extrabold text-white text-sm">{title}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-5 h-5" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export default PolicyManager;
