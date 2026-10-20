import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { LogOut, User, KeyRound, AlertCircle, CheckCircle2, Lock } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { LanguageSwitcher } from './LanguageSwitcher';
import { ModalShell } from './ModalShell';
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
      {/* Avatar-style trigger — the approved design uses a circular
          glyph rather than the old hamburger square. */}
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={t('header.userMenuLabel')}
        data-testid="user-menu-trigger"
        className="w-9 h-9 rounded-lg bg-th-surface-1 border border-th-border-strong text-th-text-muted hover:bg-th-surface-2 hover:text-th-text transition-colors cursor-pointer flex items-center justify-center shrink-0"
      >
        <User className="w-4 h-4" />
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={t('header.userMenuLabel')}
          className="absolute right-0 top-full mt-2 w-64 z-50 bg-th-surface-1 border border-th-border-strong rounded-xl shadow-2xl shadow-black/50 overflow-hidden animate-pop-in"
        >
          {isAuthenticated && user && (
            <div className="px-4 py-3 border-b border-th-border flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-full bg-th-surface-2 border border-th-border-strong flex items-center justify-center text-th-text shrink-0">
                <User className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-th-text truncate">
                  {user.full_name || user.username}
                </div>
                <div className="text-[11px] text-th-text-muted truncate">
                  {t(`role.${user.role}`, user.role)}
                </div>
              </div>
            </div>
          )}
          <div className="px-4 py-3 border-b border-th-border">
            <div className="text-[10px] uppercase tracking-wider text-th-text-faint font-semibold mb-2">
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
                className="w-full flex items-center gap-2 px-4 py-3 text-sm text-th-text hover:bg-th-surface-2 transition-colors text-left cursor-pointer"
              >
                <KeyRound className="w-4 h-4" />
                <span>{t('header.changePassword')}</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={handleLogout}
                className="w-full flex items-center gap-2 px-4 py-3 text-sm text-th-danger-text hover:bg-th-danger/10 transition-colors text-left cursor-pointer"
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
    <ModalShell
      title={t('changePassword.title')}
      subtitle={t('changePassword.subtitle')}
      onClose={onClose}
      dismissable={!busy}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div className="p-3 bg-th-danger/10 border border-th-danger/30 rounded-lg flex items-center gap-2 text-xs text-th-danger-text">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        {success && (
          <div className="p-3 bg-th-success/10 border border-th-success/30 rounded-lg flex items-center gap-2 text-xs text-emerald-300">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{t('changePassword.successTitle')}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label className="font-semibold text-th-text-muted text-xs">
            {t('changePassword.labelCurrent')}
          </label>
          <div className="relative">
            <input
              type="password"
              required
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              autoComplete="current-password"
              className="w-full pl-9 pr-3 py-2.5 bg-th-surface-1 border border-th-border-strong rounded-lg text-th-text placeholder-th-text-faint focus:outline-none focus:border-th-primary text-xs"
              placeholder={t('changePassword.currentPlaceholder')}
            />
            <Lock className="w-4 h-4 text-th-text-muted absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-th-text-muted text-xs">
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
              className="w-full pl-9 pr-3 py-2.5 bg-th-surface-1 border border-th-border-strong rounded-lg text-th-text placeholder-th-text-faint focus:outline-none focus:border-th-primary text-xs"
              placeholder={t('changePassword.newPlaceholder')}
            />
            <Lock className="w-4 h-4 text-th-text-muted absolute left-3 top-3" />
          </div>
        </div>

        <div className="space-y-1.5">
          <label className="font-semibold text-th-text-muted text-xs">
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
              className="w-full pl-9 pr-3 py-2.5 bg-th-surface-1 border border-th-border-strong rounded-lg text-th-text placeholder-th-text-faint focus:outline-none focus:border-th-primary text-xs"
              placeholder={t('changePassword.confirmPlaceholder')}
            />
            <Lock className="w-4 h-4 text-th-text-muted absolute left-3 top-3" />
          </div>
        </div>

        <button
          type="submit"
          disabled={busy || success}
          className="w-full py-2.5 bg-th-primary hover:bg-th-primary-hover disabled:opacity-40 text-white font-bold rounded-lg transition-all cursor-pointer text-xs disabled:cursor-not-allowed"
        >
          {busy ? t('changePassword.submitting') : t('changePassword.submit')}
        </button>
      </form>
    </ModalShell>
  );
};

export default UserMenu;