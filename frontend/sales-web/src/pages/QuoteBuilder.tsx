import React from 'react';
import { FileText, Calculator } from 'lucide-react';
import { useTranslation } from '../context/I18nContext';

/**
 * stub for the bulk quote builder.
 * Full implementation lands in T4.x — uses Rule Engine for tier selection.
 */
export const QuoteBuilder: React.FC = () => {
  const { t } = useTranslation();
  return (
    <div className="max-w-3xl mx-auto px-4 py-16 text-center space-y-6">
      <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-semibold">
        <Calculator className="w-3.5 h-3.5" />
        {t('orders.quoteBadge')}
      </div>
      <FileText className="w-16 h-16 text-slate-600 mx-auto" />
      <h1 className="text-3xl font-bold text-white">{t('orders.quoteTitle')}</h1>
      <p className="text-sm text-slate-400 leading-relaxed">
        {t('orders.quoteDescription')}
      </p>
    </div>
  );
};

export default QuoteBuilder;
