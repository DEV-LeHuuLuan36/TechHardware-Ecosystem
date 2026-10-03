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
  USER_KEY,
} from '../services/api';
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
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  changePassword: (current_password: string, new_password: string) => Promise<void>;
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<SalesUser | null>(() => {
    const raw = localStorage.getItem(USER_KEY);
    if (!raw) return null;
    try {
      return JSON.parse(raw) as SalesUser;
    } catch {
      return null;
    }
  });
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));
  const [loading, setLoading] = useState(false);

  const persist = useCallback((nextUser: SalesUser | null, nextToken: string | null) => {
    if (nextToken) {
      localStorage.setItem(TOKEN_KEY, nextToken);
    } else {
      localStorage.removeItem(TOKEN_KEY);
    }
    if (nextUser) {
      localStorage.setItem(USER_KEY, JSON.stringify(nextUser));
    } else {
      localStorage.removeItem(USER_KEY);
    }
    setUser(nextUser);
    setToken(nextToken);
  }, []);

  const login = useCallback(
    async (username: string, password: string) => {
      setLoading(true);
      try {
        const res = await authAPI.login({ username, password });
        const { access_token, user: u } = res.data;
        persist(u as SalesUser, access_token);
      } finally {
        setLoading(false);
      }
    },
    [persist]
  );

  const logout = useCallback(() => {
    salesRunStore.reset();
    persist(null, null);
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login';
    }
  }, [persist]);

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
      persist(u, token);
    } catch {
      // 401 will be caught by the interceptor.
    }
  }, [persist, token]);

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
      persist(null, null);
    };
    window.addEventListener('th:auth:401', handler);
    return () => window.removeEventListener('th:auth:401', handler);
  }, [persist]);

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
    }),
    [user, token, loading, hasRole, login, logout, changePassword, refreshMe]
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
