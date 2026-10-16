import React, { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  LayoutDashboard,
  Cpu,
  FolderTree,
  BadgePercent,
  Database,
  FileText,
  Bot,
  Users,
  LogOut,
  ExternalLink,
  KeyRound,
  ShieldCheck,
  BarChartHorizontal,
  Upload,
  History,
} from 'lucide-react';
import { useAuth, Role } from '../context/AuthContext';
import { ErrorBoundary } from './ErrorBoundary';
import { useTranslation, useLocaleSwitch } from '../context/I18nContext';
import { canViewPage } from '../permissions';
import { ChangePasswordDialog } from '../pages/ChangePassword';

interface AdminLayoutProps {
  children: React.ReactNode;
}

interface NavItem {
  /** dot-path under ``i18n/en.json`` / ``i18n/vi.json`` used by the layout translator. */
  nameKey: string;
  path: string;
  icon: React.ComponentType<{ className?: string }>;
  /** Page key used in the central RBAC matrix (permissions.ts). */
  page: string;
  /** Roles that see this entry even if the RBAC matrix hasn't been
   *  loaded yet. The actual gate is `canViewPage(user.role, page)`. */
  alwaysVisible?: boolean;
}

// RBAC: each nav item is gated by `canViewPage(user.role, page)` against
// the central permissions matrix. SALES users are excluded globally
// inside <ProtectedRoute /> and never reach this layout.
// A2 — Policy Approval page removed from navigation. Approval for
// DOCX sessions lives in the Hàng chờ duyệt entry.
const NAV_ITEMS: NavItem[] = [
  { nameKey: 'layout.navDashboard', path: '/dashboard', icon: LayoutDashboard, page: 'dashboard' },
  { nameKey: 'layout.navProducts', path: '/products', icon: Cpu, page: 'products' },
  { nameKey: 'layout.navCategories', path: '/categories', icon: FolderTree, page: 'categories' },
  { nameKey: 'layout.navPricing', path: '/pricing', icon: BadgePercent, page: 'pricing' },
  { nameKey: 'layout.navKnowledge', path: '/knowledge', icon: Database, page: 'knowledge' },
  { nameKey: 'layout.navDocuments', path: '/documents', icon: FileText, page: 'documents' },
  { nameKey: 'layout.navDocxSessions', path: '/docx-sessions', icon: Upload, page: 'docxSessions' },
  { nameKey: 'layout.navApprovalQueue', path: '/documents/queue', icon: ShieldCheck, page: 'documentsQueue' },
  { nameKey: 'layout.navAiSettings', path: '/ai-settings', icon: Bot, page: 'aiSettings' },
  { nameKey: 'layout.navQuality', path: '/quality', icon: BarChartHorizontal, page: 'quality' },
  { nameKey: 'layout.navHistoryAssistant', path: '/history-assistant', icon: History, page: 'historyAssistant' },
  { nameKey: 'layout.navUsers', path: '/users', icon: Users, page: 'users' },
];

// A4 — /compatibility removed entirely. The page was hand-curated
// Vietnamese content (charger wattage, watch band sizes, cable types,
// warranty types) that duplicated the rules already enforced by the
// copy and the live rule set, which is exactly what the master
// context called out as the reason to delete.

