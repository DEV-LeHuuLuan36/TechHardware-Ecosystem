import React, { useState } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import {
  Smartphone,
  Menu,
  X,
  CheckCircle2,
  Bot,
  Sparkles,
  Megaphone,
  History as HistoryIcon,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { UserMenu } from './UserMenu';

interface HeaderProps {}

export const Header: React.FC<HeaderProps> = () => {
  const { t } = useTranslation();
  const { isAuthenticated, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const isActive = (path: string) => location.pathname === path;

  // Only four tabs on the Sales Portal nav bar (T43-S0 §1):
  //   Content Studio, Marketing, History, AI Assistant.
  // Lookup and Quote pages were removed; the AI Assistant button
  // keeps its gradient accent so it stands out.
  const navItemBase =
    'flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500/60';
  const navItemIdle = 'text-slate-300 hover:text-cyan-300 hover:bg-slate-800/70';
  const navItemActive = 'text-cyan-300 bg-slate-800/70';

  return (
    <header className="sticky top-0 z-40 bg-slate-900/95 backdrop-blur-md border-b border-slate-800 text-slate-100">
      {/* Top micro banner — strips the Admin Portal link per H3.3. */}
      <div className="bg-slate-950 px-4 py-1.5 text-xs text-slate-400 border-b border-slate-800/80">
        <div className="max-w-7xl mx-auto flex items-center justify-start">
          <span className="flex items-center gap-1 text-emerald-400">
            <CheckCircle2 className="w-3.5 h-3.5" /> {t('header.bannerTop')}
          </span>
        </div>
      </div>

      {/* Main Navbar */}
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center h-16 gap-2 sm:gap-4">
          <Link to="/assistant" className="flex items-center gap-2.5 group shrink-0 min-w-0">
            <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center shadow-lg shadow-blue-500/20 group-hover:scale-105 transition-transform">
              <Smartphone className="w-6 h-6 text-white" />
            </div>
            <div className="hidden sm:block min-w-0">
              <span className="text-xl font-bold tracking-tight text-white flex items-center gap-1 whitespace-nowrap">
                {t('common.brand').slice(0, 4)}<span className="text-cyan-400">{t('common.brand').slice(4)}</span>
              </span>
              <span className="block text-[10px] uppercase tracking-wider text-slate-400 font-semibold -mt-1 whitespace-nowrap truncate">
                {t('footer.catPhone')} · {t('footer.catAccessory')}
              </span>
            </div>
          </Link>

          <nav className="hidden lg:flex flex-1 items-stretch justify-between gap-2 text-sm min-w-0">
            <Link
              to="/content"
              className={`${navItemBase} flex-1 flex items-center justify-center min-w-0 ${isActive('/content') ? navItemActive : navItemIdle}`}
            >
              <Sparkles className="w-4 h-4 shrink-0" />
              <span className="truncate">{t('header.navContent')}</span>
            </Link>
            <Link
              to="/marketing"
              className={`${navItemBase} flex-1 flex items-center justify-center min-w-0 ${isActive('/marketing') ? 'text-violet-300 bg-slate-800/70' : 'text-slate-300 hover:text-violet-300 hover:bg-slate-800/70'}`}
            >
              <Megaphone className="w-4 h-4 shrink-0" />
              <span className="truncate">{t('header.navMarketing')}</span>
            </Link>
            <Link
              to="/history"
              className={`${navItemBase} flex-1 flex items-center justify-center min-w-0 ${isActive('/history') ? 'text-emerald-300 bg-slate-800/70' : 'text-slate-300 hover:text-emerald-300 hover:bg-slate-800/70'}`}
            >
              <HistoryIcon className="w-4 h-4 shrink-0" />
              <span className="truncate">{t('header.navHistory')}</span>
            </Link>
            <Link
              to="/assistant"
              className={`${navItemBase} flex-1 min-w-0 flex items-center justify-center bg-gradient-to-r from-blue-600 to-cyan-600 text-white shadow-md shadow-blue-500/20 hover:from-blue-500 hover:to-cyan-500 ${
                isActive('/assistant') ? 'ring-2 ring-cyan-400' : ''
              }`}
            >
              <Bot className="w-4 h-4 shrink-0" />
              <span className="truncate">{t('header.navAssistant')}</span>
            </Link>
          </nav>

          <div className="flex items-center gap-2 ml-auto shrink-0">
            <button
              onClick={() => navigate('/assistant')}
              type="button"
              className="lg:hidden flex items-center gap-2 px-3 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 text-white text-xs font-semibold shadow-md cursor-pointer"
            >
              <Bot className="w-3.5 h-3.5" />
              <span>{t('header.aiShort')}</span>
            </button>
            {/* Mobile-only collapse toggle for nav links. The hamburger
                that opens the user menu (☰) is always visible. */}
            <button
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              type="button"
              aria-label={t('header.userMenuLabel')}
              className="lg:hidden p-2 rounded-lg bg-slate-800 text-slate-300 hover:text-white hover:bg-slate-700 transition-colors cursor-pointer"
            >
              {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
            <div className="hidden lg:block">
              <UserMenu />
            </div>
          </div>
        </div>
      </div>

      {mobileMenuOpen && (
        <div className="lg:hidden bg-slate-900 border-b border-slate-800 px-4 py-3 space-y-1">
          <Link to="/content" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-300 font-medium text-sm whitespace-nowrap">
            {t('header.navContent')}
          </Link>
          <Link to="/marketing" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-violet-300 font-medium text-sm whitespace-nowrap">
            {t('header.navMarketing')}
          </Link>
          <Link to="/history" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-emerald-300 font-medium text-sm whitespace-nowrap">
            {t('header.navHistory')}
          </Link>
          <Link to="/assistant" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-cyan-300 font-semibold text-sm whitespace-nowrap">
            {t('header.navAssistant')}
          </Link>
          {isAuthenticated && (
            <button
              type="button"
              onClick={() => { logout(); navigate('/login'); setMobileMenuOpen(false); }}
              className="block py-2 text-rose-400 text-sm font-medium whitespace-nowrap"
            >
              {t('header.logout')}
            </button>
          )}
        </div>
      )}
    </header>
  );
};
