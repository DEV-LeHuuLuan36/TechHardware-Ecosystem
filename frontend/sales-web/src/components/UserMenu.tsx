                                                                                                                                                                                                                                                                                                                                                                                       
import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { LogOut, Menu, User, KeyRound, AlertCircle, CheckCircle2, Lock, X } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { LanguageSwitcher } from './LanguageSwitcher';
import { getErrorMessage } from '../services/api';

export const UserMenu: React.FC = () => {
  const { t } = useTranslation();
  const { user, logout, isAuthenticated, changePassword } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [showPwd, setShowPwd] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const menuId = useId();

  const closeMenu = useCallback((returnFocus = false) => {
    setOpen(false);
    if (returnFocus) {
      triggerRef.current?.focus();
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        menuRef.current &&
        !menuRef.current.contains(target) &&
        triggerRef.current &&
        !triggerRef.current.contains(target)
      ) {
        closeMenu();
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        closeMenu(true);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKey);
    };
  }, [open, closeMenu]);

  const handleLogout = () => {
    closeMenu();
    logout();
    navigate('/login');
  };

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={t('header.userMenuLabel')}
        className="p-2 rounded-lg bg-slate-800 text-slate-300 hover:text-white hover:bg-slate-700 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500/60"
      >
        <Menu className="w-5 h-5" />
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={t('header.userMenuLabel')}
          className="absolute right-0 top-full mt-2 w-64 z-50 bg-slate-900 border border-slate-800 rounded-xl shadow-2xl shadow-black/40 overflow-hidden"
        >
          {isAuthenticated && user && (
            <div className="px-4 py-3 border-b border-slate-800 flex items-center gap-2">
              <div className="w-8 h-8 rounded-full bg-slate-800 border border-slate-700 flex items-center justify-center text-slate-300 shrink-0">
                <User className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-slate-100 truncate">
                  {user.full_name || user.username}
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  {t(`role.${user.role}`, user.role)}
                </div>
              </div>
            </div>
          )}
          <div className="px-4 py-3 border-b border-slate-800">
            <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mb-2">
              {t('header.accountLanguage')}
            </div>
            <LanguageSwitcher />
          </div>
          {isAuthenticated && (
            <>
              <button
                type="button"
                role="menuitem"
                onClick={() => { setShowPwd(true); closeMenu(); }}
                className="w-full flex items-center gap-2 px-4 py-3 text-sm text-slate-200 hover:bg-slate-800/70 transition-colors text-left cursor-pointer focus:outline-none focus-visible:bg-slate-800"
              >
                <KeyRound className="w-4 h-4" />
                <span>{t('header.changePassword')}</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={handleLogout}
                className="w-full flex items-center gap-2 px-4 py-3 text-sm text-rose-300 hover:bg-rose-500/10 transition-colors text-left cursor-pointer focus:outline-none focus-visible:bg-rose-500/15"
              >
                <LogOut className="w-4 h-4" />
                <span>{t('header.logout')}</span>
              </button>
            </>
          )}
        </div>
      )}
      {showPwd && (
        <ChangePasswordDialog
          onClose={() => setShowPwd(false)}
          onSubmit={async (cur, next) => {
            await changePassword(cur, next);
          }}
          onAfterSuccess={() => {
            setShowPwd(false);
            logout();
            navigate('/login');
          }}
        />
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Change-password dialog — re-uses the same backend endpoint the
// admin-web key icon uses, so the same password rules apply.
// ---------------------------------------------------------------------------
const ChangePasswordDialog: React.FC<{
  onClose: () => void;
  onSubmit: (current: string, next: string) => Promise<void>;
  onAfterSuccess: () => void;
}> = ({ onClose, onSubmit, onAfterSuccess }) => {
  const { t } = useTranslation();
  const [current, setCurrent] = useState('');
  const [nextPwd, setNextPwd] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);
    if (nextPwd.length < 8) {
      setError(t('changePassword.errMinLength'));
      return;
    }
    if (nextPwd !== confirm) {
      setError(t('changePassword.errMismatch'));
      return;
    }
    if (current === nextPwd) {
      setError(t('changePassword.errSameAsCurrent'));
      return;
    }
    setBusy(true);
    try {
      await onSubmit(current, nextPwd);
      setSuccess(true);
      setTimeout(onAfterSuccess, 1500);
    } catch (err: any) {
      setError(getErrorMessage(err, t('changePassword.fallbackError')));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[100] bg-black/60 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={t('changePassword.title')}
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl"
      >
        <div className="flex items-start justify-between">
          <div>
            <h2 className="text-lg font-extrabold text-white flex items-center gap-2">
              <KeyRound className="w-5 h-5 text-cyan-400" />
              {t('changePassword.title')}
            </h2>
            <p className="text-xs text-slate-400 mt-1">{t('changePassword.subtitle')}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label={t('common.close')}
            className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {error && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        {success && (
          <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-xl flex items-center gap-2 text-xs text-emerald-400">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{t('changePassword.successTitle')}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">
            {t('changePassword.labelCurrent')}
          </label>
          <div className="relative">
            <input
              type="password"
              required
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              autoComplete="current-password"
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.currentPlaceholder')}
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">
            {t('changePassword.labelNew')}
          </label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={nextPwd}
              onChange={(e) => setNextPwd(e.target.value)}
              autoComplete="new-password"
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.newPlaceholder')}
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-slate-300 text-xs">
            {t('changePassword.labelConfirm')}
          </label>
          <div className="relative">
            <input
              type="password"
              required
              minLength={8}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              autoComplete="new-password"
              className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
              placeholder={t('changePassword.confirmPlaceholder')}
            />
            <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
          </div>
        </div>

        <button
          type="submit"
          disabled={busy || success}
          className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-xl shadow-lg shadow-blue-500/20 transition-all cursor-pointer text-xs"
        >
          {busy ? t('changePassword.submitting') : t('changePassword.submit')}
        </button>
      </form>
    </div>
  );
};

export default UserMenu;