export const AdminLayout: React.FC<AdminLayoutProps> = ({ children }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const { user, logout, hasRole } = useAuth();
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocaleSwitch();
  const [showChangePwd, setShowChangePwd] = useState(false);

  const handleLogout = () => {
    logout();
    // AuthContext.logout also fires a redirect; this is a defensive fallback
    // in case the listener hasn't run yet.
    navigate('/login');
  };

  const isActive = (path: string) => location.pathname === path;

  const userRole = (user?.role ?? null) as Role | null;
  const visibleNav = NAV_ITEMS.filter((item) => canViewPage(userRole, item.page));

  // Role display names come from i18n (vi.json / en.json) so both portals
// agree on the canonical Vietnamese labels.
  const ROLE_LABEL: Record<Role, string> = {
    SALES: t('role.SALES'),
    PRODUCT_ADMIN: t('role.PRODUCT_ADMIN'),
    SALES_MANAGER: t('role.SALES_MANAGER'),
    SYSTEM_ADMIN: t('role.SYSTEM_ADMIN'),
  };
  const ROLE_COLOR: Record<Role, string> = {
    SALES: 'text-blue-400',
    PRODUCT_ADMIN: 'text-cyan-400',
    SALES_MANAGER: 'text-amber-400',
    SYSTEM_ADMIN: 'text-emerald-400',
  };

  return (
    <div className="min-h-screen h-screen flex bg-slate-950 text-slate-100 font-sans overflow-hidden">
      {/* Sidebar — pinned to viewport so the account footer always sits
          at the bottom regardless of how tall the content is. The nav
          list is the only scrollable region inside the sidebar. */}
      <aside className="w-64 bg-slate-900 border-r border-slate-800 flex flex-col shrink-0 h-full">
        <div className="flex-1 min-h-0 flex flex-col">
          {/* Brand Header */}
          <div className="h-16 px-6 border-b border-slate-800 flex items-center justify-between shrink-0">
            <Link to="/dashboard" className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white shadow-md shadow-blue-500/20">
                <Cpu className="w-5 h-5" />
              </div>
              <div>
                <span className="font-bold text-sm text-white tracking-tight">
                  {t('layout.brandTitle')}
                </span>
                <span className="block text-[10px] uppercase font-bold text-cyan-400 -mt-1">
                  {t('common.adminConsole')}
                </span>
              </div>
            </Link>
          </div>

          {/* Nav Links — scroll inside the sidebar, not the page */}
          <nav className="flex-1 min-h-0 overflow-y-auto p-3 space-y-1">
            {visibleNav.map((item) => {
              const Icon = item.icon;
              const active = isActive(item.path);

              return (
                <Link
                  key={item.path}
                  to={item.path}
                  className={`flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-xs font-semibold transition-all ${
                    active
                      ? 'bg-blue-600 text-white shadow-md shadow-blue-500/20'
                      : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800/60'
                  }`}
                >
                  <Icon className={`w-4 h-4 ${active ? 'text-white' : 'text-slate-400'}`} />
                  <span>{t(item.nameKey)}</span>
                </Link>
              );
            })}
          </nav>
        </div>

        {/* Bottom User info & Logout — always pinned to the bottom */}
        <div className="p-4 border-t border-slate-800 space-y-3 shrink-0 bg-slate-900">
          <a
            href="http://127.0.0.1:5173"
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-between px-3 py-2 rounded-lg bg-slate-800/80 hover:bg-slate-800 text-slate-300 hover:text-cyan-400 text-xs font-medium border border-slate-700/80 transition-colors"
          >
            <span>{t('layout.openSalesWeb')}</span>
            <ExternalLink className="w-3.5 h-3.5" />
          </a>

          <div className="flex items-center justify-between pt-1">
            <div className="flex items-center gap-2 min-w-0">
              <div className="w-7 h-7 rounded-full bg-cyan-500/20 border border-cyan-500/40 flex items-center justify-center text-cyan-400 font-bold text-xs shrink-0">
                {user?.username?.[0]?.toUpperCase() ?? '?'}
              </div>
              <div className="min-w-0">
                <div className="text-xs font-bold text-white leading-none truncate">
                  {user?.username ?? '...'}
                </div>
                {user && (
                  <span className={`text-[10px] font-semibold ${ROLE_COLOR[user.role]}`}>
                    {ROLE_LABEL[user.role]}
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={toggleLocale}
                type="button"
                aria-label={
                  locale === 'en'
                    ? t('common.languageSwitchAriaToVi')
                    : t('common.languageSwitchAriaToEn')
                }
                title={
                  locale === 'en'
                    ? t('common.languageSwitchAriaToVi')
                    : t('common.languageSwitchAriaToEn')
                }
                className="p-1.5 rounded text-slate-400 hover:text-cyan-400 hover:bg-slate-800 transition-colors text-[11px] font-bold tracking-wider focus:outline-none focus:ring-1 focus:ring-cyan-500"
              >
                {locale === 'en' ? 'EN' : 'VI'}
              </button>
              <button
                onClick={() => setShowChangePwd(true)}
                type="button"
                aria-label={t('layout.changePassword')}
                title={t('layout.changePasswordTitle')}
                className="p-1.5 rounded text-slate-400 hover:text-cyan-400 hover:bg-slate-800 transition-colors"
              >
                <KeyRound className="w-4 h-4" />
              </button>
              <button
                onClick={handleLogout}
                type="button"
                aria-label={t('layout.logout')}
                title={t('layout.logoutTitle')}
                className="p-1.5 rounded text-slate-400 hover:text-rose-400 hover:bg-slate-800 transition-colors"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content Area — only this column scrolls */}
      <div className="flex-1 flex flex-col min-w-0 h-full overflow-y-auto">
        <main className="flex-1 p-8 pt-6">
          <ErrorBoundary>{children}</ErrorBoundary>
        </main>
      </div>

      {showChangePwd && (
        <ChangePasswordDialog onClose={() => setShowChangePwd(false)} />
      )}
    </div>
  );
};
