import React, { useEffect, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Cpu, Lock, User, AlertCircle, CheckCircle2 } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { getErrorMessage } from '../services/api';

export const Login: React.FC = () => {
  const { login, isAuthenticated, logout } = useAuth();
  const { t } = useTranslation();
  const location = useLocation();
  const fromPath = (location.state as any)?.from?.pathname ?? '/dashboard';
  const noticeFlag = (location.state as any)?.notice as string | undefined;

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [salesNotice, setSalesNotice] = useState<boolean>(noticeFlag === 'useSalesPortal');

  // If already authenticated, bounce away from /login immediately.
  useEffect(() => {
    if (isAuthenticated) {
      // Use a navigate-replacement effect via React Router. We use Navigate
      // below for the initial render; this effect handles updates.
    }
  }, [isAuthenticated]);

  if (isAuthenticated) {
    return <Navigate to={fromPath} replace />;
  }

  const SALES_PORTAL_URL =
    (import.meta.env.VITE_SALES_PORTAL_URL as string | undefined) || 'http://127.0.0.1:5173';

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setSalesNotice(false);

    try {
      await login(username, password);
    } catch (err: any) {
      console.error('Login error:', err);
      const code = err?.code || err?.response?.data?.error?.code;
      if (code === 'USE_SALES_PORTAL') {
        // Clear any stale credentials so a refresh lands clean.
        logout();
        setSalesNotice(true);
      } else {
        setError(getErrorMessage(err, t('login.fallbackError')));
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-8 space-y-6">
        {/* Brand */}
        <div className="text-center space-y-2">
          <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white mx-auto shadow-lg shadow-blue-500/20">
            <Cpu className="w-7 h-7" />
          </div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">{t('login.title')}</h1>
          <p className="text-xs text-slate-400">{t('login.subtitle')}</p>
        </div>

        {error && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {salesNotice && (
          <div className="p-4 bg-blue-500/10 border border-blue-500/30 rounded-xl space-y-3">
            <div className="flex items-center gap-2 text-xs text-blue-300 font-semibold">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{t('errors.salesUseSalesPortalTitle')}</span>
            </div>
            <p className="text-xs text-slate-300">{t('errors.salesUseSalesPortalBody')}</p>
            <a
              href={SALES_PORTAL_URL}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-2 px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold transition-colors"
            >
              {t('errors.openSalesPortal')}
            </a>
          </div>
        )}

        <form onSubmit={handleLogin} className="space-y-4 text-xs">
          <div className="space-y-1.5">
            <label className="font-semibold text-slate-300">{t('login.username')}</label>
            <div className="relative">
              <input
                type="text"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder={t('login.usernamePlaceholder')}
                autoComplete="username"
              />
              <User className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="font-semibold text-slate-300">{t('login.password')}</label>
            <div className="relative">
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder={t('login.passwordPlaceholder')}
                autoComplete="current-password"
              />
              <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
            </div>
          </div>

          {                                                                                                                                                                                   }
          {import.meta.env.VITE_ENV !== 'prod' && (
            <div className="p-3 bg-blue-950/40 border border-blue-800/40 rounded-xl text-[11px] text-blue-300 space-y-1.5">
              <div className="font-bold flex items-center gap-1 text-cyan-400">
                <CheckCircle2 className="w-3.5 h-3.5" /> {t('login.demoTitle')}
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-1 font-mono">
                <div>
                  <span className="text-slate-400">{t('login.demoSalesRole')}:</span>{' '}
                  <code className="text-white">{t('login.demoSalesCode')}</code>
                </div>
                <div>
                  <span className="text-slate-400">{t('login.demoProductAdminRole')}:</span>{' '}
                  <code className="text-white">{t('login.demoProductAdminCode')}</code>
                </div>
                <div>
                  <span className="text-slate-400">{t('login.demoManagerRole')}:</span>{' '}
                  <code className="text-white">{t('login.demoManagerCode')}</code>
                </div>
                <div>
                  <span className="text-slate-400">{t('login.demoSysAdminRole')}:</span>{' '}
                  <code className="text-white">{t('login.demoSysAdminCode')}</code>
                </div>
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-xl shadow-lg shadow-blue-500/20 transition-all cursor-pointer"
          >
            {loading ? t('login.submitting') : t('login.submit')}
          </button>
        </form>

        <div className="text-center pt-2 border-t border-slate-800 text-slate-500 text-[11px]">
          {t('login.footerTag')}
        </div>
      </div>
    </div>
  );
};
