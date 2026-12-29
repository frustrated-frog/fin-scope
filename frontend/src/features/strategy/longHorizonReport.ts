import { useEffect, useState } from 'react';
import { readAlphaReport, type HorizonSection } from './alphaReportRead';
import type { EquityObservation } from './ExperimentReturnChart';
import type { QualityGrowth } from './qualityGrowthReport';
import type { EarlierReport } from './earlierReport';
import type { IncomeReport } from './incomeReport';
import type { EarningsReport } from './earningsReport';
import type { FactorCatalog } from './factorReport';
import type { Preflight } from './forwardPreflightReport';

export type Phase = 'development' | 'holdout';
type ArchivePoint = {
  start: string; end: string; days: number; capital: number; net: number; benchmark: number; control: number | null;
  fees: number; feeRate: number; fills: number; pending: boolean; exposure: number | null; drawdown: number | null;
  targets?: number | null; distinct?: boolean; sameAs?: number;
};
type ArchiveSummary = {
  distinct?: { count: number; wins: number; longer: number; longerWins: number; noTargets: number };
  count: number; intervals: number; losses: number; idle: number; belowIndex: number; lossesWithoutFees: number;
  pending: number; short: number; medianDays: number | null; medianNet: number | null; medianFees: number | null;
};
export type PriorStudies = {
  summary: Record<Phase, ArchiveSummary>; skipped: number; truncated: boolean; jobLimit: number;
  rows: ({ job: number; family: string; name: string; source: string } & Record<Phase, ArchivePoint>)[];
};
export type Period = {
  start: string; end: string; days: number; offset: number; until: number; benchmark: number;
  passive: number; benchmarkDrawdown: number; passiveDrawdown: number;
};
export type Outcome = {
  net: number; drawdown: number; exposure: number; fills: number; pending: number; costRate: number;
};
type Contributor = { code: string; pnl: number; contribution: number };
type Issue = { day: string; code: string; kind: string; prior?: number; reference?: number; credited?: number; loss?: number };
export type Evaluation = Outcome & {
  opening: number; closing: number; fees: number; slippage: number; receivable: number; turnover: number;
  maxWeight: number; averageHoldings: number; annualized: number | null; counts: Record<string, number>;
  leaders: Contributor[]; laggards: Contributor[]; issues: Issue[];
  stress?: Record<string, Outcome & { capital: number }>;
  matched?: { count: number; median: number; wins: number; low: number; high: number; pending: number };
};
type Rolling = { start: string; end: string; net: number; benchmark: number; excess: number };
export type Rule = {
  key: string; name: string; equity: number[]; signals: number; windows: Record<string, Evaluation>;
  status: { state: string; reasons: string[]; significant: boolean };
  rolling: { count: number; wins: number; aboveGoal: number; worst: Rolling | null; best: Rolling | null; last: Rolling | null };
  test: {
    months: number; iterations: number; block: number;
    mean: number | null; lower: number | null; upper: number | null; p: number | null; adjusted: number | null;
  } | null;
};
export type Study = {
  version: string; capital: number; periods: Record<string, Period>; dates: string[];
  index: number[]; passive: number[]; strategies: Rule[];
  coverage: {
    first: string; last: string; sessions: number; codes: number; stockDays: number; minListed: number; maxListed: number;
    absentAtEnd: number; distributions: number; inputDigest: string;
    valuationCoverage: { day: string; listed: number; missing: number; absentAtEnd: number }[];
  };
};
type ReviewRow = Pick<Outcome, 'net' | 'drawdown' | 'fills' | 'pending'>;
type MarketDays = { days: number; strategy?: number; passive?: number };
export type Supplement = {
  version: string; originalDigest: string; digest: string; proof: string; createdAt: string;
  notices: { code: string; name: string; record: string; ex: string; notice: string;
    cash: number; original: number | null; reference: number; url: string }[];
  strategies: Record<string, {
    windows: Record<string, ReviewRow & { delta: number; basisGaps: number }>;
    dependence: {
      completeThrough: string; completeNet: number; completePassive: number; partialDays: number; partialNet: number;
      partialPassive: number; leaderCount: number; withoutLeaders: number; trackingError: number | null;
      up: MarketDays; down: MarketDays;
    };
  }>;
  challenge: {
    coverage: Record<string, { missing: number; eligible: number; selected: number; missingSelected: number }>;
    months: number;
    variants: Record<string, { changedMonths: number; windows: Record<string, ReviewRow> }>;
  };
};
type StylePair = { correlation: number | null; months: number; wins: number; gap: number; average: number | null };
type FundResult = { net: number; drawdown: number; completeNet: number | null; comparisons: Record<string, StylePair> };
export type StyleFunds = {
  originalDigest: string; digest: string; funds: Record<string, string>; curves: Record<string, number[]>;
  periods: Record<string, { completeThrough: string | null; funds: Record<string, FundResult> }>;
};
type LaunchOutcome = ReviewRow & { costRate: number };
export type Launch = {
  start: string; end: string; signal: string; days: number; kind: 'year' | 'full' | 'holdout';
  accounts: Record<string, Record<string, LaunchOutcome>>; references: Record<string, number>;
};
export type CashStarts = {
  original: string; reviewed: string; styles: string; digest: string; launches: Launch[];
  cases: Record<string, { capital: number; friction: number; delay: number }>;
  summary: Record<string, Record<string, {
    count: number; losses: number; wins: Record<string, number>; minimum: number; maximum: number;
    median: number; pending: number; worstDrawdown: number;
  }>>;
};
type EarningsRow = Outcome & { withoutLeaders: number; missingSelections: number; months: number; basisGaps: number };
export type EarningsInterval = {
  signal: string; start: string; end: string; fund: number; pairedStart: string; pairedFund: number;
  rows: Record<string, EarningsRow>;
};
export type EarningsCheck = {
  baseline: string; target: string; digest: string;
  intervals: { full: EarningsInterval; holdout: EarningsInterval };
};
export type ForwardReview = {
  months: number; through: string; start: string; mode: 'SCORES_VERIFIED' | 'REPLAY_ONLY'; pending: boolean;
  checks: { day: string; state: 'MATCH' | 'MISSING' | 'CHANGED' }[];
  accounts: Launch['accounts']; references: Record<string, number>;
  firstReview: Record<string, Rule['test']> | null;
};
export type ForwardStatus = {
  preflight?: Preflight; preflightError?: string;
  registered: string; digest: string; captured: number; missed: string[];
  rules: { primary: string; secondary: string; target: string; minMonths: number; start: string };
  upcoming: { day: string; start: string; cutoff: string } | null; latest: ForwardReview | null;
};
export type Ready = {
  status: 'READY'; through: string; study: Study; archive?: PriorStudies; createdAt: string; digest: string; proof: string;
  supplement?: Supplement; supplementError?: string;
  styleFunds?: StyleFunds; styleError?: string;
  cashStarts?: CashStarts; startsError?: string;
  forward?: ForwardStatus; forwardError?: string;
  earningsCheck?: EarningsCheck; earningsError?: string;
  qualityGrowth?: QualityGrowth; qualityError?: string;
  earlier?: EarlierReport; earlierError?: string;
  incomeStrength?: IncomeReport; incomeError?: string; incomeDeferred?: boolean;
  earningsBreadth?: EarningsReport; earningsBreadthError?: string; earningsBreadthDeferred?: boolean;
  factorStudies?: FactorCatalog; factorError?: string; factorDeferred?: boolean;
};
type Report = (Ready | { status: 'NOT_RUN'; through: string; archive: PriorStudies }) & { horizonSection?: HorizonSection };

