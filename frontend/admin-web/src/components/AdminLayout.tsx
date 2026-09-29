import React from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  LayoutDashboard,
  Cpu,
  FolderTree,
  BadgePercent,
  ShieldCheck,
  ShoppingBag,
  Database,
  FileText,
  FileSpreadsheet,
  Bot,
  Users,
  LogOut,
  ExternalLink,
  KeyRound,
  ShieldAlert,
  BarChartHorizontal,
} from 'lucide-react';
import { useAuth, Role } from '../context/AuthContext';
import { ErrorBoundary } from './ErrorBoundary';
import { useTranslation, useLocaleSwitch } from '../context/I18nContext';

interface AdminLayoutProps {
  children: React.ReactNode;
}

interface NavItem {
  /** dot-path under ``i18n/en.json`` / ``i18n/vi.json`` used by the layout translator. */
  nameKey: string;
  path: string;
  icon: React.ComponentType<{ className?: string }>;
  allowedRoles: Role[];
}

// RBAC: each nav item is gated by allowedRoles. The SALES user sees
// only items they can read; SYSTEM_ADMIN sees everything.
const NAV_ITEMS: NavItem[] = [
  { nameKey: 'layout.navDashboard', path: '/dashboard', icon: LayoutDashboard,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navProducts', path: '/products', icon: Cpu,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navCategories', path: '/categories', icon: FolderTree,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navPricing', path: '/pricing', icon: BadgePercent,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navPolicyApproval', path: '/policies/queue', icon: ShieldAlert,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navOrders', path: '/orders', icon: ShoppingBag,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navKnowledge', path: '/knowledge', icon: Database,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navDocuments', path: '/documents', icon: FileText,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navIngestion', path: '/ingestion', icon: FileSpreadsheet,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navApprovalQueue', path: '/documents/queue', icon: ShieldAlert,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navAiSettings', path: '/ai-settings', icon: Bot,
    allowedRoles: ['SYSTEM_ADMIN'] },
  { nameKey: 'layout.navQuality', path: '/quality', icon: BarChartHorizontal,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { nameKey: 'layout.navUsers', path: '/users', icon: Users,
    allowedRoles: ['SYSTEM_ADMIN'] },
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

  const handleLogout = () => {
    logout();
    // AuthContext.logout also fires a redirect; this is a defensive fallback
    // in case the listener hasn't run yet.
    navigate('/login');
  };

  const isActive = (path: string) => location.pathname === path;

  const visibleNav = NAV_ITEMS.filter((item) => hasRole(...item.allowedRoles));

                                                                    
  // mirrors the canonical ``Role`` enum values from the backend.
  const ROLE_LABEL: Record<Role, string> = {
    SALES: 'SALES',
    PRODUCT_ADMIN: 'PRODUCT ADMIN',
    SALES_MANAGER: 'SALES MANAGER',
    SYSTEM_ADMIN: 'SUPERUSER',
  };
  const ROLE_COLOR: Record<Role, string> = {
    SALES: 'text-blue-400',
    PRODUCT_ADMIN: 'text-cyan-400',
    SALES_MANAGER: 'text-amber-400',
    SYSTEM_ADMIN: 'text-emerald-400',
  };

  return (
    <div className="min-h-screen flex bg-slate-950 text-slate-100 font-sans">
      {/* Sidebar */}
      <aside className="w-64 bg-slate-900 border-r border-slate-800 flex flex-col justify-between shrink-0">
        <div>
          {/* Brand Header */}
          <div className="h-16 px-6 border-b border-slate-800 flex items-center justify-between">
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

          {/* Nav Links */}
          <nav className="p-3 space-y-1">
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

        {/* Bottom User info & Logout */}
        <div className="p-4 border-t border-slate-800 space-y-3">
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
              {                                                                                                                                                                                                                                                                                                                  }
              <button
                onClick={toggleLocale}
                type="button"
                aria-label={t('common.languageSwitchAria')}
                title={t('common.languageSwitchAria')}
                className="px-2 py-1 rounded text-slate-300 hover:text-cyan-400 hover:bg-slate-800 transition-colors text-[10px] font-bold tracking-wider uppercase focus:outline-none focus:ring-1 focus:ring-cyan-500"
              >
                {locale === 'en' ? t('common.english') : t('common.vietnamese')}
              </button>
              <button
                onClick={() => navigate('/change-password')}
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

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        {                                                                                                                                                                                                                                                                                                                                     }
        <main className="flex-1 p-8 pt-6">
          <ErrorBoundary>{children}</ErrorBoundary>
        </main>
      </div>
    </div>
  );
};
