import type { CashStarts, Launch, Outcome, Ready, Rule } from './longHorizonReport';

export const qualityNames: Record<string, string> = {
  REPORT: '财报质量成长', NO_CASH: '去掉现金流', DIRECT: '替换盈价比', RECENT: '上月估算', LAGGED: '延迟一月估算',
};
export const followupNames: Record<string, string> = {
  LOCK: '保留缺数股名次', LOCK_NO_CASH: '保留名次去现金流', CASH_VETO: '现金流筛查',
};
export const allNames: Record<string, string> = { ...qualityNames, ...followupNames };
export const supplementCases = [
  ['LOCK-REPORT', '保留名次对首轮主规则'], ['LOCK-EP_ONLY', '保留名次对原组合'],
  ['LOCK-512890', '保留名次对基金'], ['LOCK-LOCK_NO_CASH', '保留名次对去现金流'],
  ['CASH_VETO-EP_ONLY', '现金流筛查对原组合'], ['CASH_VETO-512890', '现金流筛查对基金'],
];
export const gateLabels: Record<string, string> = {
  coverage: '财报覆盖', accounting: '账务核对', full: '全期领先', restart: '近期重启', friction: '双倍摩擦',
  delay: '晚一天成交', starts: '过半起点领先', drawdown: '回撤控制', omitted: '逐年剔除',
};
type Numbers = Record<string, number>;
type Difference = { added: number; omitted: number; shared: number; net: number };
type Contribution = { code: string; name: string | null; at: string; pnl: number; contribution: number };
export type Attribution = {
  followup: string; parent: string; digest: string;
  rows: Record<string, { full: Difference; annual: Record<string, Difference>; costSaving: number;
    distribution: number; positive: Contribution[]; negative: Contribution[] }>;
};
export type Followup = Pick<QualityGrowth, 'launches' | 'years' | 'comparison' | 'checks' | 'selections' | 'curves'> & {
  version: string; parent: string; digest: string; rolling: CashStarts['summary']; excluded: Record<string, Numbers>;
  signals: { day: string; raw: Record<string, { top20: number; top40: number }>; vetoed: number }[];
};
type QualityBook = Omit<Launch, 'references' | 'accounts'> & {
  accounts: Record<string, Record<string, Outcome & { basisGaps: number }>>;
};
export const stressPairs = {
  positive: ['POS_CASH', 'POS_EP'], negative: ['NEG_CASH', 'NEG_EP'], statements: ['STATEMENTS', 'EP_ONLY'],
} as const;
export type StressGroup = keyof typeof stressPairs;
export type CashStress = {
  version: string; digest: string; attribution: string; more: number; vetoed: number;
  launches: QualityBook[]; changed: Numbers; excluded: { positive: string[]; negative: string[] };
  checks: { accounts: number; accountDays: number; fills: number };
  summary: Record<StressGroup, Record<string, {
    count: number; wins: number; losses: number; peerLosses: number; pending: number;
  }>>;
};
type QualitySignal = {
  day: string; period: string; latest: string | null; months: string[]; matched: number; eligible: number;
  reasons: Numbers; sufficient: boolean; market60: number;
};
export type QualityGrowth = {
  primary: string; version: string; baseline: string; digest: string; target: string; inputDigest: string;
  reviewOf?: string;
  followup?: Followup; attribution?: Attribution; cashStress?: CashStress; diagnosticError?: string;
  cashReview?: {
    original: string; before: { full: Numbers; holdout: Numbers }; changed: number; pendingBefore: number; pendingAfter: number;
    notices: { code: string; name: string; ex: string; cash: number; url: string }[];
  };
  curves: Record<string, number[]>; launches: QualityBook[]; signals: QualitySignal[];
  years: { year: string; start: string; end: string; nets: Numbers; omitted: Numbers }[];
  checks: { accounts: number; accountDays: number; fills: number };
  inputs: Record<string, { parts: number; rows: number; first: string; last: string }>;
  selections: Record<string, { total: number; missing: number; changed: number; changedPeer: number }>;
  summary: {
    coverage: { signals: number; eligible: number; matched: number; minimum: number; poorest: string;
      insufficient: number; reasons: Numbers };
    rolling: CashStarts['summary']; eligible: boolean; gates: Record<string, boolean>;
  };
  comparison: {
    months: number; tests: Record<string, NonNullable<Rule['test']>>;
    states: Record<string, { months: number; means: Record<string, number | null> }>;
  };
};

