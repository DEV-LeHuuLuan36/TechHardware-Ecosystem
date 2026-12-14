import React, {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  useCallback,
  ReactNode,
} from 'react';
import {
  authAPI,
  AdminUser,
  Role,
  ROLES,
} from '../services/api';
import { authStorage } from '../services/authStorage';
import { runStore as adminRunStore } from '../context/RunStore/store';

interface AuthContextValue {
  user: AdminUser | null;
  token: string | null;
  loading: boolean;
  isAuthenticated: boolean;
  hasRole: (...roles: Role[]) => boolean;
  login: (username: string, password: string, remember?: boolean) => Promise<void>;
  logout: () => void;
  changePassword: (current_password: string, new_password: string) => Promise<void>;
  refreshMe: () => Promise<void>;
  /** Username the user last signed in with (kept across logouts). */
  rememberedUsername: string | null;
  /** Whether the user opted in to "Ghi nhớ đăng nhập". */
  rememberMe: boolean;
  setRememberMe: (value: boolean) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

                                                                                                                                                                                                                                                                                                                                                                                                                          
export const AuthProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const initialRemember = authStorage.readRememberFlag();
  const [user, setUser] = useState<AdminUser | null>(() => authStorage.readUser<AdminUser>(initialRemember));
  const [token, setToken] = useState<string | null>(() => authStorage.readToken(initialRemember));
  const [loading, setLoading] = useState(false);
  const [rememberedUsername, setRememberedUsername] = useState<string | null>(
    () => authStorage.readRememberedUsername()
  );
  const [rememberMe, setRememberMeState] = useState<boolean>(initialRemember);
  const setRememberMe = useCallback((value: boolean) => {
    setRememberMeState(value);
    authStorage.writeRememberFlag(value);
    if (value === rememberMe) return;
    const tokenInNewStore = (value ? localStorage : sessionStorage).getItem('th_admin_token');
    if (!tokenInNewStore) {
      authStorage.clearAll();
      setUser(null);
      setToken(null);
    }
  }, [rememberMe]);

  const persist = useCallback((remember: boolean, nextUser: AdminUser | null, nextToken: string | null) => {
    if (nextToken && nextUser) {
      authStorage.writeSession(remember, nextToken, nextUser);
    } else {
      authStorage.clearAll();
    }
    setUser(nextUser);
    setToken(nextToken);
  }, []);

  const login = useCallback(
    async (username: string, password: string, remember: boolean = false) => {
      setLoading(true);
      try {
        const res = await authAPI.login({ username, password, remember });
        const { access_token, user: u } = res.data;
        const role = (u as AdminUser | undefined)?.role;
        if (role === 'SALES') {
          const err: any = new Error('USE_SALES_PORTAL');
          err.code = 'USE_SALES_PORTAL';
          throw err;
        }
        persist(remember, u as AdminUser, access_token);
        authStorage.writeRememberFlag(remember);
        authStorage.writeRememberedUsername(username);
        setRememberMeState(remember);
      } finally {
        setLoading(false);
      }
    },
    [persist]
  );

  const logout = useCallback(() => {
    adminRunStore.reset();
    authStorage.clearAll();
    setUser(null);
    setToken(null);
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login';
    }
  }, []);

  const changePassword = useCallback(
    async (current_password: string, new_password: string) => {
      await authAPI.changePassword({ current_password, new_password });
    },
    []
  );

  const refreshMe = useCallback(async () => {
    try {
      const res = await authAPI.getMe();
      const u = res.data as AdminUser;
      if (token) {
        authStorage.writeUser(rememberMe, u);
      }
      setUser(u);
    } catch {
    }
  }, [token, rememberMe]);

  const hasRole = useCallback(
    (...roles: Role[]) => {
      if (!user) return false;
      return roles.includes(user.role);
    },
    [user]
  );

  useEffect(() => {
    const handler = () => {
      adminRunStore.reset();
      authStorage.clearAll();
      setUser(null);
      setToken(null);
      setLoading(false);
    };
    window.addEventListener('th:auth:401', handler);
    return () => window.removeEventListener('th:auth:401', handler);
  }, []);

  const value: AuthContextValue = useMemo(
    () => ({
      user,
      token,
      loading,
      isAuthenticated: Boolean(user && token),
      hasRole,
      login,
      logout,
      changePassword,
      refreshMe,
      rememberedUsername,
      rememberMe,
      setRememberMe,
    }),
    [
      user, token, loading, hasRole, login, logout, changePassword,
      refreshMe, rememberedUsername, rememberMe, setRememberMe,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside <AuthProvider>');
  }
  return ctx;
}

export { ROLES };
export type { Role, AdminUser };
