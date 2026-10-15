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
  // The active store on first paint depends on the persisted remember
  // flag (so a remembered session continues to live in localStorage and
  // a non-remembered one in sessionStorage).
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
    // Persist the *choice* even before the next successful login
    // so a logout keeps the operator's checkbox state.
    authStorage.writeRememberFlag(value);
    // If there is already a live session, but its token lives in the
    // *other* storage, drop it so toggling the checkbox cannot leave
    // two contradictory sessions behind. The next request will redirect
    // the operator to /login.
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
      // Wipe both stores so a stale token from a previous mode can't
      // self-restore in a future tab.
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
          // Don't persist the session — Sales users must use the Sales Portal.
          // Throw a typed error so the login page can render the notice.
          const err: any = new Error('USE_SALES_PORTAL');
          err.code = 'USE_SALES_PORTAL';
          throw err;
        }
        // Persist credentials to the storage that matches the operator's
        // remember choice. No-remember uses sessionStorage so the token
        // survives F5 in the same tab but vanishes on tab close; the
        // username + checkbox state still live in localStorage.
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
    // Wipe every in-flight AI run so the next login starts clean.
    adminRunStore.reset();
    authStorage.clearAll();
    setUser(null);
    setToken(null);
    // Use a hash-only route so we don't depend on react-router here.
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
      // refreshMe should not switch storage mid-session; keep the
      // same store that the current session was created on.
      if (token) {
        authStorage.writeUser(rememberMe, u);
      }
      setUser(u);
    } catch {
      // 401 will be caught by the interceptor; nothing to do here.
    }
  }, [token, rememberMe]);

  const hasRole = useCallback(
    (...roles: Role[]) => {
      if (!user) return false;
      return roles.includes(user.role);
    },
    [user]
  );

  // Listen for 401 events from the axios interceptor.
  useEffect(() => {
    const handler = () => {
      // Silent logout; the next page load will show /login.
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
