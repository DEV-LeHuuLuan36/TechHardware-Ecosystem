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
  LogOut,
  User,
  Sparkles,
  Megaphone,
  History as HistoryIcon,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { LanguageSwitcher } from './LanguageSwitcher';

interface HeaderProps {}

const ROLE_BADGE_CLS: Record<string, string> = {
  SALES: 'bg-blue-500/20 text-blue-300 border-blue-500/40',
  PRODUCT_ADMIN: 'bg-purple-500/20 text-purple-300 border-purple-500/40',
  SALES_MANAGER: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  SYSTEM_ADMIN: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
};

const RoleBadge: React.FC<{ role: string }> = ({ role }) => {
  const { t } = useTranslation();
  const cls = ROLE_BADGE_CLS[role] ?? 'bg-slate-500/20 text-slate-300 border-slate-500/40';
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border uppercase ${cls}`}>
      {t(`role.${role}`, role)}
    </span>
  );
};

export const Header: React.FC<HeaderProps> = () => {
  const { t } = useTranslation();
  const { user, logout, isAuthenticated } = useAuth();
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

  return (
    <header className="sticky top-0 z-40 bg-slate-900/95 backdrop-blur-md border-b border-slate-800 text-slate-100">
      {/* Top micro banner */}
      <div className="bg-slate-950 px-4 py-1.5 text-xs text-slate-400 border-b border-slate-800/80">
        <div className="max-w-7xl mx-auto flex items-center justify-between">
          <span className="flex items-center gap-1 text-emerald-400">
            <CheckCircle2 className="w-3.5 h-3.5" /> {t('header.bannerTop')}
          </span>
          <a
            href="http://127.0.0.1:5174"
            target="_blank"
            rel="noreferrer"
            className="text-cyan-400 hover:text-cyan-300 font-medium transition-colors"
          >
            {t('header.openAdmin')}
          </a>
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

          <nav className="hidden lg:flex items-center gap-6 text-sm font-medium text-slate-300">
            <Link
              to="/lookup"
              className={`flex items-center gap-1.5 hover:text-cyan-400 transition-colors ${isActive('/lookup') ? 'text-cyan-400 font-semibold' : ''}`}
            >
              <Package className="w-4 h-4" /> {t('header.navLookup')}
            </Link>
            <Link
              to="/quote"
              className={`flex items-center gap-1.5 hover:text-cyan-400 transition-colors ${isActive('/quote') ? 'text-cyan-400 font-semibold' : ''}`}
            >
              <FileText className="w-4 h-4" /> {t('header.navQuote')}
            </Link>
            <Link
              to="/content"
              className={`flex items-center gap-1.5 hover:text-cyan-400 transition-colors ${isActive('/content') ? 'text-cyan-400 font-semibold' : ''}`}
            >
              <Sparkles className="w-4 h-4" /> {t('header.navContent')}
            </Link>
            <Link
              to="/marketing"
              className={`flex items-center gap-1.5 hover:text-violet-400 transition-colors ${isActive('/marketing') ? 'text-violet-400 font-semibold' : ''}`}
            >
              <Megaphone className="w-4 h-4" /> {t('header.navMarketing')}
            </Link>
            <Link
              to="/history"
              className={`flex items-center gap-1.5 hover:text-emerald-400 transition-colors ${isActive('/history') ? 'text-emerald-400 font-semibold' : ''}`}
            >
              <HistoryIcon className="w-4 h-4" /> {t('header.navHistory')}
            </Link>
            <Link
              to="/assistant"
              className={`flex items-center gap-2 px-3 py-1.5 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 hover:from-blue-500 hover:to-cyan-500 text-white font-semibold ${isActive('/assistant') ? 'ring-2 ring-cyan-400' : ''}`}
            >
              <Bot className="w-4 h-4" /> {t('header.navAssistant')}
            </Link>
          </nav>

          <div className="flex items-center gap-3">
            <LanguageSwitcher />
            {isAuthenticated && user && (
              <div className="hidden lg:flex items-center gap-3 px-3 py-1.5 rounded-lg bg-slate-800/80 border border-slate-700">
                <div className="flex items-center gap-2">
                  <User className="w-4 h-4 text-slate-400" />
                  <span className="text-xs text-slate-200 font-medium max-w-[120px] truncate">
                    {user.full_name || user.username}
                  </span>
                  <RoleBadge role={user.role} />
                </div>
                <button
                  onClick={() => { logout(); navigate('/login'); }}
                  title={t('header.logoutTitle')}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition-colors cursor-pointer"
                >
                  <LogOut className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            <button
              onClick={() => navigate('/assistant')}
              type="button"
              className="lg:hidden flex items-center gap-2 px-3 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-cyan-600 text-white text-xs font-semibold shadow-md cursor-pointer"
            >
              <Bot className="w-3.5 h-3.5" />
              <span>{t('header.aiShort')}</span>
            </button>
            <button
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              className="lg:hidden p-2 rounded-lg bg-slate-800 text-slate-300 hover:text-white"
            >
              {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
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
        <div className="lg:hidden bg-slate-900 border-b border-slate-800 px-4 py-3 space-y-2">
          <Link to="/lookup" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-400 font-medium text-sm">
            {t('header.navLookup')} {t('footer.catAccessory').toLowerCase()}
          </Link>
          <Link to="/quote" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-400 font-medium text-sm">
            {t('header.navQuote')} {t('marketingStudio.contentType.quote_email').toLowerCase()}
          </Link>
          <Link to="/content" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-cyan-400 font-medium text-sm">
            {t('header.navContent')}
          </Link>
          <Link to="/marketing" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-slate-200 hover:text-violet-400 font-medium text-sm">
            {t('header.navMarketing')}
          </Link>
          <Link to="/assistant" onClick={() => setMobileMenuOpen(false)} className="block py-2 text-cyan-400 font-semibold text-sm">
            {t('header.navAssistant')}
          </Link>
          <div className="pt-2 border-t border-slate-800 flex items-center justify-between">
            <LanguageSwitcher />
            <div className="flex items-center gap-2">
              {isAuthenticated && (
                <button
                  onClick={() => { logout(); navigate('/login'); setMobileMenuOpen(false); }}
                  className="flex items-center gap-2 py-2 text-rose-400 text-sm font-medium"
                >
                  <LogOut className="w-4 h-4" /> {t('header.logout')}
                </button>
              )}
            </div>
          </div>
          <a href="http://127.0.0.1:5174" target="_blank" rel="noreferrer" className="block py-2 text-cyan-400 text-sm font-semibold">
            {t('header.openAdminDashboard')}
          </a>
        </div>
      )}
    </header>
  );
};