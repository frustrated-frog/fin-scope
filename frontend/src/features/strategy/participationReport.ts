import type { StartingMode } from './annualWindowReturns';
import type { AnnualRisk } from './annualRiskReport';
import { eras, periods, type Era, type IncomePart, type IncomeReport } from './incomeReport';
import type { Outcome } from './longHorizonReport';

export const rules: Record<string, string> = {
  BALANCED: '原三项等权', ADAPT: '换股＋减仓', UP_BETA: '仅强时换股',
  CUT: '仅弱时减仓', BETA: '始终按 β 选股', STATIC: '固定中档预算',
};
export const conditions: Record<string, string> = {
  up: '上涨月多赚', down: '非上涨月不落后', drawdown: '回撤缩小', base: '标准成本领先',
  friction: '双倍摩擦领先', delay: '延后一天领先', majority: '多数起点领先',
  data: '无待核估值或权益', significant: '校正后显著改善',
};
export const legs: Record<string, string> = {
  tracking: '宽基与指数差', style: '红利与宽基差', holdings: '持股相对红利',
  cash: '现金', receivable: '应收红利', fees: '交易费用', slippage: '开盘滑点',
};
export const states = {
  strongUp: '强后上涨', strongDown: '强后未涨', weakUp: '弱后上涨', weakDown: '弱后未涨',
};
export const scenarios: Record<string, string> = {
  base: '标准成本', friction: '双倍摩擦', delay: '延后一天', smaller: '10 万元', larger: '100 万元',
};
export type State = keyof typeof states;
type Values = Record<string, number>;
type Dates = { start: string; end: string };
export type Sample = { nets: Values; effects: Record<string, Values> };
export type Month = Dates & Sample & { market60: number };
type Stats = { count: number; means: Values; wins: Values; lagWithStyle: number; interaction: number | null };
type Test = { months: number; iterations: number; block: number; mean: number; lower: number; upper: number;
  p: number | null; adjusted: number | null };
type Year = { count: number; losses: number; wins: Values; goals: number; worst: number; best: number };
export type ParticipationPart = {
  full: Record<string, Record<string, Outcome>>;
  references: Values;
  checks: Values;
  effects: Record<string, { effects: Values }>;
  months: Month[];
  regimes: Record<State | 'up' | 'down', Stats>;
  windows: (Dates & Record<StartingMode, Sample>)[];
  annual: Record<string, Record<StartingMode, Year>>;
  exposure: Record<'strong' | 'weak', { days: number; beta: Values }>;
  linked: Dates & { original: number; candidate: number; effects: Record<State, number> };
  tests: Record<string, Test>;
  gates: Record<string, boolean>;
  risk: Record<string, Values>;
};
export type Participation = {
  annualRisk?: AnnualRisk; annualRiskError?: string;
  digest: string; study: string; version: string; replay: string; audit: string; parts: Record<Era, ParticipationPart>;
  notices: { digest: string; rights: Values; affected: number; ordersChanged: number;
    full: { credited: number; before: Outcome; after: Outcome } };
};

export function stateOf(row: Month): State {
  if (row.market60 >= 0) {
    return row.nets['000300'] > 0 ? 'strongUp' : 'strongDown';
  }
  return row.nets['000300'] > 0 ? 'weakUp' : 'weakDown';
}

const same = (x: number, y: number) => Number.isFinite(x) && Math.abs(x - y) < 1e-8;
const focus = ['BALANCED', 'ADAPT'];
const keys = Object.keys(rules);

function differences({ BALANCED, UP_BETA, CUT, ADAPT }: Values) {
  const stock = UP_BETA - BALANCED;
  const budget = CUT - BALANCED;
  const both = ADAPT - BALANCED;
  return { stock, budget, interaction: both - stock - budget, both, vsStock: ADAPT - UP_BETA, vsBudget: ADAPT - CUT };
}

export function monthlyDifferences({ months, regimes }: ParticipationPart) {
  const means = Object.fromEntries(['BALANCED', 'UP_BETA', 'CUT', 'ADAPT'].map(key =>
    [key, months.reduce((sum, m) => sum + m.nets[key], 0) / months.length]));
  const labels = { up: '指数上涨', down: '指数未涨', ...states };
  const groups = (Object.keys(labels) as (keyof typeof labels)[]).map(key => {
    const group = regimes[key];
    return { label: labels[key], count: group.count, effects: group.count ? differences(group.means) : null };
  });
  return [{ label: '全部完整月', count: months.length, effects: differences(means) }, ...groups];
}

