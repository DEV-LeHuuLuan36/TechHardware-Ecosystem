import React, { useEffect, useState } from 'react';
import { ShieldCheck, Plus, X, RefreshCcw } from 'lucide-react';
import { warrantyAPI } from '../services/api';

export const Warranty: React.FC = () => {
  const [policies, setPolicies] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const loadPolicies = async () => {
    setLoading(true);
    try {
      const res = await warrantyAPI.listPolicies();
      setPolicies(res.data || []);
    } catch (err) {
      console.error('Failed to load warranty policies', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPolicies();
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">Hardware Warranty Policies</h1>
        <p className="text-xs text-slate-400 mt-1">
          Standardized factory and authorized distributor warranty terms
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div className="p-5 bg-slate-900 border border-slate-800 rounded-2xl space-y-3">
          <div className="flex items-center gap-2 text-emerald-400 font-bold text-sm">
            <ShieldCheck className="w-5 h-5" />
            <span>Processors & GPUs</span>
          </div>
          <div className="text-2xl font-extrabold text-white">36 Months</div>
          <p className="text-xs text-slate-400">
            Direct replacement for manufacturing defects, burn-in verification, and IMC memory controller stability.
          </p>
        </div>

        <div className="p-5 bg-slate-900 border border-slate-800 rounded-2xl space-y-3">
          <div className="flex items-center gap-2 text-cyan-400 font-bold text-sm">
            <ShieldCheck className="w-5 h-5" />
            <span>High-Speed Memory (RAM)</span>
          </div>
          <div className="text-2xl font-extrabold text-white">60 Months</div>
          <p className="text-xs text-slate-400">
            Lifetime limited warranty on DDR4 and DDR5 memory modules against DRAM chip failures.
          </p>
        </div>

        <div className="p-5 bg-slate-900 border border-slate-800 rounded-2xl space-y-3">
          <div className="flex items-center gap-2 text-purple-400 font-bold text-sm">
            <ShieldCheck className="w-5 h-5" />
            <span>Power Supplies (PSU)</span>
          </div>
          <div className="text-2xl font-extrabold text-white">120 Months</div>
          <p className="text-xs text-slate-400">
            10-Year manufacturer warranty for ATX 3.0 Gold/Platinum units with 12VHPWR cable protection.
          </p>
        </div>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="p-4 border-b border-slate-800 font-bold text-white text-xs">
          Registered Category Policies
        </div>
        <table className="w-full text-left text-xs border-collapse">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-950/70 text-slate-400">
              <th className="p-4 font-semibold">Category ID / Name</th>
              <th className="p-4 font-semibold">Warranty Period</th>
              <th className="p-4 font-semibold">Replacement Window</th>
              <th className="p-4 font-semibold">Terms</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-slate-300">
            {loading ? (
              <tr><td colSpan={4} className="p-6 text-center text-slate-500">Loading...</td></tr>
            ) : policies.length === 0 ? (
              <tr><td colSpan={4} className="p-6 text-center text-slate-500">Standard 36-month policies active.</td></tr>
            ) : (
              policies.map((pol) => (
                <tr key={pol.id || pol.name} className="hover:bg-slate-800/40">
                  <td className="p-4 font-bold text-white">{pol.name}</td>
                  <td className="p-4 font-semibold text-emerald-400">{pol.months} Months</td>
                  <td className="p-4 text-cyan-300">30 Days 1-to-1 Exchange</td>
                  <td className="p-4 text-slate-400 max-w-sm truncate">{pol.terms || 'Manufacturer standard'}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
