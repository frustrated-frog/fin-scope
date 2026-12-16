import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';

export const spans = [1, 3, 5, 15, 30];
type Value = number | null;
type Item = {
  code: string; name: string; before: Value; rank: Value; multiple: Value;
  upBefore: Value; upNow: Value; counterpart: string | null;
};
export type Signal = Item & { time: string; phase: string; move: number; related?: string[] };
export type Row = Item & {
  price: number; daily: number; moves: Value[]; amount: Value; phase: string | null; excess: Value;
};
type Source = { name: string; expected: number; ready: number; oldest: string; newest: string; missing: string[] };
export type Panel = {
  day: string | null; target: string; asOf: string | null; sampledAt: string; session: string;
  span: number; ranked: number; sources: Source[]; rows: Row[]; signals: Signal[]; warnings: string[];
};
export type Trace = { day: string; code: string; previous: number; times: string[]; prices: number[]; amounts: Value[] };
export const minute = (s: string) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3, 5));
export const slot = (m: number) => m - (m > 690 ? 660 : 570);
export const clock = (m: number) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
export const wall = (i: number) => i + (i > 120 ? 660 : 570);
export const typeOf = (code: string) => code.startsWith('bk_') ? '行业' : code.startsWith('hs_') ? '自选' : '指数';
export const sign = (n?: Value) => !n ? '' : n > 0 ? 'ml-up' : 'ml-down';
export const pct = (n?: Value, suffix = '%') => n == null ? '—' : (n > 0 ? '+' : '') + n.toFixed(n && Math.abs(n) < .005 ? 4 : 2) + suffix;
export const cash = (n?: Value) => n == null ? '—' : n >= 1e8 ? (n / 1e8).toFixed(2) + ' 亿' :
  n >= 1e4 ? (n / 1e4).toFixed(1) + ' 万' : n.toFixed(0) + ' 元';
export const ratio = (n: Value) => n == null ? '—' : n.toFixed(2) + '×';

export function useLiveData<T>(path: string, revision: string) {
  const [state, setState] = useState<{ path?: string; data?: T; error?: string }>({});
  useEffect(() => {
    if (!path) {
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      try {
        const data = await api<T>('/api/market-live' + path, { signal });
        if (!signal.aborted) {
          setState({ path, data });
        }
      } catch (e) {
        if (!signal.aborted) {
          setState(old => ({ path, data: old.path === path ? old.data : undefined,
            error: e instanceof Error ? e.message : '行情读取失败' }));
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [path, revision]);
  return path === state.path ? state : {};
}
