import type { CashReplay, Experiment, Lead } from './decayExperimentModel';

export const phases = { development: '开发段', holdout: '留出段' } as const;
export const parts = {
  cash: '前收未投资', timing: '开盘调仓', buy: '买入当日', carry: '续持', sell: '卖出前隔夜',
  fees: '交易税费', slippage: '成交滑点', excess: '扣费超额',
} as const;
export const intervals = { overnight: '前收至买入开盘', session: '买入开盘至收盘', nextOpen: '买入开盘至次日开盘' };
export const views = { parts: '交易与成本', trend: '趋势', rotation: '行业轮动', entries: '入场时点', stress: '五日影响' };
export type Phase = keyof typeof phases;
export type Part = keyof typeof parts;
export type Stage = 'buy' | 'carry' | 'sell';
export type Interval = keyof typeof intervals;
export type Axis = 'trend' | 'rotation';
export type Bound = 'lower' | 'upper';
export type Detail = { kind: 'parts'; part: Stage; axis: 'band' | 'code'; focus?: string };
export type View =
  | { kind: 'parts'; part: Part; axis?: undefined }
  | Detail
  | { kind: Axis; label?: string }
  | { kind: 'entries'; interval: Interval }
  | { kind: 'stress'; bound: Bound };

export type Blocked = { reason: string };
type Rates = Record<Part | 'net' | 'index' | 'control' | 'gap', number>;
type Entry = Blocked | ({ nextDay: string } & Record<Interval, number>);
export type Stock = {
  code: string; stage: Stage; shares: number; basis: number; gross: number; reference: number; edge: number;
  holdingDay: number; band: string;
  income: number; fees: number; slippage: number; new: boolean; executionOpen: number | null; observation?: Entry;
};
export type Day = {
  signal: string; day: string; opening: number; closing: number; net: number; excess: number; index: number;
  fills: number; missed: number; exposure: number; rates: Rates; stocks: Stock[];
  parts: Record<Exclude<Part, 'excess'>, number>;
  market: Record<Axis, string> & {
    reconstructed?: boolean; reason?: string; rotationReason?: string; trendReason?: string;
    breadth?: number | null; index20?: number | null; entered?: string[];
  };
};
type StageStats = { days: number; stockDays: number; weight: number; perUnit: number | null };
export type Sample = {
  base: string; end: string; days: number; active: number; fills: number; missed: number;
  opening: number; closing: number; net: number; gap: number; pnl: number; benchmark: number; control: number;
  fees: number; slippage: number; excess: number; drawdown: number; exposure: number; mean: Rates;
  stages: Record<Stage, StageStats>; rebuilt: boolean; reconstructed: number; rows: Day[];
  recheck?: { original: [number, number]; historyDays: number; asOf: string } | null;
  details?: Record<Stage, Record<Detail['axis'], Record<string, StageStats & { mean: number }>>>;
  entries: { total: number; paired: number; days: number; missing: Record<string, number>; mean: Record<Interval, number | null> };
};
type Bucket = { days: number; share: number; mean: number | null; contribution: number };
type MarketGroup = Record<Phase, Bucket> & {
  label: string; reason?: string; frequency?: number; within?: number; change: number;
};
export type Market = {
  groups: MarketGroup[]; developmentDays: number; holdoutDays: number; frequency: number | null;
  within: number | null; unmatched: number;
};
type Omitted = Record<Phase, { start: string; end: string; mean: number }> & { delta: number };
export type Stress = { days: number } & Record<Bound, Omitted>;
export type Change = {
  delta: Rates; drag: Part | null; reason: string | null; regimes: Record<Axis, Market>;
  sensitivity: Stress | Blocked; stages: Record<Stage, Blocked | { weight: number; perUnit: number }>;
};
export type Report = Record<Phase, Sample | (Blocked & { cashReplay?: CashReplay | Blocked })> & {
  job: number; family: string; source: 'minute' | 'daily'; asOf: string; minimum: number; minActive: number;
  regimeMinimum: number; comparison: Change | Blocked;
  diagnosis?: Lead; experiment?: Experiment | Blocked;
};

export const phaseKeys = Object.keys(phases) as Phase[];
export const partKeys = Object.keys(parts) as Part[];
export const intervalKeys = Object.keys(intervals) as Interval[];
export const viewKeys = Object.keys(views) as View['kind'][];
export const amount = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const format = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero', useGrouping: false,
});
export function signed(n: number, factor = 1) {
  return format.format(n * factor);
}

export function available(sample: Report[Phase]) {
  return 'reason' in sample ? undefined : sample;
}

export function validReport(data: Report, job: number, family: string, source: Report['source']) {
  if (data.job !== job || data.family !== family || data.source !== source || !data.asOf || !data.comparison) {
    return false;
  }
  for (const key of phaseKeys) {
    const value = data[key];
    if (!value || (!('reason' in value) && !(value.days > 0 && value.rows?.length === value.days &&
      value.rows[0].signal === value.base && value.rows[value.days - 1].day === value.end))) {
      return false;
    }
    const proof = available(value)?.recheck;
    if (proof && (proof.asOf !== data.asOf || !Array.isArray(proof.original) || proof.original.length !== 2 ||
      !proof.original.some(n => n > 0) || ![...proof.original, proof.historyDays].every(n => Number.isInteger(n) && n >= 0))) {
      return false;
    }
  }
  const a = available(data.development), b = available(data.holdout);
  return !('delta' in data.comparison) || (!!a && !!b && a.end < b.base);
}

function entryMean(row: Day, interval: Interval) {
  const moves = row.stocks.flatMap(stock => {
    const item = stock.observation;
    return item && !('reason' in item) ? [item[interval]] : [];
  });
  return moves.length ? moves.reduce((a, b) => a + b, 0) / moves.length : null;
}

export function matches(stock: Stock, view: View) {
  return view.kind === 'parts' && stock.stage === view.part &&
    (!view.axis || !view.focus || stock[view.axis] === view.focus);
}

export function points(sample: Sample, phase: Phase, view: View, change?: Change) {
  let rows = sample.rows;
  if (view.kind === 'parts' && view.axis && view.focus) {
    return rows.flatMap(row => {
      const stocks = row.stocks.filter(stock => matches(stock, view));
      const value = stocks.reduce((sum, stock) => sum + stock.edge, 0) / row.opening;
      return stocks.length ? [{ row, value }] : [];
    });
  }
  if ((view.kind === 'trend' || view.kind === 'rotation') && view.label) {
    rows = rows.filter(r => r.market[view.kind] === view.label);
  }
  if (view.kind === 'entries') {
    rows = rows.filter(r => r.stocks.some(s => s.new));
  }
  if (view.kind === 'stress' && change && 'upper' in change.sensitivity) {
    const block = change.sensitivity[view.bound][phase];
    rows = rows.filter(r => r.day >= block.start && r.day <= block.end);
  }
  return rows.map(row => ({
    row, value: view.kind === 'entries' ? entryMean(row, view.interval) : row.rates[view.kind === 'parts' ? view.part : 'excess'],
  }));
}