export const phases: Record<string, string> = {
  full: '全期', development: '开发段', validation: '验证段', holdout: '留出段',
};
export const recipes: Record<string, string> = {
  L1: '60 日下行波动越小越好，占三分之二。20 日内最大单日涨幅越小越好，占三分之一。',
  L2: '低下行风险占一半。近五日回落和成交额相对前十五日收缩各占四分之一。',
  L3: '一半采用 L1，另一半比较扣除最近五日后的 55 日涨幅与日收益均方根之比。',
  L4: '一半采用 L1，另一半均分给盈价比和市净率除以市盈率。估值缺失取中性，退市样本的缺失可能抬高结果。',
  DOWNSIDE: 'L1 的对照，只按 60 日下行风险从低到高选股。',
  UNBUFFERED: 'L1 的对照，取消前 40 名老仓优先保留规则，每月重新选股。',
  RECOVERY: '原日频规则。近 60 日涨幅达到 10%，前四日回撤 3% 至 10%，当日收涨且成交额不高于前 20 日均额的 1.2 倍，最长持有 10 个自然日。',
  NO_CONFIRM: '原缩量回调的日频对照，保留回调与量能限制，取消当日收涨条件。',
};
export const states: Record<string, string> = {
  OBSERVE: '可前向观察', EXPLORATORY: '仅探索', REJECT: '暂不采用', CONTROL: '对照组', INCOMPLETE: '样本未齐',
};
export const signed = (v: number, digits = 2) => (v > 0 ? '+' : '') + (v * 100).toFixed(digits);
export const pct = (v: number, digits = 2) => signed(v, digits) + '%';
export const ratio = (v: number) => (v * 100).toFixed(2) + '%';
export const money = (v: number) => v.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
export const tone = (v: number) => v > 0 ? 'lh-up' : v < 0 ? 'lh-down' : undefined;

