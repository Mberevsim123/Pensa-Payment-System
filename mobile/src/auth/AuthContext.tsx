import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { tokens } from '../api/client';
import { Auth } from '../api/endpoints';
import type { Me, TokenPair } from '../api/types';

/**
 * `restored` is true when the session came back from the stored refresh token
 * (cold start) rather than a password sign-in in this run — AppLock uses it to
 * ask for biometrics before showing any money.
 */
type State = { status: 'loading' | 'signedOut' | 'signedIn'; me: Me | null; restored: boolean };
type Ctx = State & {
  signIn: (t: TokenPair) => Promise<void>;
  signOut: () => Promise<void>;
  reload: () => Promise<void>;
  can: (perm: string) => boolean;
};

const AuthCtx = createContext<Ctx | null>(null);
const signedOut: State = { status: 'signedOut', me: null, restored: false };

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<State>({ status: 'loading', me: null, restored: false });

  const load = useCallback(async (restored: boolean) => {
    try {
      const me = await Auth.me();
      setState((s) => ({ status: 'signedIn', me, restored: s.status === 'signedIn' ? s.restored : restored }));
    } catch {
      await tokens.clear();
      setState(signedOut);
    }
  }, []);
  const reload = useCallback(() => load(false), [load]);

  useEffect(() => {
    tokens.onExpired(() => setState(signedOut));
    (async () => ((await tokens.hasRefresh()) ? load(true) : setState(signedOut)))();
  }, [load]);

  const value = useMemo<Ctx>(() => ({
    ...state,
    reload,
    signIn: async (t) => {
      await tokens.save(t);
      await load(false);
    },
    signOut: async () => {
      try { await Auth.logout(); } catch { /* already gone */ }
      await tokens.clear();
      setState(signedOut);
    },
    can: (perm) => !!state.me?.permissions.includes(perm),
  }), [state, reload, load]);

  return <AuthCtx.Provider value={value}>{children}</AuthCtx.Provider>;
}

export const useAuth = () => {
  const c = useContext(AuthCtx);
  if (!c) throw new Error('useAuth outside AuthProvider');
  return c;
};
