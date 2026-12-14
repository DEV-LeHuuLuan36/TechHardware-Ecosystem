import React from 'react';
import { Link } from 'react-router-dom';
import { Star, Package } from 'lucide-react';
import { Product } from '../types';
import { useTranslation } from '../context/I18nContext';

interface ProductCardProps {
  product: Product;
}

export const ProductCard: React.FC<ProductCardProps> = ({ product }) => {
  const { t } = useTranslation();
  const cheapestVariant = product.variants && product.variants.length > 0
    ? product.variants.reduce((min, v) => (v.price < min.price ? v : min), product.variants[0])
    : null;
  const totalStock = product.variants
    ? product.variants.reduce((sum, v) => sum + (v.stock_qty || 0), 0)
    : 0;

  const warrantyTypeLabel = product.warranty?.type === 'ChinhHang'
    ? t('productCard.warrantyTypeCH')
    : t('productCard.warrantyTypeNK');

  return (
    <div className="group bg-slate-900 border border-slate-800 rounded-xl overflow-hidden hover:border-blue-500/50 hover:shadow-xl hover:shadow-blue-500/10 transition-all flex flex-col justify-between">
      <div className="relative aspect-video sm:aspect-square bg-slate-950 overflow-hidden flex items-center justify-center p-4">
        <Link to={`/product/${product.id}`} className="w-full h-full flex items-center justify-center">
          <Package className="w-16 h-16 text-slate-700 group-hover:text-cyan-400 transition-colors" />
        </Link>
        <span className="absolute top-2.5 left-2.5 bg-slate-900/90 backdrop-blur-md text-slate-300 text-[10px] font-semibold uppercase px-2 py-0.5 rounded border border-slate-700">
          {product.brand}
        </span>
        {product.status === 'Discontinued' && (
          <span className="absolute top-2.5 right-2.5 bg-rose-600 text-white text-[10px] font-bold px-2 py-0.5 rounded shadow">
            {t('productCard.discontinued')}
          </span>
        )}
      </div>

      <div className="p-4 flex-1 flex flex-col justify-between space-y-3">
        <div>
          <div className="flex flex-wrap gap-1.5 mb-2">
            {product.warranty && (
              <span className="text-[10px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 px-1.5 py-0.5 rounded">
                {t('productCard.warrantyMonths', 'BH {n}T').replace('{n}', String(product.warranty.months))} {warrantyTypeLabel}
              </span>
            )}
            {product.variants && product.variants.length > 1 && (
              <span className="text-[10px] font-medium bg-blue-500/10 text-blue-400 border border-blue-500/20 px-1.5 py-0.5 rounded">
                {t('productCard.variantsCount', '{n} biến thể').replace('{n}', String(product.variants.length))}
              </span>
            )}
          </div>
          <Link to={`/product/${product.id}`}>
            <h3 className="text-sm font-semibold text-slate-100 hover:text-cyan-400 line-clamp-2 transition-colors leading-snug">
              {product.name}
            </h3>
          </Link>
        </div>

        <div className="flex items-center justify-between text-xs pt-1 border-t border-slate-800/60">
          <div className="flex items-center gap-1 text-amber-400">
            <Star className="w-3.5 h-3.5 fill-amber-400 text-amber-400" />
            <span className="font-semibold text-slate-200">{product.rating.toFixed(1)}</span>
          </div>
          <span className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
            totalStock > 0
              ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
              : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'
          }`}>
            {totalStock > 0
              ? t('productCard.inStock', 'Còn {n}').replace('{n}', String(totalStock))
              : t('productCard.outOfStock')}
          </span>
        </div>

        <div className="pt-2 flex items-center justify-between gap-2">
          <div className="text-lg font-bold text-cyan-400 tracking-tight">
            {cheapestVariant
              ? `${cheapestVariant.price.toLocaleString('vi-VN')}đ`
              : t('productCard.priceContact')}
          </div>
          <Link
            to={`/product/${product.id}`}
            className="px-3 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-semibold shadow transition-all"
          >
            {t('productCard.detail')}
          </Link>
        </div>
      </div>
    </div>
  );
};