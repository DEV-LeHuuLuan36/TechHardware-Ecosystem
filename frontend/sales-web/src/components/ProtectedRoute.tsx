import React, { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Lock, ShieldAlert } from 'lucide-react';
import { useAuth, Role } from '../context/AuthContext';
import { useTranslation } from '../context/I18nContext';

interface ProtectedRouteProps {
  children: ReactNode;
  allowedRoles?: Role[];
}

const ForbiddenPage: React.FC<{ userRole: Role | null }> = ({ userRole }) => {
  const { t } = useTranslation();
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-8 font-sans">
      <div className="max-w-md w-full bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center space-y-4 shadow-2xl">
        <div className="w-16 h-16 mx-auto rounded-2xl bg-rose-500/15 border border-rose-500/30 flex items-center justify-center text-rose-400">
          <ShieldAlert className="w-9 h-9" />
        </div>
        <h1 className="text-2xl font-extrabold text-white">{t('errors.forbiddenTitle')}</h1>
        <p className="text-sm text-slate-400">
          {t('errors.roleNotAllowed')}
        </p>
        {userRole && (
          <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-slate-800 border border-slate-700 text-xs text-slate-300">
            <Lock className="w-3.5 h-3.5 text-slate-400" />
            <span>{t('errors.forbiddenRoleLabel')}</span>
            <span className="font-bold text-white">{t(`role.${userRole}`, userRole)}</span>
          </div>
        )}
      </div>
    </div>
  );
};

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