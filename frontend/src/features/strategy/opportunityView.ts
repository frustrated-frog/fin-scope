import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
type NumberOrMissing = number | null | undefined;
export const pct = (x: NumberOrMissing) => (x == null ? '—' : (100 * x).toFixed(2) + '%');
export const num = (x: NumberOrMissing) =>
  x == null ? '—' : x.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
export const labels: Record<string, string> = {
  RUNNING: '运行中',
  PAUSED: '已暂停',
  STOPPED: '已停止',
  OPENED: '已开户',
  RISK_STOP: '风险停止',
  ARCHIVED: '已归档',
};
export type EventRow = {
  id: string;
  at: string;
  title: string;
  url?: string;
  kind: string;
  source?: string;
  beneficiary?: string;
  economics?: string;
  orderAmount?: number;
  annualRevenue?: number;
  orderRevenueRatio?: number;
  sinceEvent?: number;
  peChange?: number;
  amountMultiple?: number;
  impact?: {
    orderAmount?: number | null;
    annualRevenue?: number | null;
    scale?: number | null;
    years: number;
    grossMargin?: number | null;
    netMargin?: number | null;
    contractShare?: number | null;
    ownerShare?: number | null;
    projectedProfit?: number | null;
    annualImpact?: number | null;
    normalProfit?: number | null;
    termYears?: number | null;
    available?: string;
    reason: string;
  };
  updates?: {
    at: string;
    title: string;
    impact: { termYears?: number; annualImpact?: number; projectedProfit?: number; reason: string };
  }[];
  reports?: { id: string; url?: string; title: string; at: string; source?: string }[];
  marketMove?: number;
  sectorMove?: number;
  abnormal?: number;
  eventVolume?: number;
  pricedThrough?: string;
  excerpt?: string;
  day?: string;
  outcome?: { net: number };
};
type Recommendation = {
  code: string;
  action: string;
  weight: number;
  reason: string;
  pricedIn: string;
  invalidation: string;
  replacement: string;
};
type Info = {
  code: string;
  sector: string;
  signal: string;
  price?: number;
  score: number;
  roundTrip?: number;
  lot?: number;
  features: {
    market: number;
    sector5: number;
    breadth: number;
    risk: number;
    pe?: number;
    roe?: number;
    filingDate?: string;
    revenueGrowth?: number;
    profit?: number;
  };
  events: EventRow[];
  cashEdge?: number | null;
  versusHoldings?: { code: string; name: string; delta: number }[];
  estimate: {
    win?: number;
    payoff?: number;
    downside?: number;
    median?: number;
    worst?: number;
    net?: number;
    samples: number;
    horizon: number;
    basis?: string;
  };
};
export type Op = {
  timeline?: { day: string; stage: string; note: string }[];
  account: string;
  code: string;
  name: string;
  stage: string;
  signal?: string;
  holding?: { lots: [string, number][]; cost: number; mark: number };
  order?: {
    side: string;
    quantity?: number;
    maxShares?: number;
    price?: number;
    budget?: number;
    action?: string;
    reason?: string;
    note?: string;
  };
  asOf?: string;
  frozen?: string;
  target?: number;
  reason?: string;
  research?: Info;
  experimental?: Recommendation;
};
type Metric = {
  pairedOpen?: number;
  phase: string;
  group: string;
  mode: string;
  days: number;
  total: number;
  count: number;
  net?: number;
  overnight?: number;
  intraday?: number;
  win?: number;
};
export type Result = {
  exitComparison?: { phase: string; label: string; net: number; dd: number; fees: number; fills: number }[];
  comparison?: {
    version: string;
    phase: string;
    start: string;
    end: string;
    days: number;
    capital: number;
    net: number;
    excess: number;
    dd: number;
    fees: number;
    fills: number;
    corporate: number;
    timing: { complete: boolean; buckets: Record<string, number> };
  }[];
  sessionResearch?: {
    factors?: {
      phase: string;
      label: string;
      days: number;
      ic?: number;
      spread?: number;
      candidates: number;
    }[];
    entries?: { phase: string; mode: string; exit: string; n: number; net?: number; baseline?: number }[];
    families?: {
      key: string;
      phase: string;
      days: number;
      selected: number;
      priced: number;
      net?: number;
      night?: number;
      daypart?: number;
      excess?: number;
    }[];
  };
  economicSummary?: {
    reports: number;
    groups: number;
    projected: number;
    annual: number;
    revisedAnnual?: number;
  };
  eventCount?: number;
  eventGroups?: { kind: string; qualified: boolean; total: number; mature: number; net?: number }[];
  eventLesson?: { model: string; finding: string; limitations: string };
  reference?: { phase: string; net: number; dd: number; fees: number; fills: number }[];
  day?: string;
  dates: string[];
  rows: Op[];
  frames: Record<
    string,
    {
      asOf: string;
      created: string;
      modelError?: string;
      decision?: { market: string; cashReason: string; risks: string; model: string };
    }
  >;
  history: {
    attribution?: Record<
      string,
      {
        net: number;
        overnight: number;
        intraday: number;
        cost: number;
        residual: number;
        reconciled: boolean;
      }
    >;
    start?: string;
    end?: string;
    split?: string;
    metrics?: Metric[];
    events?: EventRow[];
  };
  reversal: {
    day: string;
    code: string;
    name: string;
    rank: number;
    picked: boolean;
    score: number;
    outcome?: { net: number };
  }[];
  lesson?: { model: string; finding: string; limitations: string; nextTest: string; invalidation: string };
  accounts: { id: string; title: string }[];
};
export type Ranking = {
  start?: string;
  end?: string;
  dates: string[];
  days: string[];
  benchmark: number | null;
  rows: {
    id: string;
    title: string;
    state: string;
    release: string;
    days: number;
    net?: number;
    excess?: number | null;
    since?: number | null;
    dd?: number;
    weight?: number | null;
    fees?: number | null;
    beforeFees?: number | null;
    feeRate?: number | null;
    equity?: number[];
    last?: string;
    resumeFrom?: string | null;
    reason?: string;
  }[];
};

export function useView<T>(mode: string, date = '', compareDate = '', rev = 0) {
  const [data, set] = useState<T>();
  const [error, fail] = useState('');
  useEffect(() => {
    const ctrl = new AbortController();
    fail('');
    set(undefined);
    api<T>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      signal: ctrl.signal,
      body: JSON.stringify({ mode, version: 1, date: date || null, compareDate: compareDate || null }),
    })
      .then((v) => {
        if (!ctrl.signal.aborted) {
          set(v);
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(String(e));
        }
      });
    return () => ctrl.abort();
  }, [mode, date, compareDate, rev]);
  return { data, error };
}