export function points(study: Study, rule: Rule, period: Period): EquityObservation[] {
  const start = period.offset;
  const capital = rule.equity[start];
  return study.dates.slice(start, period.until + 1).map((at, i) => ({
    at, equity: rule.equity[start + i], benchmark: capital * study.index[start + i] / study.index[start],
    control: capital * study.passive[start + i] / study.passive[start],
  }));
}

function validSupplement(report: Ready, review: Supplement) {
  const study = report.study;
  const periods = Object.keys(study.periods);
  const rows = review.strategies;
  const variants = review.challenge?.variants;
  return review.originalDigest === report.digest && !!review.digest && !!study.periods.holdout &&
    Array.isArray(review.notices) && review.notices.every(n => /^https:\/\//.test(n.url) && n.cash > 0) &&
    !!review.challenge?.coverage && ['MISSING_LOW', 'MISSING_HIGH', 'EP_ONLY', 'ROE_PROXY_ONLY'].every(key =>
      periods.every(id => Number.isFinite(variants?.[key]?.windows?.[id]?.net))) &&
    !!rows?.L1 && !!rows?.L4 && study.strategies.some(r => r.key === 'L4') &&
    study.strategies.every(r => {
      const check = rows[r.key];
      const d = check?.dependence;
      return d?.up && d.down && Number.isFinite(d.completeNet) && Number.isFinite(d.withoutLeaders) &&
        Math.abs((1 + d.completeNet) * (1 + d.partialNet) - 1 - r.windows.holdout.net) < .000001 &&
        periods.every(id => {
          const row = check.windows?.[id];
          return Number.isFinite(row?.net) && Math.abs(row.net - r.windows[id].net - row.delta) < .000001;
        });
    });
}

function validStyles(report: Ready, styles: StyleFunds) {
  const study = report.study;
  return styles.originalDigest === report.digest && ['510880', '512890'].every(code => {
    const curve = styles.curves?.[code];
    return !!styles.funds?.[code] && curve?.length === study.dates.length && curve.every(v => Number.isFinite(v) && v > 0) &&
      Object.entries(study.periods).every(([key, period]) => {
        const fund = styles.periods?.[key]?.funds?.[code];
        return fund && Math.abs(fund.net - (curve[period.until] / curve[period.offset] - 1)) < .000001 &&
          study.strategies.every(r => Math.abs(fund.comparisons?.[r.key]?.gap - r.windows[key].net + fund.net) < .000001);
      });
  });
}

function validLaunches(report: Ready, starts: CashStarts) {
  if (starts.original !== report.digest || starts.reviewed !== report.supplement?.digest ||
      starts.styles !== report.styleFunds?.digest || !Array.isArray(starts.launches)) {
    return false;
  }
  const rows = starts.launches;
  const months = new Set(rows.filter(r => r.kind === 'year').map(r => r.start.slice(0, 7)));
  const keys = ['DOWNSIDE', 'L1', 'L4', 'EP_ONLY'];
  const cases = ['base', 'delay', 'friction', 'smaller', 'larger'];
  const codes = ['000300', '510300', '510880', '512890'];
  return months.size > 0 && rows.length === months.size + 2 && rows[0].kind === 'full' && rows[1].kind === 'holdout' &&
    keys.every(key => cases.every(id => {
      const stats = starts.summary?.[key]?.[id];
      return starts.cases?.[id]?.capital > 0 && stats?.count === months.size &&
        codes.every(code => Number.isFinite(stats.wins?.[code]));
    })) && rows.every(r => {
      const offset = report.study.dates.indexOf(r.signal);
      return offset >= 0 && report.study.dates[offset + 1] === r.start && report.study.dates[offset + r.days] === r.end &&
        codes.every(code => Number.isFinite(r.references?.[code])) &&
        keys.every(key => cases.every(id => Number.isFinite(r.accounts?.[key]?.[id]?.net)));
    });
}

function valid(report: Report, offline = false, section?: HorizonSection) {
  if (!report || (report.horizonSection && report.horizonSection !== section)) {
    return false;
  }
  const needsArchive = !report.horizonSection || section === 'archive' || report.status === 'NOT_RUN';
  if (needsArchive && (!report.archive?.summary?.holdout || !Array.isArray(report.archive.rows))) {
    return false;
  }
  if (report.status === 'NOT_RUN') {
    return true;
  }
  const s = report.study;
  if (!s?.periods?.full || (!offline && !s.periods.holdout) || !s.strategies?.length || !s.coverage
      || !s.dates?.length || s.dates[s.dates.length - 1] !== report.through || !report.digest || !report.proof) {
    return false;
  }
  const complete = (values: number[]) => values?.length === s.dates.length &&
    values.every(n => Number.isFinite(n) && n > 0);
  const windows = Object.entries(s.periods);
  return complete(s.index) && complete(s.passive) && windows.every(([, w]) =>
    w.offset >= 0 && w.offset < w.until && w.days === w.until - w.offset &&
    s.dates[w.offset + 1] === w.start && s.dates[w.until] === w.end) &&
    s.strategies.every(r => complete(r.equity) && r.status && r.rolling &&
      windows.every(([id, period]) => {
        const row = r.windows?.[id];
        return row?.counts && Array.isArray(row.issues) && Number.isFinite(row.net) &&
          Math.abs(row.net - (r.equity[period.until] / r.equity[period.offset] - 1)) < .000001;
      })) && (!report.supplement || validSupplement(report, report.supplement)) &&
    (!report.styleFunds || validStyles(report, report.styleFunds)) &&
    (!report.cashStarts || validLaunches(report, report.cashStarts));
}

export function useHorizonReport(snapshot: Ready | undefined, view: string) {
  const [version, refresh] = useState(0);
  const [state, setState] = useState<{ section?: HorizonSection; report?: Report; error?: string }>({});
  const direct = view === 'factors' && !snapshot;
  const section = snapshot || direct ? undefined :
    view === 'quality' || view === 'earlier' || view === 'archive' ? view : 'overview';
  useEffect(() => {
    if (direct) {
      return;
    }
    if (snapshot) {
      if (valid(snapshot, true)) {
        setState({ report: { ...snapshot, incomeDeferred: false, earningsBreadthDeferred: false, factorDeferred: false } });
      } else {
        setState({ error: '离线快照不完整。' });
      }
      return;
    }
    if (!section) {
      return;
    }
    const request = new AbortController();
    setState({ section });
    const timer = window.setTimeout(() => {
      request.abort();
      setState({ section, error: '读取超时，请检查行情服务后重试。' });
    }, 20000);
    readAlphaReport<Report>({ mode: 'longHorizon', horizonSection: section }, request.signal).then(report => {
      if (!request.signal.aborted) {
        if (!valid(report, false, section)) {
          throw new Error('研究结果与净值日期不一致，已停止展示。');
        }
        setState({ section, report });
      }
    }).catch(error => {
      if (!request.signal.aborted) {
        setState({ section, error: error instanceof Error ? error.message : '无法读取跨年检验结果。' });
      }
    }).finally(() => window.clearTimeout(timer));
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [version, snapshot, direct, section]);
  const current = !direct && state.section === section ? state : {};
  return { ...current, direct, version, reload: () => refresh(n => n + 1) };
}
