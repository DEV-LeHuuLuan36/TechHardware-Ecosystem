/**
 * UserMenu — header hamburger dropdown that consolidates the
 * user identity block (formerly an inline chip), the language switch,
 * and the sign-out action.
 *
 * The dropdown closes on outside click and on Escape; Escape also
 * returns focus to the trigger button. Menu items are reachable by
 * keyboard (Tab/Shift+Tab) and expose ARIA semantics for the popup.
 */
import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { LogOut, Menu, User } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { LanguageSwitcher } from './LanguageSwitcher';

export const UserMenu: React.FC = () => {
  const { t } = useTranslation();
  const { user, logout, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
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
            <button
              type="button"
              role="menuitem"
              onClick={handleLogout}
              className="w-full flex items-center gap-2 px-4 py-3 text-sm text-rose-300 hover:bg-rose-500/10 transition-colors text-left cursor-pointer focus:outline-none focus-visible:bg-rose-500/15"
            >
              <LogOut className="w-4 h-4" />
              <span>{t('header.logout')}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
};

export default UserMenu;
