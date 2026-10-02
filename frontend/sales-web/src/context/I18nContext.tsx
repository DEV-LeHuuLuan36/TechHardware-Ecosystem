                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  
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
const DEFAULT_LOCALE: Locale = 'vi';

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
    setLocaleState((prev) => (prev === 'vi' ? 'en' : 'vi'));
  }, []);

  const t = useCallback(
    (key: string, fallbackOrParams?: string | Record<string, string | number>): string => {
      const params =
        typeof fallbackOrParams === 'object' && fallbackOrParams !== null
          ? fallbackOrParams
          : undefined;
      const fallback = typeof fallbackOrParams === 'string' ? fallbackOrParams : undefined;
      const dict = dictionaries[locale] ?? dictionaries[DEFAULT_LOCALE];
      let val = lookup(dict, key);
      if (typeof val !== 'string') {
        val = lookup(dictionaries[DEFAULT_LOCALE] as Record<string, unknown>, key);
      }
      if (typeof val !== 'string') {
        if (import.meta.env.DEV) {
          // eslint-disable-next-line no-console
          console.warn(`[i18n] missing key: ${key}`);
        }
        return fallback ?? key;
      }
      if (!params) return val;
      return val.replace(/\{\{(\w+)\}\}|\{(\w+)\}/g, (_: string, dbl: string, sgl: string) => {
        const name = dbl ?? sgl;
        return Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : '{{' + name + '}}';
      });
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

/**
 * useLocaleSwitch — small helper that exposes only `locale` + `setLocale`
 * for components that only need to toggle, e.g. the nav bar `VI | EN`
 * button.
 */
export function useLocaleSwitch(): Pick<I18nContextValue, 'locale' | 'setLocale' | 'toggleLocale'> {
  const { locale, setLocale, toggleLocale } = useTranslation();
  return { locale, setLocale, toggleLocale };
}