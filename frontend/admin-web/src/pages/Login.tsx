import React, { useEffect, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Cpu, Lock, User, AlertCircle, CheckCircle2 } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { getErrorMessage } from '../services/api';

export const Login: React.FC = () => {
  const { login, isAuthenticated } = useAuth();
  const location = useLocation();
  const fromPath = (location.state as any)?.from?.pathname ?? '/dashboard';

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // If already authenticated, bounce away from /login immediately.
  useEffect(() => {
    if (isAuthenticated) {
      // Use a navigate-replacement effect via React Router. We use Navigate
      // below for the initial render; this effect handles updates.
    }
  }, [isAuthenticated]);

  if (isAuthenticated) {
    return <Navigate to={fromPath} replace />;
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      await login(username, password);
    } catch (err: any) {
      console.error('Login error:', err);
      setError(getErrorMessage(err, 'Sai tên đăng nhập hoặc mật khẩu.'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl p-8 space-y-6">
        {/* Brand */}
        <div className="text-center space-y-2">
          <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center text-white mx-auto shadow-lg shadow-blue-500/20">
            <Cpu className="w-7 h-7" />
          </div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Admin Console</h1>
          <p className="text-xs text-slate-400">
            Sign in to manage computer hardware, inventory, knowledge base, and AI configurations
          </p>
        </div>

        {error && (
          <div className="p-3 bg-rose-500/10 border border-rose-500/30 rounded-xl flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleLogin} className="space-y-4 text-xs">
          <div className="space-y-1.5">
            <label className="font-semibold text-slate-300">Username</label>
            <div className="relative">
              <input
                type="text"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder="Enter username"
                autoComplete="username"
              />
              <User className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="font-semibold text-slate-300">Password</label>
            <div className="relative">
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full pl-9 pr-3 py-2.5 bg-slate-950 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder="Enter password"
                autoComplete="current-password"
              />
              <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-3" />
            </div>
          </div>

          {/* Demo credentials hint (T1.1 — four roles). Hidden in
              production builds so the seeded credentials never leak
              through the public URL (T5.4 gate). */}
          {import.meta.env.VITE_ENV !== 'prod' && (
            <div className="p-3 bg-blue-950/40 border border-blue-800/40 rounded-xl text-[11px] text-blue-300 space-y-1.5">
              <div className="font-bold flex items-center gap-1 text-cyan-400">
                <CheckCircle2 className="w-3.5 h-3.5" /> Tài khoản demo (RBAC 4 vai trò):
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-1 font-mono">
                <div>
                  <span className="text-slate-400">sales:</span>{' '}
                  <code className="text-white">Sales@2026</code>
                </div>
                <div>
                  <span className="text-slate-400">product_admin:</span>{' '}
                  <code className="text-white">ProdAdm@2026</code>
                </div>
                <div>
                  <span className="text-slate-400">sales_manager:</span>{' '}
                  <code className="text-white">SalesMgr@2026</code>
                </div>
                <div>
                  <span className="text-slate-400">sysadmin:</span>{' '}
                  <code className="text-white">SysAdm@2026</code>
                </div>
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-800 text-white font-bold rounded-xl shadow-lg shadow-blue-500/20 transition-all cursor-pointer"
          >
            {loading ? 'Authenticating...' : 'Sign In to Dashboard'}
          </button>
        </form>

        <div className="text-center pt-2 border-t border-slate-800 text-slate-500 text-[11px]">
          TechHardware Ecosystem Platform • FastAPI & MongoDB
        </div>
      </div>
    </div>
  );
};
