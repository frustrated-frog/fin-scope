import type { OpeningStress } from './incomeTimingReport';
import type { Participation } from './participationReport';
import type { CashStarts, Launch } from './longHorizonReport';
import type { QualityGrowth } from './qualityGrowthReport';

export const eras = ['past', 'middle', 'latest'] as const;
export type Era = typeof eras[number];
export const periods = {
  past: { label: '2013–2019', start: '2013-02-01', end: '2019-03-29', fund: '510880', months: 74, cuts: 8 },
  middle: { label: '2019–2021', start: '2019-04-01', end: '2021-12-31', fund: '512890', months: 33, cuts: 2 },
  latest: { label: '2022–2026', start: '2022-01-04', end: '2026-12-25', fund: '512890', months: 59, cuts: 4 },
};
export const incomeRules: Record<string, string> = {
  BALANCED: '三项等权', INCOME: '分红与防御', STRENGTH: '强度与防御', RAW: '改用原始强度', QUIET: '仅防御',
};
export const peers = (era: Era) => [periods[era].fund, '510300', ...Object.keys(incomeRules).slice(1)];
export const markNames: Record<string, string> = { book: '账面', discount: '无成交打八折', zero: '无成交按零' };
export const conditions: Record<string, string> = {
  base: '全期收益', friction: '双倍摩擦', delay: '延后一天', majority: '过半起点', drawdown: '风格回撤', data: '数据与估值',
};
type Numbers = Record<string, number>;
type Decline = { net: number; drawdown: number; peak: string; trough: string; recovery: string | null };
type RollingStress = { losses: number; minimum: number; worstDrawdown: number; wins: Numbers };
type Sensitivity = {
  full: { staleDays: number; duration: number; longDays: number; maxShare: number; maxDay: string | null; maxCount: number;
    endCount: number; endShare: number; scenarios: Record<string, Decline> };
  rolling: { count: number; ending: number; stale: number; book: RollingStress; discount: RollingStress; zero: RollingStress };
};
type Audit = {
  prefixes: { through: string; paths: number; signals: number }[];
  review: { original: Numbers; scores: number; changed: number; unresolvedBefore: number; unresolvedAfter: number;
    pendingBefore: number; pendingAfter: number };
  changes: Numbers; effects: Record<string, { full: { net: number; added: number; omitted: number; shared: number } }>;
};
export type IncomePart = Pick<QualityGrowth, 'years' | 'comparison'> & {
  dates: string[]; nav: Record<string, number[]>; launches: Launch[]; audit: Audit; events: Numbers;
  checks: QualityGrowth['checks'] & { priceChecks: number; ticks: number; dualLimits: number; haltBonus: number };
  selections: Record<string, { total: number; paid: number }>;
  summary: { rolling: CashStarts['summary']; pending: Numbers; passed: boolean; gates: Record<string, boolean>;
    coverage: { minimum: number; payers: number; complete: number; eligible: number; missing: number };
    fundDrawdown: Numbers; omitted: Numbers };
  liquidity: Record<string, Sensitivity>;
};
export type IncomeReport = {
  version: string; digest: string; reviewOf: string; primary: string; auditDigest: string; liquidityDigest: string;
  cases: CashStarts['cases']; parts: Record<Era, IncomePart>;
  openingStress?: OpeningStress; timingError?: string;
  participation?: Participation; participationError?: string;
};
const rules = Object.keys(incomeRules);
const scenarios = ['base', 'delay', 'friction', 'smaller', 'larger'];
const equal = (a: number, b: number) => Math.abs(a - b) < 1e-7;

function validMarkets(part: IncomePart, era: Era, funds: string[]) {
  const { start, end, months, cuts } = periods[era];
  const { nav, dates, launches, audit } = part;
  const keys = [...funds, ...rules];
  if (!Array.isArray(dates) || dates[1] !== start || dates[dates.length - 1] !== end ||
      !dates.every((v, i) => typeof v === 'string' && (!i || v > dates[i - 1])) ||
      !Array.isArray(launches) || launches.length !== months - 10 ||
      !keys.every(k => Array.isArray(nav?.[k]) && nav[k].length === dates.length && nav[k].every(v => v > 0 && Number.isFinite(v))) ||
      !Array.isArray(part.years) || !part.years.length || !part.years.every(y => y?.year && keys.every(k => Number.isFinite(y.nets?.[k]))) ||
      part.checks?.accounts !== 25 * launches.length || part.checks.priceChecks !== part.checks.fills || !part.events ||
      ![part.checks.fills, part.checks.dualLimits, part.checks.ticks, part.checks.haltBonus].every(Number.isFinite) ||
      !audit?.review || !Array.isArray(audit.prefixes) || audit.prefixes.length !== cuts ||
      !audit.prefixes.every(c => c?.paths === 25 && dates.includes(c.through) && c.signals > 0) ||
      part.comparison?.months !== months || !peers(era).every(k => {
        const test = part.comparison.tests?.['BALANCED-' + k];
        return test?.months === months && test.iterations === 10000 && test.block === 3 && (test.adjusted === null ||
          ([test.mean, test.lower, test.upper, test.adjusted].every(Number.isFinite) && test.adjusted >= 0 && test.adjusted <= 1));
      })) {
    return false;
  }
  const ends = dates.flatMap((d, i) => i < dates.length - 1 && d.slice(0, 7) !== dates[i + 1].slice(0, 7) ? [i] : []);
  if (era !== 'latest') {
    ends.push(dates.length - 1);
  }
  return ends.length === months + 1 && launches.every((r, i) => {
    const a = i ? ends[i - 1] : 0;
    const b = i ? ends[i + 11] : dates.length - 1;
    return r?.kind === (i ? 'year' : 'full') && r.days === b - a && r.start === dates[a + 1] &&
      r.signal === dates[a] && r.end === dates[b] && funds.every(k => equal(r.references?.[k], nav[k][b] / nav[k][a] - 1)) &&
      rules.every(k => scenarios.every(s => {
        const v = r.accounts?.[k]?.[s];
        return v && [v.net, v.costRate, v.drawdown, v.pending, v.fills].every(Number.isFinite);
      }));
  });
}

