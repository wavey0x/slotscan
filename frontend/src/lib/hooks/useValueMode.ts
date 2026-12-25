'use client';

import { useCallback, useEffect, useState } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import type { StorageValueMode } from '../storage-value';

/** Decoded or hex values, kept in the address bar so a link shows the same. */
export function useValueMode(): [StorageValueMode, (mode: StorageValueMode) => void] {
  const pathname = usePathname();
  const urlMode: StorageValueMode = useSearchParams().get('values') === 'hex' ? 'hex' : 'decoded';
  const [mode, setMode] = useState(urlMode);

  useEffect(() => { setMode(urlMode); }, [urlMode]);

  const selectMode = useCallback((next: StorageValueMode) => {
    setMode(next);
    const params = new URLSearchParams(window.location.search);
    if (next === 'hex') params.set('values', 'hex');
    else params.delete('values');
    const query = params.toString();
    window.history.replaceState(null, '', query ? `${pathname}?${query}` : pathname);
  }, [pathname]);

  return [mode, selectMode];
}
