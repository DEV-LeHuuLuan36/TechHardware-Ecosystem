/**
 * T4.3 — SpecPreviewCard for the MarketingStudio.
 *
 * Reads the target product's specs (via GET /products/{id}) and shows
 * the Sales rep exactly which specs the BR-09 validator will WHITELIST
 * for the LLM. Anything NOT in this list risks being flagged.
 */
import React, { useEffect, useState } from 'react';
import { productsAPI } from '../services/api';
import { Eye } from 'lucide-react';

interface ProductSpec {
  key: string;
  value: string;
  unit: string | null;
}

interface SpecPreviewCardProps {
  productId: string;
  productName: string | null;
  brand: string | null;
}

export const SpecPreviewCard: React.FC<SpecPreviewCardProps> = ({
  productId,
  productName,
  brand,
}) => {
  const [specs, setSpecs] = useState<ProductSpec[] | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!productId) {
      setSpecs(null);
      return;
    }
    let cancelled = false;
    void (async () => {
      setLoading(true);
      try {
        const res = await productsAPI.getById(productId);
        if (cancelled) return;
        const list = (res.data?.specs || []) as ProductSpec[];
        setSpecs(list);
      } catch {
        if (!cancelled) setSpecs([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [productId]);

  return (
    <div className="bg-slate-900/40 border border-slate-800 rounded-xl p-4">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-2 text-xs uppercase tracking-wide text-slate-400">
          <Eye className="w-3.5 h-3.5" />
          Specs được phép dùng (BR-09 allowlist)
        </div>
        {productName && (
          <span className="text-[10px] text-slate-500 truncate max-w-[60%]">
            {productName}
          </span>
        )}
      </div>
      {!productId ? (
        <p className="text-xs text-slate-500 italic">
          Chọn sản phẩm đích để xem các thông số mà BR-09 validator sẽ
          chấp nhận. Mọi thông số khác trong bài viết sẽ bị flag.
        </p>
      ) : loading ? (
        <p className="text-xs text-slate-500 italic">Đang tải specs…</p>
      ) : !specs || specs.length === 0 ? (
        <p className="text-xs text-slate-500 italic">
          Sản phẩm này chưa có specs trong DB.
        </p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {specs.map((sp, i) => (
            <span
              key={i}
              className="text-[11px] px-2 py-1 rounded-md bg-violet-500/10 border border-violet-500/30 text-violet-200 font-mono"
              title={`${sp.key}: ${sp.value}${sp.unit ? ' ' + sp.unit : ''}`}
            >
              {sp.value}
              {sp.unit ? ' ' + sp.unit : ''}
            </span>
          ))}
        </div>
      )}
      {brand && (
        <p className="mt-2 text-[10px] text-slate-500">Hãng: {brand}</p>
      )}
    </div>
  );
};

export default SpecPreviewCard;