function validRule(part: IncomePart, rule: string, funds: string[]) {
  const { launches, nav, summary, audit } = part;
  const main = launches[0].accounts;
  const windows = launches.slice(1);
  const outcome = main[rule].base;
  const effect = audit.effects?.[rule]?.full;
  const risk = part.liquidity?.[rule];
  const book = risk?.full?.scenarios?.book;
  const seats = part.selections?.[rule];
  if (!book || !seats || !(seats.paid >= 0 && seats.total >= seats.paid) ||
      !equal(nav[rule][nav[rule].length - 1] / nav[rule][0] - 1, outcome.net) ||
      !equal(book.net, outcome.net) || !equal(book.drawdown, outcome.drawdown) ||
      !Number.isFinite(audit.review.original?.[rule]) || !Number.isFinite(audit.changes?.[rule]) ||
      risk.rolling?.count !== windows.length || ![risk.full.maxShare, risk.full.endShare, risk.full.staleDays,
        risk.full.duration, risk.full.longDays, risk.rolling.ending, risk.rolling.stale,
        summary.pending?.[rule], summary.omitted?.[rule]].every(Number.isFinite) ||
      !(['book', 'discount', 'zero'] as const).every(k => {
        const v = risk.full.scenarios[k];
        const w = risk.rolling[k];
        return v && w && [v.net, v.drawdown, w.minimum, w.losses, w.worstDrawdown,
          w.wins?.['510300'], w.wins?.[funds[funds.length - 1]]].every(Number.isFinite) &&
          part.dates.includes(v.peak) && part.dates.includes(v.trough);
      }) || (rule !== 'BALANCED' && (!effect || !equal(effect.net, main.BALANCED.base.net - outcome.net) ||
        !equal(effect.net, effect.added + effect.omitted + effect.shared)))) {
    return false;
  }
  return scenarios.every(s => {
    const stats = summary.rolling?.[rule]?.[s];
    return stats?.count === windows.length && [stats.minimum, stats.median].every(Number.isFinite) &&
      stats.losses === windows.filter(r => r.accounts[rule][s].net < 0).length &&
      stats.pending === windows.filter(r => r.accounts[rule][s].pending > 0).length &&
      [...funds, 'BALANCED'].every(k => stats.wins?.[k] === windows.filter(r =>
        r.accounts[rule][s].net > (k === 'BALANCED' ? r.accounts.BALANCED[s].net : r.references[k])).length);
  });
}

function validPart(part: IncomePart, era: Era) {
  const { fund } = periods[era];
  const funds = ['000300', '510300', '510880', ...(era === 'past' ? [] : ['512890'])];
  if (!part?.summary?.coverage || !validMarkets(part, era, funds) || !rules.every(k => validRule(part, k, funds))) {
    return false;
  }
  const { summary, launches } = part;
  const full = launches[0];
  const group = full.accounts.BALANCED;
  const stats = summary.rolling.BALANCED.base;
  const targets = [fund, '510300'];
  const beats = (s: string) => targets.every(k => group[s].net > full.references[k]);
  const gates: Record<string, boolean> = {
    base: beats('base'), friction: beats('friction'), delay: beats('delay'),
    majority: targets.every(k => stats.wins[k] * 2 > stats.count),
    drawdown: group.base.drawdown >= summary.fundDrawdown?.[fund],
    data: summary.coverage.minimum >= 100 && summary.pending?.BALANCED === 0,
  };
  return [summary.fundDrawdown?.[fund], summary.fundDrawdown?.['510300'], summary.coverage.minimum,
    summary.coverage.payers, summary.coverage.missing].every(Number.isFinite) && summary.coverage.complete > 0 &&
    summary.coverage.complete <= summary.coverage.eligible &&
    Object.keys(conditions).every(k => summary.gates?.[k] === gates[k]) &&
    summary.passed === Object.values(gates).every(Boolean);
}

export function validIncome(data: IncomeReport) {
  return data.version === 'income-strength-v1' && data.primary === 'BALANCED' && !!data.digest && !!data.reviewOf &&
    !!data.auditDigest && !!data.liquidityDigest && scenarios.every(k => data.cases?.[k]?.capital > 0) &&
    eras.every(k => validPart(data.parts?.[k], k));
}
