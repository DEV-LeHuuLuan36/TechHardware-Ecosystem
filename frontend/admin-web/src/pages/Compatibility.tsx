import React, { useEffect, useState } from 'react';
import { Wrench, Layers, Zap, Cpu, CheckCircle2, ShieldAlert } from 'lucide-react';
import { specificationsAPI } from '../services/api';

export const Compatibility: React.FC = () => {
  const [standards, setStandards] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchStandards = async () => {
      try {
        const res = await specificationsAPI.getStandards();
        setStandards(res.data);
      } catch (err) {
        console.error('Failed to load specs standards', err);
      } finally {
        setLoading(false);
      }
    };
    fetchStandards();
  }, []);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">Technical Specifications & Compatibility Engine</h1>
        <p className="text-xs text-slate-400 mt-1">
          Industry architecture standards, socket definitions, and automated verification rules
        </p>
      </div>

      {/* Rules Summary Banner */}
      <div className="p-5 rounded-2xl bg-gradient-to-r from-blue-950/40 via-slate-900 to-cyan-950/40 border border-blue-500/30 space-y-3">
        <div className="flex items-center gap-2">
          <Wrench className="w-5 h-5 text-cyan-400" />
          <h2 className="text-sm font-bold text-white">Active Compatibility Matrix Rules</h2>
        </div>
        <p className="text-xs text-slate-300 leading-relaxed max-w-3xl">
          The PC Builder and AI Hardware Advisor evaluate multi-component orders using these hard constraints:
          CPU Socket matching, Motherboard memory generation (DDR5 / DDR4), Total estimated TDP calculations, and 135% PSU headroom rule.
        </p>
      </div>

      {/* Standards Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Socket Standards */}
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-blue-400 pb-2 border-b border-slate-800">
            <Cpu className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Processor Socket Standards</h3>
          </div>

          <div className="space-y-2.5 text-xs">
            <div className="p-3 bg-slate-950 rounded-xl border border-slate-800/80 flex items-center justify-between">
              <div>
                <span className="font-bold text-white">AMD AM5 (LGA 1718)</span>
                <p className="text-[11px] text-slate-400">Ryzen 7000 / 8000 / 9000 Series (DDR5 Only, PCIe 5.0)</p>
              </div>
              <span className="bg-emerald-500/10 text-emerald-400 text-[10px] font-bold px-2 py-0.5 rounded">
                CURRENT GEN
              </span>
            </div>

            <div className="p-3 bg-slate-950 rounded-xl border border-slate-800/80 flex items-center justify-between">
              <div>
                <span className="font-bold text-white">Intel LGA 1700</span>
                <p className="text-[11px] text-slate-400">12th, 13th, and 14th Gen Core i5/i7/i9 (DDR4 & DDR5)</p>
              </div>
              <span className="bg-blue-500/10 text-blue-400 text-[10px] font-bold px-2 py-0.5 rounded">
                COMPATIBLE
              </span>
            </div>

            <div className="p-3 bg-slate-950 rounded-xl border border-slate-800/80 flex items-center justify-between">
              <div>
                <span className="font-bold text-white">AMD AM4 (PGA 1331)</span>
                <p className="text-[11px] text-slate-400">Ryzen 1000 - 5000 Series (DDR4 Only)</p>
              </div>
              <span className="bg-slate-800 text-slate-400 text-[10px] font-bold px-2 py-0.5 rounded">
                LEGACY
              </span>
            </div>
          </div>
        </div>

        {/* Memory & Power Rules */}
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-cyan-400 pb-2 border-b border-slate-800">
            <Zap className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Power & Thermal Formulas</h3>
          </div>

          <div className="space-y-3 text-xs">
            <div className="p-3 bg-slate-950 rounded-xl border border-slate-800/80 space-y-1">
              <div className="font-semibold text-slate-200">System TDP Calculation:</div>
              <div className="font-mono text-cyan-400 text-[11px] bg-slate-900 p-2 rounded">
                Total_TDP = CPU_TDP + GPU_TDP + System_Buffer (100W)
              </div>
            </div>

            <div className="p-3 bg-slate-950 rounded-xl border border-slate-800/80 space-y-1">
              <div className="font-semibold text-slate-200">Recommended PSU Headroom:</div>
              <div className="font-mono text-purple-400 text-[11px] bg-slate-900 p-2 rounded">
                Recommended_PSU = Total_TDP * 1.35 (rounded to nearest 50W)
              </div>
              <p className="text-[11px] text-slate-400 pt-1">
                Guarantees ATX 3.0 transient power excursion safety and 80 Plus Gold operational efficiency.
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