export function pairedStarts(data: QualityGrowth, baseline: CashStarts): CashStarts {
  const launches = data.launches.map((row, i) => {
    const { accounts, references } = baseline.launches[i];
    return { ...row, accounts: { ...row.accounts, EP_ONLY: accounts.EP_ONLY }, references };
  });
  return { ...baseline, digest: data.digest, summary: data.summary.rolling, launches };
}

export function supplemental(data: QualityGrowth): QualityGrowth {
  const other = data.followup!;
  return { ...data, curves: { ...other.curves, EP_ONLY: data.curves.EP_ONLY },
    launches: other.launches, selections: other.selections, years: other.years, comparison: other.comparison,
    summary: { ...data.summary, rolling: other.rolling }, checks: other.checks, digest: other.digest, cashReview: undefined };
}

function validSection(row: QualitySignal) {
  return row?.eligible > 0 && row.matched >= 0 && row.reasons &&
    row.eligible === row.matched + Object.values(row.reasons).reduce((a, b) => a + b, 0) &&
    row.sufficient === (row.matched >= 100 && row.matched * 2 >= row.eligible) &&
    (row.matched === 0 || (!!row.latest && row.latest < row.day)) &&
    row.period < row.day && Array.isArray(row.months) && row.months.length === 4 &&
    row.months.every(day => day < row.day);
}

export function validQuality(data: QualityGrowth, baseline: CashStarts, report: Ready) {
  const count = baseline.launches.length;
  const rules = Object.keys(qualityNames);
  const dates = report.study.dates;
  const coverage = data.summary?.coverage;
  const gates = data.summary?.gates;
  const comparison = data.comparison;
  const cases = ['base', 'friction', 'delay', 'smaller', 'larger'];
  const family = [...rules.flatMap(k => [k + '-EP_ONLY', k + '-512890']), 'REPORT-NO_CASH', 'RECENT-LAGGED'];
  if (data.version !== 'quality-growth-v1' || !data.digest || !data.inputDigest || data.primary !== 'REPORT' ||
      data.target !== '512890' || baseline.digest !== data.baseline || !coverage || !gates || !comparison ||
      data.checks?.accounts !== count * rules.length * cases.length || !Number.isFinite(data.checks.fills) ||
      !Array.isArray(data.launches) || data.launches.length !== count || count < 3 ||
      !Array.isArray(data.signals) || !data.signals.length || data.signals.length !== coverage.signals ||
      !Array.isArray(data.years) || !data.years.length || !report.styleFunds?.curves?.['512890'] ||
      !['income', 'cash', 'ratios'].every(k => data.inputs?.[k]?.parts > 0 && data.inputs[k].rows > 0)) {
    return false;
  }
  const signals = dates.filter((day, i) => dates[i + 1] && day.slice(0, 7) !== dates[i + 1].slice(0, 7));
  const cash = data.cashReview;
  if ((data.reviewOf || cash) && (!cash || cash.original !== data.reviewOf || !data.reviewOf ||
      !Array.isArray(cash.notices) || cash.notices.length !== 2 || !cash.notices.every(n =>
        n?.url?.startsWith('https://static.cninfo.com.cn/') && n.cash > 0) ||
      !rules.every(k => Number.isFinite(cash.before?.full?.[k]) && Number.isFinite(cash.before?.holdout?.[k])))) {
    return false;
  }
  if (signals.length !== data.signals.length || !data.signals.every((s, i) => validSection(s) && s.day === signals[i]) ||
      data.signals.reduce((sum, s) => sum + s.eligible, 0) !== coverage.eligible ||
      data.signals.reduce((sum, s) => sum + s.matched, 0) !== coverage.matched ||
      !Object.keys(gateLabels).every(key => typeof gates[key] === 'boolean') ||
      data.summary.eligible !== Object.keys(gateLabels).every(key => gates[key]) ||
      !family.every(id => comparison.tests?.[id]?.months === comparison.months) ||
      !['up', 'down'].every(k => comparison.states?.[k]?.months >= 0 && comparison.states[k].means) ||
      comparison.states.up.months + comparison.states.down.months !== comparison.months) {
    return false;
  }
  const curves = [...rules, 'EP_ONLY'];
  return validBooks(data, baseline, report, rules, curves);
}

