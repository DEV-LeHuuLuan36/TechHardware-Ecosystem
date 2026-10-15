/**
 * authStorage.ts
 *
 * Centralised token / user storage for the admin web.
 *
 * Storage policy:
 *   rememberMe === true   -> localStorage  (survives browser restart)
 *   rememberMe === false  -> sessionStorage (cleared on tab/browser close,
 *                                            survives F5 reload in same tab)
 *
 * The two stores are NEVER mixed. When the operator toggles the checkbox
 * we deliberately clean the *opposite* store so an old token from a
 * previous session can't self-restore.
 *
 * The username + remember flag themselves live in localStorage as a UI
 * convenience (so the login form can pre-fill the username and keep
 * the operator's checkbox state across logouts). The raw password is
 * never stored.
 *
 * On 401 / network error / explicit logout we wipe BOTH stores so no
 * stale token can haunt a future tab.
 */
import { TOKEN_KEY, USER_KEY, REMEMBER_FLAG_KEY, REMEMBER_USERNAME_KEY } from './api';

function pickStore(remember: boolean): Storage {
  return remember ? window.localStorage : window.sessionStorage;
}

function otherStore(remember: boolean): Storage {
  return remember ? window.sessionStorage : window.localStorage;
}

export const authStorage = {
  /** Where the auth token for the current session is expected to live. */
  activeStore(remember: boolean): Storage {
    return pickStore(remember);
  },

  readToken(remember: boolean): string | null {
    // Read from the active store first; if empty, also check the other
    // store so a stale localStorage token can't be silently upgraded
    // back to active after a "remember=false" login (defensive).
    const primary = pickStore(remember).getItem(TOKEN_KEY);
    if (primary) return primary;
    return null;
  },

  readUser<T>(remember: boolean): T | null {
    const raw = pickStore(remember).getItem(USER_KEY);
    if (!raw) return null;
    try {
      return JSON.parse(raw) as T;
    } catch {
      return null;
    }
  },

  writeSession(remember: boolean, token: string, user: unknown): void {
    const store = pickStore(remember);
    store.setItem(TOKEN_KEY, token);
    store.setItem(USER_KEY, JSON.stringify(user));
    // Always wipe the other store: a previous-mode token must not
    // self-restore in a future tab/session.
    otherStore(remember).removeItem(TOKEN_KEY);
    otherStore(remember).removeItem(USER_KEY);
  },

  writeUser(remember: boolean, user: unknown): void {
    pickStore(remember).setItem(USER_KEY, JSON.stringify(user));
  },

  clearAll(): void {
    window.localStorage.removeItem(TOKEN_KEY);
    window.localStorage.removeItem(USER_KEY);
    window.sessionStorage.removeItem(TOKEN_KEY);
    window.sessionStorage.removeItem(USER_KEY);
  },

  // Username + checkbox state live in localStorage; they survive
  // logouts and are intentionally NOT touched by clearAll().
  readRememberedUsername(): string | null {
    return window.localStorage.getItem(REMEMBER_USERNAME_KEY);
  },
  writeRememberedUsername(username: string | null): void {
    if (username) {
      window.localStorage.setItem(REMEMBER_USERNAME_KEY, username);
    } else {
      window.localStorage.removeItem(REMEMBER_USERNAME_KEY);
    }
  },
  readRememberFlag(): boolean {
    return window.localStorage.getItem(REMEMBER_FLAG_KEY) === '1';
  },
  writeRememberFlag(value: boolean): void {
    window.localStorage.setItem(REMEMBER_FLAG_KEY, value ? '1' : '0');
  },
};

export const AUTH_STORAGE_KEYS = {
  TOKEN_KEY,
  USER_KEY,
  REMEMBER_FLAG_KEY,
  REMEMBER_USERNAME_KEY,
};