function validEffects({ nets, effects }: Sample, fund: string) {
  return focus.every(k => {
    const v = effects?.[k];
    return v && Object.keys(legs).every(leg => Number.isFinite(v[leg])) && v.fees <= 0 && v.slippage <= 0 &&
      same(v.style, nets[fund] - nets['510300']) && same(v.tracking, nets['510300'] - nets['000300']) &&
      same(Object.keys(legs).reduce((total, leg) => total + v[leg], 0), nets[k] - nets['000300']);
  });
}

function validPeriods(p: ParticipationPart, source: IncomePart, era: Era) {
  const { months, fund } = periods[era];
  const { dates, launches } = source;
  const positions = new Map(dates.map((d, i) => [d, i]));
  const refs = ['000300', '510300', fund];
  if (!Array.isArray(p.months) || p.months.length !== months || !Array.isArray(p.windows) ||
      p.windows.length !== launches.length - 1 || p.linked?.end !== p.months[months - 1]?.end ||
      p.linked?.start !== launches[0].start || !p.months.every((r, i) => {
        const a = i ? positions.get(p.months[i - 1].end)! : 0;
        const b = positions.get(r?.end)!;
        return r?.start === dates[a + 1] && b > a && dates[b].slice(0, 7) === r.start.slice(0, 7) &&
          dates[b + 1]?.slice(0, 7) !== r.end.slice(0, 7) && Number.isFinite(r.market60) &&
          keys.every(k => Number.isFinite(r.nets?.[k]) && r.nets[k] > -1) && validEffects(r, fund) &&
          [...refs, 'BALANCED'].every(k => same(r.nets[k], source.nav[k][b] / source.nav[k][a] - 1));
      })) {
    return false;
  }
  return p.windows.every((w, i) => {
    const row = launches[i + 1];
    return w?.start === row.start && w.end === row.end && validEffects(w.carry, fund) && validEffects(w.cash, fund) &&
      refs.every(k => same(w.carry.nets[k], row.references[k]) && same(w.cash.nets[k], row.references[k])) &&
      same(w.cash.nets.BALANCED, row.accounts.BALANCED.base.net) &&
      keys.every(k => Number.isFinite(w.cash.nets[k]) &&
        same(w.carry.nets[k], p.months.slice(i, i + 12).reduce((v, m) => v * (1 + m.nets[k]), 1) - 1));
  });
}

function validComparison(p: ParticipationPart, source: IncomePart, era: Era) {
  const { months, fund } = periods[era];
  const peers = [...keys.filter(k => k !== 'ADAPT'), '510300', fund];
  const first = source.launches[0];
  const totals = p.checks;
  if (!totals || totals.fills !== totals.priceChecks || totals.accounts !== source.launches.length * 30 ||
      totals.controls !== source.launches.length * 5 || !Object.keys(conditions).every(k => typeof p.gates?.[k] === 'boolean') ||
      !['000300', fund, '510300'].every(k => same(p.references?.[k], first.references[k])) ||
      !keys.every(k => Object.keys(scenarios).every(s => {
        const v = p.full?.[k]?.[s];
        return v && [v.net, v.drawdown, v.exposure, v.pending, v.costRate].every(Number.isFinite) &&
          v.drawdown <= 0 && v.drawdown >= -1 && v.net > -1 && v.exposure >= 0 && v.exposure <= 1 &&
          (k !== 'BALANCED' || same(v.net, first.accounts[k][s].net));
      }))) {
    return false;
  }
  const values = Object.fromEntries(focus.map(k => [k, p.full[k].base.net]));
  const effects = Object.fromEntries(focus.map(k => [k, p.effects[k].effects]));
  if (!validEffects({ nets: { ...values, ...p.references }, effects }, fund) ||
      !same(Object.values(p.linked.effects).reduce((s, v) => s + v, 0), p.linked.candidate - p.linked.original)) {
    return false;
  }
  return peers.every(k => {
    const t = p.tests?.[k];
    return t?.months === months && t.iterations === 10000 && t.block === 3 && t.lower <= t.upper &&
      same(t.mean, p.months.reduce((s, m) => s + m.nets.ADAPT - m.nets[k], 0) / months) &&
      (t.adjusted === null ? t.p === null : t.p !== null && t.p >= 0 && t.p <= t.adjusted && t.adjusted <= 1);
  });
}

