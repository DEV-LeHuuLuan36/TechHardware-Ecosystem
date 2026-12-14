import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Cpu, Menu, Plus } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { UserMenu } from './UserMenu';

/**
 * Sales Copilot header — approved layout, Admin Web palette.
 *
 *   left   : logo glyph + "TechStore"
 *   center : "Trợ lý Sales" page title
 *   right  : "+ Cuộc trò chuyện mới" + user menu
 *
 * One ~68px row on --th-header with a --th-border hairline underneath.
 * Mirrors Admin's `bg-slate-900` + `border-b border-slate-800` sidebar
 * header. No gradient banner, no tab row — the function picker lives
 * inside the composer (see `pages/Assistant.tsx`).
 */
export const Header: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { isAuthenticated, logout } = useAuth();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const startNewChat = () => {
    // `/assistant?new=<nonce>` is not a mode, so the Assistant component
    // treats it as "clear the conversation" and remounts cleanly without
    // a full page reload.
    navigate(`/assistant?new=${Date.now()}`);
  };

  return (
    <header
      data-testid="app-header"
      className="shrink-0 bg-th-header border-b border-th-border"
    >
      <div className="max-w-[1040px] mx-auto px-4 sm:px-6">
        <div className="grid grid-cols-[1fr_auto_1fr] items-center h-[68px] gap-3">
          {/* ---- Left: brand ---- */}
          <Link
            to="/assistant"
            className="flex items-center gap-2.5 min-w-0 group justify-self-start"
          >
            <span className="w-9 h-9 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white shadow-md shadow-blue-500/20 shrink-0">
              <Cpu className="w-[18px] h-[18px]" />
            </span>
            <span className="text-lg font-bold tracking-tight text-th-text whitespace-nowrap hidden sm:inline">
              {t('common.brand')}
            </span>
          </Link>

          {/* ---- Center: page title ---- */}
          <h1 className="text-base sm:text-lg font-semibold text-th-text-strong text-center whitespace-nowrap col-start-2">
            {t('assistant.title')}
          </h1>

          {/* ---- Right: actions ---- */}
          <div className="flex items-center gap-2 justify-self-end">
            <button
              type="button"
              onClick={startNewChat}
              data-testid="new-chat-btn"
              className="inline-flex items-center gap-1.5 px-3 h-9 rounded-lg bg-th-surface-1 border border-th-border-strong text-th-text text-xs font-medium hover:bg-th-surface-2 transition-colors cursor-pointer whitespace-nowrap"
            >
              <Plus className="w-4 h-4 shrink-0" />
              <span className="hidden sm:inline">{t('header.newChat')}</span>
            </button>

            {/* Mobile collapse for the secondary nav links. Distinct
                label + icon so it is not announced as a second copy of
                the account menu button. */}
            <button
              type="button"
              onClick={() => setMobileMenuOpen((v) => !v)}
              aria-label={t('header.navMenuLabel', 'Menu điều hướng')}
              aria-expanded={mobileMenuOpen}
              data-testid="mobile-nav-toggle"
              className="md:hidden w-9 h-9 rounded-lg bg-th-surface-1 border border-th-border-strong text-th-text-muted hover:bg-th-surface-2 hover:text-th-text transition-colors cursor-pointer flex items-center justify-center"
            >
              <Menu className="w-4 h-4" />
            </button>

            <UserMenu />
          </div>
        </div>
      </div>

      {mobileMenuOpen && (
        <div className="md:hidden border-t border-th-border bg-th-header px-4 py-3 space-y-1">
          <Link
            to="/assistant"
            onClick={() => setMobileMenuOpen(false)}
            className="block py-2 text-th-text text-sm font-medium"
          >
            {t('header.navAssistant')}
          </Link>
          {isAuthenticated && (
            <button
              type="button"
              onClick={() => {
                logout();
                navigate('/login');
                setMobileMenuOpen(false);
              }}
              className="block py-2 text-th-danger-text text-sm font-medium text-left w-full cursor-pointer"
            >
              {t('header.logout')}
            </button>
          )}
        </div>
      )}
    </header>
  );
};

export default Header;