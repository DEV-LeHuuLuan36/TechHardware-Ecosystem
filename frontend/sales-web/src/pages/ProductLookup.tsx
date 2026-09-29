import React from 'react';
import { Search, Package } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

/**
 * stub for the Sales product lookup page.
 * Full implementation lands in T4.x.
 */
export const ProductLookup: React.FC = () => {
  const { t } = useTranslation();
  return (
    <div className="max-w-3xl mx-auto px-4 py-16 text-center space-y-6">
      <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/30 text-blue-400 text-xs font-semibold">
        <Search className="w-3.5 h-3.5" />
        {t('products.lookupBadge')}
      </div>
      <Package className="w-16 h-16 text-slate-600 mx-auto" />
      <h1 className="text-3xl font-bold text-white">{t('products.lookupTitle')}</h1>
      <p className="text-sm text-slate-400 leading-relaxed">
        {t('products.lookupDescription')}
      </p>
    </div>
  );
};

export default ProductLookup;
