import React, { useEffect, useState } from 'react';
import { Wrench, Zap, Watch, Cable } from 'lucide-react';
import { specificationsAPI } from '../services/api';

interface SpecStandards {
  charger_wattage?: Array<{ wattage: number; label: string; description: string }>;
  watch_band_sizes?: Array<{ size_mm: number; label: string; compatible_watch_cases: string[] }>;
  cable_types?: Array<{ connector: string; description: string }>;
  warranty_types?: Array<{ type: string; label: string; description: string }>;
}

export const Compatibility: React.FC = () => {
  const [standards, setStandards] = useState<SpecStandards | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchStandards = async () => {
      try {
        const res = await specificationsAPI.getStandards();
        setStandards(res.data);
      } catch (err) {
        console.error('Failed to load compatibility standards', err);
      } finally {
        setLoading(false);
      }
    };
    fetchStandards();
  }, []);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-extrabold text-white tracking-tight">
          Thông số & Tương thích Phụ kiện
        </h1>
        <p className="text-xs text-slate-400 mt-1">
          Tham chiếu nhanh cho nhân viên bán hàng — quy tắc tương thích runtime
          nằm trong Rule Engine
        </p>
      </div>

      {/* Charger Wattage */}
      {standards?.charger_wattage && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-cyan-400 pb-2 border-b border-slate-800">
            <Zap className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Công suất sạc (Watt)</h3>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {standards.charger_wattage.map((item) => (
              <div key={item.wattage} className="p-3 bg-slate-950 rounded-xl border border-slate-800/80">
                <div className="flex items-center gap-2 mb-1">
                  <span className="font-bold text-cyan-400">{item.label}</span>
                </div>
                <p className="text-[11px] text-slate-400">{item.description}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Watch Band Sizes */}
      {standards?.watch_band_sizes && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-purple-400 pb-2 border-b border-slate-800">
            <Watch className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Kích thước dây đồng hồ</h3>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {standards.watch_band_sizes.map((item) => (
              <div key={item.size_mm} className="p-3 bg-slate-950 rounded-xl border border-slate-800/80">
                <div className="font-bold text-purple-400 text-sm mb-1">{item.label}</div>
                <p className="text-[11px] text-slate-400">
                  Tương thích: {item.compatible_watch_cases.join(', ')}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Cable Types */}
      {standards?.cable_types && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-emerald-400 pb-2 border-b border-slate-800">
            <Cable className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Loại cáp / đầu kết nối</h3>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
            {standards.cable_types.map((item) => (
              <div key={item.connector} className="p-3 bg-slate-950 rounded-xl border border-slate-800/80">
                <div className="font-bold text-emerald-400 text-sm mb-1">{item.connector}</div>
                <p className="text-[11px] text-slate-400">{item.description}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Warranty Types */}
      {standards?.warranty_types && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-xl">
          <div className="flex items-center gap-2 text-amber-400 pb-2 border-b border-slate-800">
            <Wrench className="w-5 h-5" />
            <h3 className="font-bold text-white text-sm">Loại bảo hành</h3>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {standards.warranty_types.map((item) => (
              <div key={item.type} className="p-3 bg-slate-950 rounded-xl border border-slate-800/80">
                <div className="font-bold text-amber-400 text-sm mb-1">{item.label}</div>
                <p className="text-[11px] text-slate-400">{item.description}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {loading && (
        <p className="text-slate-500 text-sm">Đang tải dữ liệu...</p>
      )}
    </div>
  );
};
