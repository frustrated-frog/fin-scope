import { eras, periods, type Era, type IncomePart, type IncomeReport } from './incomeReport';
import type { Outcome } from './longHorizonReport';

type Scenario = {
  friction: number; delay: number; full: Outcome; leads: boolean; count: number; losses: number; minimum: number;
  pending: number; unresolved: number; gaps: Record<string, number>; wins: Record<string, number>;
};
type Allocation = { code: string; pnl: number; contribution: number; at: string };
type Attribution = { net: number; added: number; omitted: number; shared: number };
export type TimingPart = {
  summary: Record<string, Scenario>; explained: number;
  checks: { accounts: number; accountDays: number; fills: number; priceChecks: number; controls: number };
  attribution: { full: Attribution; annual: Record<string, Attribution>; positive: Allocation[]; negative: Allocation[] };
};
export type OpeningStress = { study: string; digest: string; parts: Record<Era, TimingPart> };

export const delays = [1, 2, 3, 4, 5];
export const keyFor = (cost: number, day: number) => 'cost' + cost + '_day' + day;
const controls: Record<string, string> = { cost1_day1: 'base', cost1_day2: 'delay', cost2_day1: 'friction' };
const same = (a: number, b: number) => Math.abs(a - b) < 1e-8;
const count = (v: number, max: number) => Number.isInteger(v) && v >= 0 && v <= max;

function validScenario(part: IncomePart, funds: string[], row: Scenario, cost: number, day: number) {
  const [first] = part.launches;
  const n = part.launches.length - 1;
  const full = row?.full;
  if (!full || row.friction !== cost || row.delay !== day || row.count !== n ||
      ![full.net, full.drawdown, full.costRate, row.minimum].every(Number.isFinite) ||
      full.drawdown > 0 || full.drawdown < -1 || full.costRate < 0 || full.net <= -1 || row.minimum <= -1 ||
      !count(row.losses, n) || !count(row.pending, n + 1) || !count(row.unresolved, Number.MAX_SAFE_INTEGER) ||
      (row.minimum < 0) !== (row.losses > 0) || !funds.every(k => count(row.wins?.[k], n) &&
        same(row.gaps?.[k], full.net - first.references[k])) ||
      row.leads !== funds.every(k => full.net > first.references[k])) {
    return false;
  }
  const id = controls[keyFor(cost, day)];
  if (!id) {
    return true;
  }
  const base = first.accounts.BALANCED[id];
  const stats = part.summary.rolling.BALANCED[id];
  return same(full.net, base.net) && same(full.drawdown, base.drawdown) && same(full.costRate, base.costRate) &&
    full.fills === base.fills && full.pending === base.pending && row.losses === stats.losses &&
    same(row.minimum, stats.minimum) && row.pending === stats.pending + Number(base.pending > 0) &&
    funds.every(k => row.wins[k] === stats.wins[k]);
}

function validPart(part: IncomePart, value: TimingPart, fund: string, capital: number) {
  if (!value?.checks || !value.summary || !value.attribution?.annual) {
    return false;
  }
  const { checks, summary, attribution, explained } = value;
  const starts = part.launches.length;
  if (checks.accounts !== 10 * starts || checks.controls !== 3 * starts ||
      checks.accountDays !== 10 * part.launches.reduce((s, r) => s + r.days, 0) ||
      !count(checks.fills, Number.MAX_SAFE_INTEGER) || checks.priceChecks !== checks.fills ||
      Object.keys(summary).length !== 10 || ![1, 2].every(cost => delays.every(day =>
        validScenario(part, [fund, '510300'], summary[keyFor(cost, day)], cost, day))) ||
      !count(explained, Object.values(summary).reduce((s, r) => s + r.unresolved, 0))) {
    return false;
  }
  const years = new Set(part.dates.slice(1).map(d => d.slice(0, 4)));
  const effect = summary.cost1_day1.full.net - summary.cost1_day2.full.net;
  const annual = Object.values(attribution.annual);
  const reconciles = (v: Attribution) => !!v && same(v.net, v.added + v.omitted + v.shared);
  return Object.keys(attribution.annual).length === years.size &&
    [...years].every(y => reconciles(attribution.annual[y])) && reconciles(attribution.full) &&
    same(attribution.full.net, effect) && same(annual.reduce((s, a) => s + a.net, 0), effect) &&
    (['positive', 'negative'] as const).every(k => Array.isArray(attribution[k]) && attribution[k].length <= 5 &&
      attribution[k].every(r => /^\d{6}$/.test(r?.code) && part.dates.includes(r.at) &&
        (k === 'positive' ? r.pnl > 0 : r.pnl < 0) && same(r.contribution, r.pnl / capital)));
}

export function validOpeningStudy(data: IncomeReport, stress: OpeningStress) {
  return !!stress?.digest && stress.study === data.digest &&
    eras.every(e => validPart(data.parts[e], stress.parts?.[e], periods[e].fund, data.cases.base.capital));
}