function validBooks(data: QualityGrowth, baseline: CashStarts, report: Ready, rules: string[], curves: string[]) {
  const dates = report.study.dates;
  const cases = ['base', 'friction', 'delay', 'smaller', 'larger'];
  const count = baseline.launches.length;
  const refs = ['EP_ONLY', '512890', '000300', '510300', '510880'];
  return data.launches.every((row, i) => {
    const ref = baseline.launches[i];
    return row?.kind === ref.kind && row.start === ref.start && row.signal === ref.signal && row.end === ref.end &&
      row.days === ref.days && rules.every(k => cases.every(id => {
        const item = row.accounts?.[k]?.[id];
        return item && [item.net, item.pending, item.costRate, item.drawdown, item.basisGaps, item.fills].every(Number.isFinite);
      }));
  }) && curves.every(key => {
    const curve = data.curves?.[key];
    const book = key === 'EP_ONLY' ? baseline.launches[0] : data.launches[0];
    return Array.isArray(curve) && curve.length === dates.length && curve.every(v => v > 0 && Number.isFinite(v)) &&
      curve[0] === report.study.capital && Math.abs(curve[curve.length - 1] / curve[0] - 1 - book.accounts[key].base.net) < 1e-8;
  }) && rules.every(k => data.selections?.[k]?.total > 0 && cases.every(id => {
    const r = data.summary.rolling?.[k]?.[id];
    return r?.count === count - 2 && refs.every(code => Number.isInteger(r.wins?.[code]));
  })) && data.years.every(y => [...curves, '512890'].every(k =>
    Number.isFinite(y?.nets?.[k]) && Number.isFinite(y?.omitted?.[k])));
}

export function validFollowup(data: QualityGrowth, baseline: CashStarts, report: Ready) {
  const f = data.followup;
  const rules = Object.keys(followupNames);
  if (!f || !data.cashReview || !f.digest || f.parent !== data.digest || f.version !== 'quality-order-v1' ||
      !Array.isArray(f.signals) || f.signals.length !== data.signals.length ||
      !Array.isArray(f.launches) || f.launches.length !== data.launches.length ||
      f.checks?.accounts !== f.launches.length * rules.length * 5 ||
      !Array.isArray(f.years) || f.years.length !== data.years.length ||
      !f.years.every((row, i) => row?.year === data.years[i].year &&
        row.start === data.years[i].start && row.end === data.years[i].end) ||
      f.comparison?.months !== data.comparison.months ||
      !['up', 'down'].every(k => f.comparison.states?.[k]?.months >= 0 && f.comparison.states[k].means) ||
      f.comparison.states.up.months + f.comparison.states.down.months !== f.comparison.months ||
      !supplementCases.every(([k]) => f.comparison.tests?.[k]?.months === f.comparison.months)) {
    return false;
  }
  const names = ['REPORT', 'EP_ONLY', ...rules];
  return f.signals.every((s, i) => s?.day === data.signals[i].day && Number.isInteger(s.vetoed) &&
    s.vetoed >= 0 && s.vetoed <= data.signals[i].matched &&
    names.every(k => Number.isInteger(s.raw?.[k]?.top20) && Number.isInteger(s.raw?.[k]?.top40) &&
      s.raw[k].top20 >= 0 && s.raw[k].top20 <= 20 && s.raw[k].top20 <= s.raw[k].top40 && s.raw[k].top40 <= 40) &&
    ['LOCK', 'LOCK_NO_CASH'].every(k => s.raw[k].top20 === s.raw.EP_ONLY.top20 && s.raw[k].top40 === s.raw.EP_ONLY.top40)) &&
    names.every(k => f.excluded?.[k] && Object.values(f.excluded[k]).reduce((a, b) => a + b, 0) === f.selections?.[k]?.missing &&
      f.selections[k].total === data.selections.REPORT.total && f.selections[k].missing <= f.selections[k].total) &&
    ['EP_ONLY', 'REPORT'].every(k => f.selections[k].missing === data.selections[k]?.missing &&
      f.selections[k].changed === data.selections[k]?.changed) &&
    validBooks(supplemental(data), baseline, report, rules, [...rules, 'EP_ONLY']);
}

