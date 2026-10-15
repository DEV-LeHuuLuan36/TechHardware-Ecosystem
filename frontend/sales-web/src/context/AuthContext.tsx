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
  TOKEN_KEY,
} from '../services/api';
import { authStorage } from '../services/authStorage';
import { runStore as salesRunStore } from '../context/RunStore/store';

export type Role = 'SALES' | 'PRODUCT_ADMIN' | 'SALES_MANAGER' | 'SYSTEM_ADMIN';

export interface SalesUser {
  id: string;
  username: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
}

interface AuthContextValue {
  user: SalesUser | null;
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
  const [user, setUser] = useState<SalesUser | null>(() => authStorage.readUser<SalesUser>(initialRemember));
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
    // Toggling the checkbox mid-session must not leave a token in the
    // *opposite* store — drop it so the next request bounces to /login.
    if (value === rememberMe) return;
    const tokenInNewStore = (value ? localStorage : sessionStorage).getItem(TOKEN_KEY);
    if (!tokenInNewStore) {
      authStorage.clearAll();
      setUser(null);
      setToken(null);
    }
  }, [rememberMe]);

  const persist = useCallback((remember: boolean, nextUser: SalesUser | null, nextToken: string | null) => {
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
        persist(remember, u as SalesUser, access_token);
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
    salesRunStore.reset();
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
      const u = res.data as SalesUser;
      if (token) {
        authStorage.writeUser(rememberMe, u);
      }
      setUser(u);
    } catch {
      // 401 will be caught by the interceptor.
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
      salesRunStore.reset();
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
