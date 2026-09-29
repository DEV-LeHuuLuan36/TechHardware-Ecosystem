/**
 * Lightweight i18n provider + useTranslation hook for the admin-web
 * frontend.
 *
 * Same shape as `frontend/sales-web/src/context/I18nContext.tsx` so the
 * two apps feel consistent, but with two intentional differences for
 * the Admin Portal per MASTER_CONTEXT_admin_portal_ui_fix_v1.md §A6:
 *
 *   * Default locale is `en` (the operator-facing copy is English).
 *   * Storage key is the same `TH_LOCALE` as Sales Portal so a Sales
 *     user who later opens Admin sees their last selection honoured.
 *
 * No third-party dependency: a 50-line Context + dot-notation lookup is
 * enough for the ~400 keys this app actually uses. The dictionary
 * files live in `src/i18n/` and are imported eagerly.
 */
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  ReactNode,
} from 'react';
import vi from '../i18n/vi.json';
import en from '../i18n/en.json';

export type Locale = 'vi' | 'en';

const STORAGE_KEY = 'TH_LOCALE';
const DEFAULT_LOCALE: Locale = 'en';

const dictionaries: Record<Locale, Record<string, unknown>> = {
  vi: vi as Record<string, unknown>,
  en: en as Record<string, unknown>,
};

/** Returns nested value at a dot-separated key, or undefined. */
function lookup(obj: Record<string, unknown>, key: string): unknown {
  const parts = key.split('.');
  let cur: unknown = obj;
  for (const p of parts) {
    if (cur && typeof cur === 'object' && p in (cur as Record<string, unknown>)) {
      cur = (cur as Record<string, unknown>)[p];
    } else {
      return undefined;
    }
  }
  return cur;
}

export interface I18nContextValue {
  locale: Locale;
  setLocale: (l: Locale) => void;
  toggleLocale: () => void;
  t: (key: string, paramsOrFallback?: string | Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nContextValue | null>(null);

function readInitialLocale(): Locale {
  if (typeof window === 'undefined') return DEFAULT_LOCALE;
  const stored = window.localStorage.getItem(STORAGE_KEY);
  if (stored === 'vi' || stored === 'en') return stored;
  return DEFAULT_LOCALE;
}

export const I18nProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [locale, setLocaleState] = useState<Locale>(readInitialLocale);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, locale);
    } catch {
      // Storage may be disabled — fail silently.
    }
    document.documentElement.lang = locale;
  }, [locale]);

  const setLocale = useCallback((l: Locale) => {
    setLocaleState(l);
  }, []);

  const toggleLocale = useCallback(() => {
    setLocaleState((prev) => (prev === 'en' ? 'vi' : 'en'));
  }, []);

  const t = useCallback(
    (key: string, fallbackOrParams?: string | Record<string, string | number>): string => {
      const params = typeof fallbackOrParams === 'object' && fallbackOrParams !== null ? fallbackOrParams : undefined;
      const fallback = typeof fallbackOrParams === 'string' ? fallbackOrParams : undefined;
      const dict = dictionaries[locale] ?? dictionaries[DEFAULT_LOCALE];
      let val = lookup(dict, key);
      if (typeof val !== 'string') {
        val = lookup(dictionaries[DEFAULT_LOCALE] as Record<string, unknown>, key);
      }
      if (typeof val !== 'string') return fallback ?? key;
      if (!params) return val;
      return val.replace(/\\{(\\w+)\\}/g, (_: string, name: string) =>
        Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : '{' + name + '}'
      );
    },
    [locale]
  );

  const value = useMemo<I18nContextValue>(
    () => ({ locale, setLocale, toggleLocale, t }),
    [locale, setLocale, toggleLocale, t]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
};

export function useTranslation(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) {
    throw new Error('useTranslation must be used inside <I18nProvider>');
  }
  return ctx;
}

export function useLocaleSwitch(): Pick<I18nContextValue, 'locale' | 'setLocale' | 'toggleLocale'> {
  const { locale, setLocale, toggleLocale } = useTranslation();
  return { locale, setLocale, toggleLocale };
}