function validSum(part: Difference) {
  return part && Math.abs(part.added + part.omitted + part.shared - part.net) < 1e-8;
}

export function validAttribution(data: QualityGrowth) {
  const { attribution: audit, followup: extra } = data;
  if (!audit || !audit.digest || !extra || audit.parent !== data.digest || audit.followup !== extra.digest) {
    return false;
  }
  const ep = data.curves.EP_ONLY;
  return Object.keys(allNames).every(key => {
    const row = audit.rows?.[key];
    const path = data.curves[key] ?? extra.curves[key];
    const gap = (path[path.length - 1] - ep[ep.length - 1]) / ep[0];
    return validSum(row?.full) && Math.abs(row.full.net - gap) < 1e-8 &&
      row.annual && Object.keys(row.annual).length === data.years.length &&
      data.years.every(y => validSum(row.annual[y.year])) &&
      Math.abs(Object.values(row.annual).reduce((total, y) => total + y.net, 0) - gap) < 1e-8 &&
      Number.isFinite(row.distribution) && Number.isFinite(row.costSaving) &&
      [row.positive, row.negative].every((items, i) => Array.isArray(items) && items.length <= 5 && items.every(r =>
        typeof r?.code === 'string' && typeof r.at === 'string' && (i ? r.pnl < 0 : r.pnl > 0) &&
        Number.isFinite(r.pnl) && Math.abs(r.pnl / ep[0] - r.contribution) < 1e-8));
  });
}

export function validStress(data: QualityGrowth) {
  const s = data.cashStress;
  const contributions = data.attribution?.rows.CASH_VETO;
  const rules = Object.values(stressPairs).flat().filter(k => k !== 'EP_ONLY');
  const count = data.launches.length;
  const cases = ['base', 'friction', 'delay', 'smaller', 'larger'];
  if (!s || !contributions || !s.digest || s.attribution !== data.attribution?.digest ||
      s.version !== 'cash-stress-v1' || !Array.isArray(s.launches) || s.launches.length !== 2 ||
      !Number.isInteger(s.vetoed) || s.vetoed < 0 || s.vetoed > s.more ||
      s.more !== (data.summary.coverage.reasons.noEstimate ?? 0) ||
      s.checks?.accounts !== count * rules.length * cases.length || !Number.isInteger(s.checks.fills)) {
    return false;
  }
  for (const side of ['positive', 'negative'] as const) {
    const codes = s.excluded?.[side];
    if (!Array.isArray(codes) || codes.length !== 3 || !codes.every((c, i) => c === contributions[side][i]?.code)) {
      return false;
    }
  }
  return s.launches.every((book, i) => {
    const ref = data.launches[i];
    return book?.kind === ref.kind && book.start === ref.start && book.end === ref.end &&
      book.signal === ref.signal && book.days === ref.days && rules.every(k =>
        Number.isInteger(s.changed?.[k]) && s.changed[k] >= 0 && cases.every(id => {
          const item = book.accounts?.[k]?.[id];
          return item && [item.net, item.drawdown, item.pending].every(Number.isFinite);
        }));
  }) && (Object.keys(stressPairs) as StressGroup[]).every(group => cases.every(id => {
    const stats = s.summary?.[group]?.[id];
    return stats?.count === count - 2 && Number.isInteger(stats.pending) && stats.pending >= 0 && stats.pending <= count &&
      [stats.losses, stats.peerLosses, stats.wins].every(v => Number.isInteger(v) && v >= 0 && v <= stats.count);
  }));
}
