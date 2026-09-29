import React, { useState } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import {
  Smartphone,
  Search,
  Menu,
  X,
  CheckCircle2,
  Bot,
  FileText,
  Package,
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
  const [searchTerm, setSearchTerm] = useState('');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (searchTerm.trim()) {
      navigate(`/lookup?q=${encodeURIComponent(searchTerm.trim())}`);
      setMobileMenuOpen(false);
    }
  };

  const isActive = (path: string) => location.pathname === path;

  // Single source of truth for the navigation items.
  // Hover/focus uses the same surface tone as the page (slate-700/40)
  // and the active item gets a consistent cyan accent.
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
        <div className="flex items-center justify-between h-16 gap-4">
          <Link to="/assistant" className="flex items-center gap-2.5 group">
            <div className="w-10 h-10 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center shadow-lg shadow-blue-500/20 group-hover:scale-105 transition-transform">
              <Smartphone className="w-6 h-6 text-white" />
            </div>
            <div>
              <span className="text-xl font-bold tracking-tight text-white flex items-center gap-1">
                {t('common.brand').slice(0, 4)}<span className="text-cyan-400">{t('common.brand').slice(4)}</span>
              </span>
              <span className="block text-[10px] uppercase tracking-wider text-slate-400 font-semibold -mt-1">
                {t('footer.catPhone')} · {t('footer.catLaptop')} · {t('footer.catAccessory')}
              </span>
            </div>
          </Link>

          <form onSubmit={handleSearch} className="hidden md:flex flex-1 max-w-md mx-4">
            <div className="relative w-full">
              <input
                type="text"
                placeholder={t('header.searchPlaceholder')}
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="w-full pl-10 pr-4 py-2 bg-slate-800/90 border border-slate-700 rounded-lg text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
              />
              <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-3" />
            </div>
          </form>

          <nav className="hidden lg:flex items-center gap-1 text-sm">
            <Link
              to="/lookup"
              className={`${navItemBase} ${isActive('/lookup') ? navItemActive : navItemIdle}`}
            >
              <Package className="w-4 h-4" /> {t('header.navLookup')}
            </Link>
            <Link
              to="/quote"
              className={`${navItemBase} ${isActive('/quote') ? navItemActive : navItemIdle}`}
            >
              <FileText className="w-4 h-4" /> {t('header.navQuote')}
            </Link>
            <Link
              to="/content"
              className={`${navItemBase} ${isActive('/content') ? navItemActive : navItemIdle}`}
            >
              <Sparkles className="w-4 h-4" /> {t('header.navContent')}
            </Link>
            <Link
              to="/marketing"
              className={`${navItemBase} ${isActive('/marketing') ? 'text-violet-300 bg-slate-800/70' : 'text-slate-300 hover:text-violet-300 hover:bg-slate-800/70'}`}
            >
              <Megaphone className="w-4 h-4" /> {t('header.navMarketing')}
            </Link>
            <Link
              to="/history"
              className={`${navItemBase} ${isActive('/history') ? 'text-emerald-300 bg-slate-800/70' : 'text-slate-300 hover:text-emerald-300 hover:bg-slate-800/70'}`}
            >
              <HistoryIcon className="w-4 h-4" /> {t('header.navHistory')}
            </Link>
            <Link
              to="/assistant"
              className={`${navItemBase} bg-gradient-to-r from-blue-600 to-cyan-600 text-white shadow-md shadow-blue-500/20 hover:from-blue-500 hover:to-cyan-500 ${
                isActive('/assistant') ? 'ring-2 ring-cyan-400' : ''
              }`}
            >
              <Bot className="w-4 h-4" /> {t('header.navAssistant')}
            </Link>
          </nav>

          <div className="flex items-center gap-2">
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
            {                                                                                                                                                                                                                                                                                    }
            <div className="hidden lg:block">
              <UserMenu />
            </div>
          </div>
        </div>

        <div className="md:hidden pb-3 pt-1">
          <form onSubmit={handleSearch} className="w-full">
            <div className="relative w-full">
              <input
                type="text"
                placeholder={t('header.searchMobilePlaceholder')}
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="w-full pl-9 pr-4 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-xs text-slate-100 placeholder-slate-400 focus:outline-none"
              />
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
            </div>
          </form>
        </div>
      </div>

      {mobileMenuOpen && (
        <div className="lg:hidden bg-slate-900 border-b border-slate-800 px-4 py-3 space-y-1">
          <Link to="/lookup" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-300 font-medium text-sm whitespace-nowrap">
            {t('header.navLookup')}
          </Link>
          <Link to="/quote" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-300 font-medium text-sm whitespace-nowrap">
            {t('header.navQuote')}
          </Link>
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
