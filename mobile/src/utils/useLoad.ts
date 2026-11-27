import { useFocusEffect } from '@react-navigation/native';
import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { ApiError } from '../api/client';

/**
 * Fetches on screen focus; exposes pull-to-refresh state, a readable error and
 * an explicit `retry` for error states (pull-to-refresh isn't discoverable).
 * Stale responses from an earlier request never overwrite a newer one.
 */
export function useLoad<T>(fn: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const fnRef = useRef(fn);
  useLayoutEffect(() => { fnRef.current = fn; }, [fn]);
  const seq = useRef(0);

  const load = useCallback(async (mode: 'focus' | 'refresh' | 'retry' = 'focus') => {
    const id = ++seq.current;
    if (mode === 'refresh') setRefreshing(true);
    if (mode === 'retry') setRetrying(true);
    try {
      const next = await fnRef.current();
      if (id !== seq.current) return;
      setData(next);
      setError(null);
    } catch (e) {
      if (id !== seq.current) return;
      setError(e instanceof ApiError ? e.message : 'Could not load. Check your connection and try again.');
    } finally {
      if (id === seq.current) { setRefreshing(false); setRetrying(false); }
    }
  }, []);

  useFocusEffect(useCallback(() => { load(); }, [load]));
  return {
    data, error, refreshing, retrying, setData,
    refresh: () => load('refresh'),
    retry: () => load('retry'),
  };
}
