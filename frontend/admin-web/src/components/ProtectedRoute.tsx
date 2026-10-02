import React, { ReactNode, useEffect, useRef } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ExternalLink, Lock, ShieldAlert } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';
import { ADMIN_PORTAL_ROLES, ROLES, Role } from '../roles';

interface ProtectedRouteProps {
  children: ReactNode;
  allowedRoles?: Role[];
}

const SALES_PORTAL_URL =
  (import.meta.env.VITE_SALES_PORTAL_URL as string | undefined) || 'http://127.0.0.1:5173';

const ForbiddenPage: React.FC<{ userRole: Role | null }> = ({ userRole }) => {
  const { t } = useTranslation();
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-8 font-sans">
      <div className="max-w-md w-full bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center space-y-4 shadow-2xl">
        <div className="w-16 h-16 mx-auto rounded-2xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center text-rose-400">
          <ShieldAlert className="w-9 h-9" />
        </div>
        <h1 className="text-2xl font-extrabold text-white">{t('errors.forbiddenTitle')}</h1>
        <p className="text-sm text-slate-400">{t('errors.forbiddenBody')}</p>
        {userRole && (
          <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 text-xs text-slate-300">
            <Lock className="w-3.5 h-3.5 text-slate-400" />
            <span>{t('errors.currentRoleLabel')}:</span>
            <span className="font-bold text-white">{userRole}</span>
          </div>
        )}
        <a
          href="/dashboard"
          className="inline-block mt-2 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold transition-colors"
        >
          {t('errors.backToDashboard')}
        </a>
      </div>
    </div>
  );
};

/**
 * Renders when an authenticated Sales role tries to use the Admin Portal.
 * Logs them out and shows the VI/EN "use the Sales Portal" notice with a
 * button that opens it.
 */
const SalesRoleNotice: React.FC = () => {
  const { logout } = useAuth();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const ran = useRef(false);

  useEffect(() => {
    if (ran.current) return;
    ran.current = true;
    logout();
    navigate('/login', { replace: true, state: { notice: 'useSalesPortal' } });
  }, [logout, navigate]);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-8 font-sans">
      <div className="max-w-md w-full bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center space-y-4 shadow-2xl">
        <div className="w-16 h-16 mx-auto rounded-2xl bg-blue-500/15 border border-blue-500/30 flex items-center justify-center text-blue-400">
          <ExternalLink className="w-9 h-9" />
        </div>
        <h1 className="text-xl font-extrabold text-white">
          {t('errors.salesUseSalesPortalTitle')}
        </h1>
        <p className="text-sm text-slate-400">{t('errors.salesUseSalesPortalBody')}</p>
        <p className="text-xs text-slate-500">
          {t('errors.salesUseSalesPortalChangePasswordHint')}
        </p>
        <a
          href={SALES_PORTAL_URL}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold transition-colors"
        >
          <ExternalLink className="w-3.5 h-3.5" />
          {t('errors.openSalesPortal')}
        </a>
      </div>
    </div>
  );
};

/**
 * ProtectedRoute / RoleGuard — wraps a route element to enforce auth (and
 * optionally role membership). Redirects to /login when unauthenticated;
 * renders the 403 page when the user's role is not in ``allowedRoles``.
 *
 * Global rule: SALES role is never allowed inside the Admin Portal. If a
 * Sales session is found (e.g. from a stored token), the user is logged
 * out and the "use the Sales Portal" notice is shown.
 */
export const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ children, allowedRoles }) => {
  const { isAuthenticated, user } = useAuth();
  const location = useLocation();

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  // Admin Portal global gate — SALES role is excluded everywhere.
  if (user?.role === ROLES.SALES) {
    return <SalesRoleNotice />;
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

export { ROLES, ADMIN_PORTAL_ROLES };
export type { Role };
