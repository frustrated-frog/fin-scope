import { useCallback, useRef, useState } from 'react';

import { api } from '../../shared/api/client';
import type { MarketIndexQuote, ResourceState } from '../../shared/types';
import { preserveValidQuotes } from './watchlistFormatters';

type LoadResult = { failed: boolean; degradedCount: number };

export function useMarketIndices() {
  const [indices, setIndices] = useState<ResourceState<MarketIndexQuote[]>>({ data: [], phase: 'idle' });
  const indicesRef = useRef(indices);
  const indexSequence = useRef(0);

  const loadIndices = useCallback(async (force = false): Promise<LoadResult> => {
    const sequence = ++indexSequence.current;
    setIndices((current) => ({ ...current, phase: current.data.length ? 'refreshing' : 'loading', error: undefined }));
    try {
      const values = await api<MarketIndexQuote[]>(`/api/market-indices${force ? '?refresh=true' : ''}`);
      if (sequence !== indexSequence.current) {
        return { failed: false, degradedCount: 0 };
      }
      const merged = preserveValidQuotes(values, indicesRef.current.data, (item) => item.code);
      const next = { data: merged.items, phase: 'ready' as const, updatedAt: new Date().toISOString() };
      indicesRef.current = next;
      setIndices(next);
      return { failed: false, degradedCount: merged.degradedCount };
    } catch (error) {
      if (sequence !== indexSequence.current) {
        return { failed: false, degradedCount: 0 };
      }
      const next = { ...indicesRef.current, phase: 'error' as const, error: error instanceof Error ? error.message : '市场指数加载失败' };
      indicesRef.current = next;
      setIndices(next);
      return { failed: true, degradedCount: 0 };
    }
  }, []);

  return { indices, indicesRef, loadIndices };
}
