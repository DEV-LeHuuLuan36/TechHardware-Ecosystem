/**
 * Language switch button used in both sales-web and admin-web nav bars.
 * Renders as `VI | EN` with the active locale highlighted. Persisted via
 * the I18nProvider (localStorage `TH_LOCALE`).
 */
import React from 'react';
import { useLocaleSwitch } from '../context/I18nContext';

export const LanguageSwitcher: React.FC<{ className?: string }> = ({ className }) => {
  const { locale, setLocale } = useLocaleSwitch();
  return (
    <div
      className={`inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-900/80 px-1 py-0.5 text-[10px] font-bold ${
        className ?? ''
      }`}
      role="group"
      aria-label="Language switch"
    >
      <button
        type="button"
        onClick={() => setLocale('vi')}
        aria-pressed={locale === 'vi'}
        className={`px-2 py-0.5 rounded-full transition-colors ${
          locale === 'vi'
            ? 'bg-cyan-500 text-slate-950 shadow'
            : 'text-slate-300 hover:text-white'
        }`}
      >
        VI
      </button>
      <span className="text-slate-600">|</span>
      <button
        type="button"
        onClick={() => setLocale('en')}
        aria-pressed={locale === 'en'}
        className={`px-2 py-0.5 rounded-full transition-colors ${
          locale === 'en'
            ? 'bg-cyan-500 text-slate-950 shadow'
            : 'text-slate-300 hover:text-white'
        }`}
      >
        EN
      </button>
    </div>
  );
};

export default LanguageSwitcher;