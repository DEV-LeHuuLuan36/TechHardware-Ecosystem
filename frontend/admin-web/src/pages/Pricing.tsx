import React, { useEffect, useState } from 'react';
import { BadgePercent, Plus, Trash2, X, CheckCircle2 } from 'lucide-react';
import { pricingAPI } from '../services/api';

export const Pricing: React.FC = () => {
  const [policies, setPolicies] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [formData, setFormData] = useState({
    name: 'Summer PC Builder Special',
    discount_percentage: 10,
    min_order_amount: 500,
    code: 'TECH10',
    is_active: true,
  });

  const loadPolicies = async () => {
    setLoading(true);
    try {
      const res = await pricingAPI.listPolicies();
      setPolicies(res.data || []);
    } catch (err) {
      console.error('Failed to load pricing policies', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPolicies();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await pricingAPI.createPolicy(formData);
      setIsModalOpen(false);
      loadPolicies();
    } catch (err) {
      console.error('Failed to create policy', err);
      alert('Error creating discount policy');
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Pricing & Discount Policies</h1>
          <p className="text-xs text-slate-400 mt-1">Configure automated order coupons and hardware discounts</p>
        </div>

        <button
          onClick={() => setIsModalOpen(true)}
          className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold rounded-xl shadow cursor-pointer"
        >
          <Plus className="w-4 h-4" /> New Policy
        </button>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
              <th className="p-4 font-semibold">Policy Name</th>
              <th className="p-4 font-semibold">Promo Code</th>
              <th className="p-4 font-semibold">Discount</th>
              <th className="p-4 font-semibold">Minimum Order</th>
              <th className="p-4 font-semibold">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-slate-300">
            {loading ? (
              <tr><td colSpan={5} className="p-6 text-center text-slate-500">Loading policies...</td></tr>
            ) : policies.length === 0 ? (
              <tr><td colSpan={5} className="p-6 text-center text-slate-500">No active discount policies found.</td></tr>
            ) : (
              policies.map((p) => (
                <tr key={p.id || p.name} className="hover:bg-slate-800/40">
                  <td className="p-4 font-bold text-white flex items-center gap-2">
                    <BadgePercent className="w-4 h-4 text-emerald-400" />
                    <span>{p.name}</span>
                  </td>
                  <td className="p-4 font-mono font-bold text-cyan-400">{p.code || 'GLOBAL'}</td>
                  <td className="p-4 font-bold text-white">{p.discount_percentage}% OFF</td>
                  <td className="p-4 text-slate-400">${p.min_order_amount?.toFixed(2) || '0.00'}</td>
                  <td className="p-4">
                    <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded">
                      ACTIVE
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {isModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm">
          <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <h3 className="font-bold text-white text-sm">Create Discount Policy</h3>
              <button onClick={() => setIsModalOpen(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreate} className="space-y-3 text-xs">
              <div className="space-y-1">
                <label className="text-slate-300 font-semibold">Policy Name</label>
                <input
                  type="text"
                  required
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-slate-300 font-semibold">Promo Code</label>
                  <input
                    type="text"
                    required
                    value={formData.code}
                    onChange={(e) => setFormData({ ...formData, code: e.target.value.toUpperCase() })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white uppercase font-mono"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-slate-300 font-semibold">Discount (%)</label>
                  <input
                    type="number"
                    required
                    value={formData.discount_percentage}
                    onChange={(e) => setFormData({ ...formData, discount_percentage: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                  />
                </div>
              </div>

              <div className="space-y-1">
                <label className="text-slate-300 font-semibold">Minimum Order Amount ($)</label>
                <input
                  type="number"
                  value={formData.min_order_amount}
                  onChange={(e) => setFormData({ ...formData, min_order_amount: Number(e.target.value) })}
                  className="w-full px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white"
                />
              </div>

              <div className="pt-3 border-t border-slate-800 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-3 py-1.5 bg-slate-800 text-slate-300 rounded-lg"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 text-white font-bold rounded-lg shadow"
                >
                  Save Policy
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
