/** Language switch button used in both sales-web and admin-web nav bars. */

import React from 'react';
import { useLocaleSwitch } from '../context/I18nContext';

export const LanguageSwitcher: React.FC<{ className?: string }> = ({ className }) => {
  const { locale, setLocale } = useLocaleSwitch();
  return (
    <div
      className={`inline-flex items-center gap-1 rounded-full border border-th-border-strong bg-th-bg px-1 py-0.5 text-[10px] font-bold ${
        className ?? ''
      }`}
      role="group"
      aria-label="Language switch"
    >
      <button
        type="button"
        onClick={() => setLocale('vi')}
        aria-pressed={locale === 'vi'}
        className={`px-2 py-0.5 rounded-full transition-colors cursor-pointer ${
          locale === 'vi'
            ? 'bg-th-primary text-white'
            : 'text-th-text-muted hover:text-th-text'
        }`}
      >
        VI
      </button>
      <span className="text-th-text-faint">|</span>
      <button
        type="button"
        onClick={() => setLocale('en')}
        aria-pressed={locale === 'en'}
        className={`px-2 py-0.5 rounded-full transition-colors cursor-pointer ${
          locale === 'en'
            ? 'bg-th-primary text-white'
            : 'text-th-text-muted hover:text-th-text'
        }`}
      >
        EN
      </button>
    </div>
  );
};

export default LanguageSwitcher;