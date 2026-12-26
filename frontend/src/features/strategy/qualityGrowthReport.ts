import type { CashStarts, Launch, Outcome, Ready, Rule } from './longHorizonReport';

export const qualityNames: Record<string, string> = {
  REPORT: '财报质量成长', NO_CASH: '去掉现金流', DIRECT: '替换盈价比', RECENT: '上月估算', LAGGED: '延迟一月估算',
};
export const gateLabels: Record<string, string> = {
  coverage: '财报覆盖', accounting: '账务核对', full: '全期领先', restart: '近期重启', friction: '双倍摩擦',
  delay: '晚一天成交', starts: '过半起点领先', drawdown: '回撤控制', omitted: '逐年剔除',
};
type Numbers = Record<string, number>;
type QualityBook = Omit<Launch, 'references' | 'accounts'> & {
  accounts: Record<string, Record<string, Outcome & { basisGaps: number }>>;
};
type QualitySignal = {
  day: string; period: string; latest: string | null; months: string[]; matched: number; eligible: number;
  reasons: Numbers; sufficient: boolean; market60: number;
};
export type QualityGrowth = {
  primary: string; version: string; baseline: string; digest: string; target: string; inputDigest: string;
  reviewOf?: string;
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
  const refs = ['EP_ONLY', '512890', '000300', '510300', '510880'];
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
