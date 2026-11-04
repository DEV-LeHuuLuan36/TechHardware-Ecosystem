/**
 * authStorage.ts (sales web)
 *
 * Centralised token / user storage for the sales web.
 *
 * Storage policy:
 *   rememberMe === true   -> localStorage  (survives browser restart)
 *   rememberMe === false  -> sessionStorage (cleared on tab/browser close,
 *                                            survives F5 reload in same tab)
 *
 * Sales web uses its own key namespace (``th_token`` / ``th_user``) so
 * an admin-web session stored under ``th_admin_*`` is never touched
 * by this module.
 *
 * On 401 / network error / explicit logout we wipe BOTH stores so no
 * stale token can haunt a future tab. The username + remember flag
 * live in localStorage as a UI convenience and survive logouts.
 */
import { TOKEN_KEY, USER_KEY, REMEMBER_FLAG_KEY, REMEMBER_USERNAME_KEY } from './api';

/** sessionStorage key holding the conversation this tab is in. */
export const CONVERSATION_POINTER_KEY = 'th_active_conversation';

function pickStore(remember: boolean): Storage {
  return remember ? window.localStorage : window.sessionStorage;
}

function otherStore(remember: boolean): Storage {
  return remember ? window.sessionStorage : window.localStorage;
}

export const authStorage = {
  activeStore(remember: boolean): Storage {
    return pickStore(remember);
  },

  readToken(remember: boolean): string | null {
    return pickStore(remember).getItem(TOKEN_KEY);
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

  /** Drop the pointer to the active conversation (logout / account switch). */
  clearConversationPointer(): void {
    window.sessionStorage.removeItem(CONVERSATION_POINTER_KEY);
  },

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
  CONVERSATION_POINTER_KEY,
};
