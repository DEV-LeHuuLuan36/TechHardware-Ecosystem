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
  Bot,
  Users,
  LogOut,
  ExternalLink,
  ShieldAlert
} from 'lucide-react';

interface AdminLayoutProps {
  children: React.ReactNode;
}

const NAV_ITEMS = [
  { name: 'Dashboard', path: '/dashboard', icon: LayoutDashboard },
  { name: 'Products Catalog', path: '/products', icon: Cpu },
  { name: 'Categories', path: '/categories', icon: FolderTree },
  { name: 'Specs & Compatibility', path: '/compatibility', icon: Wrench },
  { name: 'Pricing & Discounts', path: '/pricing', icon: BadgePercent },
  { name: 'Warranty Policies', path: '/warranty', icon: ShieldCheck },
  { name: 'Customer Orders', path: '/orders', icon: ShoppingBag },
  { name: 'Knowledge Base', path: '/knowledge', icon: Database },
  { name: 'Documents & Parser', path: '/documents', icon: FileText },
  { name: 'AI / LLM Settings', path: '/ai-settings', icon: Bot },
  { name: 'Users & RBAC', path: '/users', icon: Users },
];

export const AdminLayout: React.FC<AdminLayoutProps> = ({ children }) => {
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = () => {
    localStorage.removeItem('th_admin_token');
    localStorage.removeItem('th_admin_user');
    navigate('/login');
  };

  const isActive = (path: string) => location.pathname === path;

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
            {NAV_ITEMS.map((item) => {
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
            <div className="flex items-center gap-2">
              <div className="w-7 h-7 rounded-full bg-cyan-500/20 border border-cyan-500/40 flex items-center justify-center text-cyan-400 font-bold text-xs">
                A
              </div>
              <div>
                <div className="text-xs font-bold text-white leading-none">admin</div>
                <span className="text-[10px] text-emerald-400 font-semibold">SUPERUSER</span>
              </div>
            </div>

            <button
              onClick={handleLogout}
              type="button"
              className="p-1.5 rounded text-slate-400 hover:text-rose-400 hover:bg-slate-800 transition-colors"
              title="Logout"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-y-auto">
        {/* Top bar */}
        <header className="h-16 px-8 bg-slate-900/60 backdrop-blur-md border-b border-slate-800 flex items-center justify-between sticky top-0 z-30">
          <div className="text-xs text-slate-400">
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
        <main className="flex-1 p-8">
          {children}
        </main>
      </div>
    </div>
  );
};
