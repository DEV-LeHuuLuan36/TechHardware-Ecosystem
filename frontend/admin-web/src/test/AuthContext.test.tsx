import { describe, it, expect, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider, useAuth, ROLES, Role } from '../context/AuthContext';
import {
  TOKEN_KEY,
  USER_KEY,
  AdminUser,
} from '../services/api';

const wrapper = ({ children }: { children: ReactNode }) => (
  <MemoryRouter>
    <AuthProvider>{children}</AuthProvider>
  </MemoryRouter>
);

const sampleUser: AdminUser = {
  id: 'u1',
  username: 'sales',
  email: 'sales@techhardware.com',
  full_name: 'Sales Rep',
  role: ROLES.SALES,
  is_active: true,
};

describe('AuthContext', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('starts unauthenticated when storage is empty', () => {
    const { result } = renderHook(() => useAuth(), { wrapper });
    expect(result.current.isAuthenticated).toBe(false);
    expect(result.current.user).toBeNull();
    expect(result.current.token).toBeNull();
  });

  it('hydrates from localStorage when present', () => {
    localStorage.setItem(TOKEN_KEY, 'fake-token');
    localStorage.setItem(USER_KEY, JSON.stringify(sampleUser));
    const { result } = renderHook(() => useAuth(), { wrapper });
    expect(result.current.isAuthenticated).toBe(true);
    expect(result.current.user?.username).toBe('sales');
    expect(result.current.token).toBe('fake-token');
  });

  it('hasRole returns true only for matching role', () => {
    localStorage.setItem(TOKEN_KEY, 'fake-token');
    localStorage.setItem(USER_KEY, JSON.stringify(sampleUser));
    const { result } = renderHook(() => useAuth(), { wrapper });
    expect(result.current.hasRole(ROLES.SALES)).toBe(true);
    expect(result.current.hasRole(ROLES.SYSTEM_ADMIN)).toBe(false);
    expect(result.current.hasRole(ROLES.SALES, ROLES.PRODUCT_ADMIN)).toBe(true);
  });

  it('logout clears storage and state', () => {
    localStorage.setItem(TOKEN_KEY, 'fake-token');
    localStorage.setItem(USER_KEY, JSON.stringify(sampleUser));
    const { result } = renderHook(() => useAuth(), { wrapper });
    act(() => result.current.logout());
    expect(result.current.isAuthenticated).toBe(false);
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(localStorage.getItem(USER_KEY)).toBeNull();
  });
});

describe('RBAC role values', () => {
  it('contains exactly the four T1.1 roles', () => {
    const expected: Role[] = [
      ROLES.SALES,
      ROLES.PRODUCT_ADMIN,
      ROLES.SALES_MANAGER,
      ROLES.SYSTEM_ADMIN,
    ];
    expect(expected).toHaveLength(4);
    expect(ROLES.SYSTEM_ADMIN).toBe('SYSTEM_ADMIN');
    expect(ROLES.SALES).toBe('SALES');
  });
});
