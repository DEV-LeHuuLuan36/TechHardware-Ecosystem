import React, { useEffect, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Cpu, Lock, User, AlertCircle, Eye, EyeOff } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { getErrorMessage, normalizeUsername } from '../services/api';

export const Login: React.FC = () => {
  const { login, isAuthenticated, logout, rememberMe, setRememberMe, rememberedUsername } = useAuth();
  const { t } = useTranslation();
  const location = useLocation();
  const fromPath = (location.state as any)?.from?.pathname ?? '/dashboard';
  const noticeFlag = (location.state as any)?.notice as string | undefined;

  const [username, setUsername] = useState(rememberedUsername || '');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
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
      await login(normalizeUsername(username), password, rememberMe);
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
                onBlur={() => setUsername((u) => normalizeUsername(u))}
                className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder={t('login.usernamePlaceholder')}
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
              />
              <User className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="font-semibold text-slate-300">{t('login.password')}</label>
            <div className="relative">
              <input
                type={showPassword ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full pl-9 pr-10 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder={t('login.passwordPlaceholder')}
                autoComplete="current-password"
              />
              <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3 pointer-events-none" />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? t('login.hidePassword') : t('login.showPassword')}
                aria-pressed={showPassword}
                title={showPassword ? t('login.hidePassword') : t('login.showPassword')}
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1.5 rounded-md text-slate-400 hover:text-slate-200 hover:bg-slate-800/70 focus:outline-none focus:ring-1 focus:ring-blue-500"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <label className="flex items-center gap-2 select-none cursor-pointer text-slate-300">
            <input
              type="checkbox"
              checked={rememberMe}
              onChange={(e) => setRememberMe(e.target.checked)}
              className="w-4 h-4 rounded border-slate-600 bg-slate-950 text-blue-500 focus:ring-blue-500 focus:ring-offset-0 focus:ring-offset-slate-900"
            />
            <span className="text-xs">{t('login.rememberMe')}</span>
          </label>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-xl shadow-lg shadow-blue-500/20 transition-all cursor-pointer"
          >
            {loading ? t('login.submitting') : t('login.submit')}
          </button>
        </form>
      </div>
    </div>
  );
};