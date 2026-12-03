import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';

export interface AlphaHistory {
  phase: string;
  start: string;
  end: string;
  capital: number;
  net: number;
  excess: number;
  dd: number;
  fills: number;
  fees: number;
}
export interface AlphaVersion {
  revision?: number;
  id: string;
  title: string;
  rationale: string;
  rule: string;
  days: number;
  stop: number;
  date?: string;
  model?: string;
  prediction?: string;
  falsifier?: string;
  accounts: string[];
  status: string;
  history: AlphaHistory[];
  reference: AlphaHistory[];
}
interface AlphaOrder {
  code: string;
  name: string;
  side: string;
  note: string;
  reason?: string;
  action?: string;
  quantity?: number;
  maxShares?: number;
  price?: number;
  fee?: number;
  budget?: number;
  openingQuotes?: { source: string; host: string; requestedAt: string; receivedAt: string; latestBar?: string; result: string }[];
}
export interface AlphaSession {
  day: string;
  asOf?: string;
  frozen?: string;
  status: string;
  reason?: string;
  model?: string;
  coverage?: { covered: boolean; events: number };
  issues?: Record<string, number>;
  candidates: { code: string; sector?: string; name?: string; signal: string }[];
  orders: AlphaOrder[];
}
export interface AlphaAccount {
  id: string;
  strategy: string;
  title: string;
  first: string;
  state: string;
  management: string;
  lifecycle?: string;
  receivable?: number;
  capital: number;
  cash: number;
  fees: number;
  fills: number;
  equity: number;
  holdings: {
    code: string;
    name: string;
    shares: number;
    cost: number;
    mark: number;
    since: string;
    pnl: number;
  }[];
  sessions: AlphaSession[];
  curve: { day: string; net: number; index: number; stale?: string[]; rights?: string[]; halted?: boolean }[];
}
interface Registry {
  running?: number;
  versions: AlphaVersion[];
  accounts: AlphaAccount[];
}
export function useAlphaCatalog() {
  const [data, setData] = useState<Registry>({ versions: [], accounts: [] });
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    async function load() {
      try {
        const result = await api<Registry>('/api/quant/paper/versions/desk-studies', {
          method: 'POST',
          body: JSON.stringify({ mode: 'alphaRegistry', version: 1 }),
          signal: ctrl.signal,
        });
        if (!Array.isArray(result?.accounts) || !Array.isArray(result.versions)) {
          throw new Error('策略登记信息不可用');
        }
        if (!ctrl.signal.aborted) {
          setData(result);
          setError('');
        }
      } catch (e) {
        if (!ctrl.signal.aborted) {
          setError(e instanceof Error ? e.message : '研究账户读取失败');
        }
      }
      if (!ctrl.signal.aborted) {
        timer = window.setTimeout(load, 60000);
      }
    }
    void load();
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [attempt]);
  return { ...data, error, refresh: () => setAttempt((n) => n + 1) };
}
export function studyUrl(v: AlphaVersion) {
  if(v.revision===2){return '?agentView=strategy&quantTab=opportunities';}
  const query = new URLSearchParams({ agentView: 'strategy', quantTab: 'alphaResearch', alphaStudy: v.id });
  if (v.date) {
    query.set('proposalDay', v.date);
  }
  return '?' + query;
}
export const liveUrl = (id: string) =>
  '?' + new URLSearchParams({ agentView: 'strategy', quantTab: 'paper', alphaAccount: id });
