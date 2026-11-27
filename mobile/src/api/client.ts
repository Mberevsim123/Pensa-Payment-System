/**
 * HTTP client: attaches the access token, transparently refreshes it once on
 * 401 (single-flight so parallel requests share one refresh), and normalises
 * the backend's error envelope into ApiError.
 */
import Constants from 'expo-constants';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';
import type { TokenPair } from './types';

const fromConfig = (Constants.expoConfig?.extra as { apiUrl?: string } | undefined)?.apiUrl;
// Expo Go advertises the computer's LAN host. Simulators use platform-specific defaults.
const devHost = __DEV__ ? Constants.expoConfig?.hostUri?.split(':')[0] : undefined;
const defaultHost = devHost || (Platform.OS === 'android' ? '10.0.2.2' : 'localhost');
export const API_URL = (process.env.EXPO_PUBLIC_API_URL || fromConfig || `http://${defaultHost}:8000`).replace(/\/$/, '') + '/api/v1';

const REFRESH_KEY = 'pensa.refresh';

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: Record<string, unknown> = {}) {
    super(message);
  }
}

// Secure storage (Keychain / Android Keystore); web preview falls back to memory.
const memory: Record<string, string> = {};
const store = {
  get: (k: string) => (Platform.OS === 'web' ? Promise.resolve(memory[k] ?? null) : SecureStore.getItemAsync(k)),
  set: (k: string, v: string) => (Platform.OS === 'web' ? ((memory[k] = v), Promise.resolve()) : SecureStore.setItemAsync(k, v)),
  del: (k: string) => (Platform.OS === 'web' ? (delete memory[k], Promise.resolve()) : SecureStore.deleteItemAsync(k)),
};

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onSessionExpired: () => void = () => {};

export const tokens = {
  async save(t: TokenPair) {
    accessToken = t.access_token;
    await store.set(REFRESH_KEY, t.refresh_token);
  },
  async clear() {
    accessToken = null;
    await store.del(REFRESH_KEY);
  },
  hasRefresh: async () => !!(await store.get(REFRESH_KEY)),
  onExpired(cb: () => void) {
    onSessionExpired = cb;
  },
};

async function refresh(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      const rt = await store.get(REFRESH_KEY);
      if (!rt) return false;
      try {
        const res = await fetch(`${API_URL}/auth/refresh`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: rt }),
        });
        if (!res.ok) {
          await tokens.clear();
          return false;
        }
        await tokens.save(await res.json());
        return true;
      } catch {
        return false;
      } finally {
        setTimeout(() => (refreshing = null), 0);
      }
    })();
  }
  return refreshing;
}

type Opts = { method?: string; body?: unknown; headers?: Record<string, string>; auth?: boolean; query?: Record<string, unknown> };

function qs(query?: Record<string, unknown>) {
  if (!query) return '';
  const parts: string[] = [];
  Object.entries(query).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return;
    (Array.isArray(v) ? v : [v]).forEach((x) => parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(x))}`));
  });
  return parts.length ? `?${parts.join('&')}` : '';
}

export async function api<T>(path: string, opts: Opts = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', ...(opts.headers || {}) };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  if (opts.auth !== false) {
    if (!accessToken && !retried && (await refresh())) return api<T>(path, opts, true);
    if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}${qs(opts.query)}`, {
      method: opts.method || 'GET', headers, body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError(0, 'network', 'Can’t reach Pensa. Check your internet connection and try again.');
  }
  if (res.status === 401 && opts.auth !== false && !retried) {
    if (await refresh()) return api<T>(path, opts, true);
    onSessionExpired();
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data?.error || {};
    let message: string = e.message || 'Something went wrong. Please try again.';
    if (e.code === 'validation_error' && e.details?.errors?.length) {
      message = e.details.errors.map((x: { message: string }) => x.message.replace(/^Value error, /, '')).join('\n');
    }
    throw new ApiError(res.status, e.code || 'error', message, e.details || {});
  }
  return data as T;
}
