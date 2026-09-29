import React, { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Lock, ShieldAlert } from 'lucide-react';
import { useAuth, Role, ROLES } from '../context/AuthContext';

interface ProtectedRouteProps {
  children: ReactNode;
                                                                                                                                                                                                                                                               
  allowedRoles?: Role[];
}

const ForbiddenPage: React.FC<{ userRole: Role | null }> = ({ userRole }) => (
  <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-8 font-sans">
    <div className="max-w-md w-full bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center space-y-4 shadow-2xl">
      <div className="w-16 h-16 mx-auto rounded-2xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center text-rose-400">
        <ShieldAlert className="w-9 h-9" />
      </div>
      <h1 className="text-2xl font-extrabold text-white">403 — Khong co quyen truy cap</h1>
      <p className="text-sm text-slate-400">
        Vai tro cua ban khong co quyen truy cap trang nay.
      </p>
      {userRole && (
        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 text-xs text-slate-300">
          <Lock className="w-3.5 h-3.5 text-slate-400" />
          <span>Vai tro hien tai:</span>
          <span className="font-bold text-white">{userRole}</span>
        </div>
      )}
      <a
        href="/dashboard"
        className="inline-block mt-2 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold transition-colors"
      >
        Quay lai Dashboard
      </a>
    </div>
  </div>
);

/**
 * ProtectedRoute / RoleGuard — wraps a route element to enforce auth (and
 * optionally role membership). Redirects to /login when unauthenticated;
 * renders the 403 page when the user's role is not in ``allowedRoles``.
 */
export const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ children, allowedRoles }) => {
  const { isAuthenticated, user } = useAuth();
  const location = useLocation();

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (allowedRoles && allowedRoles.length > 0) {
    const userRole = user?.role ?? null;
    if (!userRole || !allowedRoles.includes(userRole)) {
      return <ForbiddenPage userRole={userRole} />;
    }
  }

  return <>{children}</>;
};

export default ProtectedRoute;

export { ROLES };
export type { Role };
