import React from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  LayoutDashboard,
  Cpu,
  FolderTree,
  Wrench,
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

interface AdminLayoutProps {
  children: React.ReactNode;
}

interface NavItem {
  name: string;
  path: string;
  icon: React.ComponentType<{ className?: string }>;
  allowedRoles: Role[];
}

// T1.1 RBAC: each nav item is gated by allowedRoles. The SALES user sees
// only items they can read; SYSTEM_ADMIN sees everything.
const NAV_ITEMS: NavItem[] = [
  { name: 'Dashboard', path: '/dashboard', icon: LayoutDashboard,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Products Catalog', path: '/products', icon: Cpu,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Categories', path: '/categories', icon: FolderTree,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Specs & Compatibility', path: '/compatibility', icon: Wrench,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Pricing & Discounts', path: '/pricing', icon: BadgePercent,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { name: 'Policy Approval', path: '/policies/queue', icon: ShieldAlert,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Customer Orders', path: '/orders', icon: ShoppingBag,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Knowledge Base', path: '/knowledge', icon: Database,
    allowedRoles: ['SALES', 'PRODUCT_ADMIN', 'SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Documents & Parser', path: '/documents', icon: FileText,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { name: 'Ingestion (Excel/PDF/IMG)', path: '/ingestion', icon: FileSpreadsheet,
    allowedRoles: ['PRODUCT_ADMIN', 'SYSTEM_ADMIN'] },
  { name: 'Approval Queue', path: '/documents/queue', icon: ShieldAlert,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'AI / LLM Settings', path: '/ai-settings', icon: Bot,
    allowedRoles: ['SYSTEM_ADMIN'] },
  { name: 'Quality Dashboard', path: '/quality', icon: BarChartHorizontal,
    allowedRoles: ['SALES_MANAGER', 'SYSTEM_ADMIN'] },
  { name: 'Users & RBAC', path: '/users', icon: Users,
    allowedRoles: ['SYSTEM_ADMIN'] },
];

const ROLE_BADGE: Record<Role, { label: string; className: string }> = {
  SALES: { label: 'Sales', className: 'text-blue-400' },
  PRODUCT_ADMIN: { label: 'Product Admin', className: 'text-cyan-400' },
  SALES_MANAGER: { label: 'Sales Manager', className: 'text-amber-400' },
  SYSTEM_ADMIN: { label: 'Superuser', className: 'text-emerald-400' },
};

export const AdminLayout: React.FC<AdminLayoutProps> = ({ children }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const { user, logout, hasRole } = useAuth();

  const handleLogout = () => {
    logout();
    // AuthContext.logout also fires a redirect; this is a defensive fallback
    // in case the listener hasn't run yet.
    navigate('/login');
  };

  const isActive = (path: string) => location.pathname === path;

  const visibleNav = NAV_ITEMS.filter((item) => hasRole(...item.allowedRoles));

  const roleBadge = user ? ROLE_BADGE[user.role] : null;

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
                <span className="font-bold text-sm text-white tracking-tight">TechHardware</span>
                <span className="block text-[10px] uppercase font-bold text-cyan-400 -mt-1">ADMIN CONSOLE</span>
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
                  <span>{item.name}</span>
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
            <span>Open Sales Web</span>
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
                {roleBadge && (
                  <span className={`text-[10px] font-semibold ${roleBadge.className}`}>
                    {roleBadge.label.toUpperCase()}
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={() => navigate('/change-password')}
                type="button"
                className="p-1.5 rounded text-slate-400 hover:text-cyan-400 hover:bg-slate-800 transition-colors"
                title="Đổi mật khẩu"
              >
                <KeyRound className="w-4 h-4" />
              </button>
              <button
                onClick={handleLogout}
                type="button"
                className="p-1.5 rounded text-slate-400 hover:text-rose-400 hover:bg-slate-800 transition-colors"
                title="Đăng xuất"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        {/* Top bar */}
        <header className="h-16 px-8 bg-slate-900/60 backdrop-blur-md border-b border-slate-800 flex items-center justify-between sticky top-0 z-30">
          <div className="text-xs text-slate-400 flex items-center gap-2">
            <ShieldAlert className="w-3.5 h-3.5 text-slate-500" />
            System Environment: <span className="text-emerald-400 font-semibold">FastAPI + MongoDB (tech_hardware_db)</span>
          </div>

          <div className="flex items-center gap-3">
            <a
              href="http://127.0.0.1:8000/docs"
              target="_blank"
              rel="noreferrer"
              className="text-xs text-slate-400 hover:text-cyan-400 font-medium transition-colors"
            >
              Swagger Docs →
            </a>
          </div>
        </header>

        {/* Page Content */}
        <main className="flex-1 p-8">{children}</main>
      </div>
    </div>
  );
};
