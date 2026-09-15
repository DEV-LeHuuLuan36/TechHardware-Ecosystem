import React from 'react';
import { Search, Package } from 'lucide-react';

/**
 * T2.1b — stub for the Sales product lookup page.
 * Full implementation lands in T4.x.
 */
export const ProductLookup: React.FC = () => {
  return (
    <div className="max-w-3xl mx-auto px-4 py-16 text-center space-y-6">
      <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
        <Search className="w-3.5 h-3.5" />
        Tra cứu sản phẩm & biến thể
      </div>
      <Package className="w-16 h-16 text-slate-600 mx-auto" />
      <h1 className="text-3xl font-bold text-white">Tra cứu sản phẩm</h1>
      <p className="text-sm text-slate-400 leading-relaxed">
        Sales tra cứu model, biến thể (dung lượng, màu, thị trường), giá theo
        biến thể, tồn kho và bảo hành. Trang này sẽ được fill sau khi T4.1
        hoàn tất.
      </p>
    </div>
  );
};

export default ProductLookup;
