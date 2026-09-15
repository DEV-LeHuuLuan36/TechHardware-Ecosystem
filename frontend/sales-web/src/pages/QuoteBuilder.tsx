import React from 'react';
import { FileText, Calculator } from 'lucide-react';

/**
 * T2.1b — stub for the bulk quote builder.
 * Full implementation lands in T4.x — uses Rule Engine for tier selection.
 */
export const QuoteBuilder: React.FC = () => {
  return (
    <div className="max-w-3xl mx-auto px-4 py-16 text-center space-y-6">
      <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-semibold">
        <Calculator className="w-3.5 h-3.5" />
        Soạn báo giá
      </div>
      <FileText className="w-16 h-16 text-slate-600 mx-auto" />
      <h1 className="text-3xl font-bold text-white">Báo giá đơn số lượng lớn</h1>
      <p className="text-sm text-slate-400 leading-relaxed">
        Sales chọn sản phẩm, biến thể và số lượng; hệ thống gọi Rule Engine để
        áp bậc chiết khấu (1–9 / 10–19 / 20–49 / 50+) và sinh báo giá có căn cứ.
        Stub này sẽ được fill sau khi T3.1 (Context Assembly) hoàn tất.
      </p>
    </div>
  );
};

export default QuoteBuilder;