function validBreakdown(p: ParticipationPart, fund: string) {
  const { months, regimes, linked, risk, annual, windows, gates } = p;
  const groups = Object.keys(states) as State[];
  const cells = { strongUp: 0, weakUp: 0, strongDown: 0, weakDown: 0 };
  let prior = 1;
  let future = 1 + linked.original;
  for (const month of months) {
    const { ADAPT, BALANCED } = month.nets;
    future /= 1 + BALANCED;
    cells[stateOf(month)] += prior * (ADAPT - BALANCED) * future;
    prior *= 1 + ADAPT;
  }
  if (!same(future, 1) || !same(prior, 1 + linked.candidate) || !groups.every(k => same(cells[k], linked.effects[k])) ||
      !['strong', 'weak'].every(k => {
        const { days, beta } = p.exposure[k as 'strong' | 'weak'];
        return days >= 0 && (days < 2 || focus.every(rule => Number.isFinite(beta[rule])));
      })) {
    return false;
  }
  for (const k of [...groups, 'up', 'down'] as const) {
    const rows = months.filter(r => k === 'up' ? r.nets['000300'] > 0 :
      k === 'down' ? r.nets['000300'] <= 0 : stateOf(r) === k);
    const g = regimes[k];
    if (rows.length ? g.interaction === null || !same(g.interaction, differences(g.means).interaction)
      : g.interaction !== null) {
      return false;
    }
    if (g.count !== rows.length || rows.length && ![...keys, '000300', fund, '510300'].every(rule =>
      same(g.means[rule], rows.reduce((s, m) => s + m.nets[rule], 0) / rows.length))) {
      return false;
    }
  }
  const { up, down } = regimes;
  const original = p.full.BALANCED;
  const candidate = p.full.ADAPT;
  const test = p.tests.BALANCED;
  const wins = annual.ADAPT.cash.wins;
  if (gates.up !== (up.count > 0 && up.means.ADAPT > up.means.BALANCED) ||
      gates.down !== (down.count > 0 && down.means.ADAPT >= down.means.BALANCED) ||
      gates.drawdown !== (candidate.base.drawdown > original.base.drawdown) ||
      gates.significant !== (test.adjusted !== null && test.adjusted < .05 && test.mean > 0) ||
      gates.data !== (risk.ADAPT.pending === 0) ||
      gates.majority !== ['BALANCED', fund, '510300'].every(k => wins[k] * 2 > windows.length) ||
      !['base', 'friction', 'delay'].every(s => gates[s] === (candidate[s].net >
        Math.max(original[s].net, p.references[fund], p.references['510300'])))) {
    return false;
  }
  return keys.every(k => (['cash', 'carry'] as const).every(mode => {
    const stat = annual[k][mode];
    const gaps = windows.map(w => w[mode].nets[k] - w[mode].nets['000300']);
    return stat.count === windows.length && stat.losses === windows.filter(w => w[mode].nets[k] < 0).length &&
      stat.goals === gaps.filter(v => v >= .5).length && same(stat.worst, Math.min(...gaps)) &&
      ['BALANCED', '000300', '510300', fund].every(ref =>
        stat.wins[ref] === windows.filter(w => w[mode].nets[k] > w[mode].nets[ref]).length);
  }));
}

export function validParticipation(data: IncomeReport) {
  const study = data.participation;
  if (!study || study.version !== 'participation-v1' || study.study !== data.digest ||
      !study.digest || !study.replay || !study.audit || !study.notices?.digest) {
    return false;
  }
  try {
    return eras.every(e => validPeriods(study.parts[e], data.parts[e], e) &&
      validComparison(study.parts[e], data.parts[e], e) && validBreakdown(study.parts[e], periods[e].fund));
  } catch (error) {
    if (error instanceof TypeError) {
      return false;
    }
    throw error;
  }
}
