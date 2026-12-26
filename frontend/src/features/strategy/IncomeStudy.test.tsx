import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import { readAlphaReport } from './alphaReportRead';
import { annualSummary, annualWindows } from './annualWindowReturns';
import { IncomeStudy } from './IncomeStudy';
import { eras, incomeRules, peers, periods, validIncome, type Era, type IncomeReport } from './incomeReport';
import { delays, keyFor, validOpeningStudy, type OpeningStress } from './incomeTimingReport';
import type { Ready } from './longHorizonReport';

vi.mock('./alphaReportRead', () => ({ readAlphaReport: vi.fn() }));
beforeEach(() => vi.mocked(readAlphaReport).mockReset());

const scenarios = ['base', 'delay', 'friction', 'smaller', 'larger'];
const rules = Object.keys(incomeRules);

function fixture() {
  function part(era: Era) {
    const { months, start, end, cuts } = periods[era];
    const dates = [era === 'past' ? '2013-01-31' : era === 'middle' ? '2019-03-29' : '2021-12-31'];
    for (let i = 0; i < months; i++) {
      const d = new Date(start + 'T00:00:00Z');
      d.setUTCMonth(d.getUTCMonth() + i);
      dates.push(d.toISOString().slice(0, 10));
    }
    dates.push(end);
    const funds = ['000300', '510300', '510880', ...(era === 'past' ? [] : ['512890'])];
    const keys = [...funds, ...rules];
    const numbers = Object.fromEntries(keys.map(k => [k, 0]));
    const nav = Object.fromEntries(keys.map(k => [k, dates.map(() => 250000)]));
    const series = (value: object) => Object.fromEntries(rules.map(k =>
      [k, Object.fromEntries(scenarios.map(s => [s, structuredClone(value)]))]));
    const outcome = { net: 0, drawdown: 0, pending: 0, costRate: .03, fills: 1 };
    const count = months - 11;
    const launches = Array.from({ length: count + 1 }, (_, i) => {
      const a = i ? i - 1 : 0;
      const b = !i || (i === count && era !== 'latest') ? dates.length - 1 : i + 11;
      return { kind: i ? 'year' : 'full', signal: dates[a], start: dates[a + 1], end: dates[b],
        days: b - a, references: Object.fromEntries(funds.map(k => [k, 0])), accounts: series(outcome) };
    });
    const stats = { losses: 0, median: 0, minimum: 0, pending: 0, count, wins: numbers, worstDrawdown: 0 };
    const mark = { net: 0, drawdown: 0, peak: dates[0], trough: dates[1], recovery: null };
    const tests = Object.fromEntries(peers(era).map(key => ['BALANCED-' + key,
      { months, block: 3, iterations: 10000, mean: .01, lower: -.01, upper: .03, adjusted: .78 }]));
    const summary = {
      pending: numbers, passed: false, omitted: numbers, fundDrawdown: numbers, rolling: series(stats),
      coverage: { minimum: 230, eligible: 4000, complete: 3300, payers: 2700, missing: 1 },
      gates: { base: false, friction: false, delay: false, majority: false, drawdown: true, data: true },
    };
    const liquidity = Object.fromEntries(rules.map(k => [k, {
      full: { endShare: 0, maxShare: .03, maxDay: dates[3], maxCount: 1, staleDays: 3, longDays: 0, duration: 3,
        scenarios: { book: mark, zero: mark, discount: mark } },
      rolling: { count, stale: 1, ending: 0, book: stats, discount: stats, zero: stats },
    }]));
    const effects = Object.fromEntries(rules.slice(1).map(k => [k, { full: { net: 0, added: .1, shared: 0, omitted: -.1 } }]));
    const audit = { effects, changes: numbers, review: { original: numbers, scores: 1, changed: 4, unresolvedBefore: 2,
      unresolvedAfter: 0, pendingBefore: 4, pendingAfter: 0 },
      prefixes: dates.slice(1, cuts + 1).map((through, i) => ({ through, signals: i + 1, paths: 25 })) };
    return { summary, liquidity, launches, dates, audit, nav, comparison: { months, tests }, events: {},
      years: [{ year: start.slice(0, 4), start, end, nets: numbers }],
      checks: { priceChecks: 2000, fills: 2000, accounts: launches.length * 25, ticks: 0, dualLimits: 0, haltBonus: 0 },
      selections: Object.fromEntries(rules.map(k => [k, { paid: 60, total: 80 }])) };
  }
  return {
    digest: 'income', reviewOf: 'original', primary: 'BALANCED', version: 'income-strength-v1',
    auditDigest: 'audit', liquidityDigest: 'risk', cases: Object.fromEntries(scenarios.map(k => [k, { capital: 250000 }])),
    parts: Object.fromEntries(eras.map(k => [k, part(k)])),
  } as unknown as IncomeReport;
}

test('a changed period, missing account, inconsistent outcome or tampered gate fails closed', () => {
  const data = fixture();
  expect(validIncome(data)).toBe(true);
  const changes: ((v: IncomeReport) => void)[] = [
    d => { d.parts.latest.launches[48].end = '2026-12-25'; },
    d => { delete d.parts.latest.launches[0].accounts.RAW.delay; },
    d => { d.parts.past.summary.rolling.INCOME.delay.wins.BALANCED = 1; },
    d => { d.parts.middle.summary.gates.majority = true; },
    d => { d.parts.latest.audit.effects.QUIET.full.added = .2; },
    d => { d.parts.past.liquidity.BALANCED.full.scenarios.book = { ...d.parts.past.liquidity.BALANCED.full.scenarios.book, net: .7 }; },
    d => { d.parts.middle.nav.BALANCED.pop(); },
    d => { d.parts.past.audit.prefixes.pop(); },
    d => { d.parts.latest.comparison.tests['BALANCED-512890'].block = 2; },
  ];
  for (const mutate of changes) {
    const copy = structuredClone(data);
    mutate(copy);
    expect(validIncome(copy)).toBe(false);
  }
});

test('the matrix, start grid, role-specific comparisons, risk and attribution share the selected rule and period', async () => {
  const user = userEvent.setup();
  render(<IncomeStudy report={{ incomeStrength: fixture() } as Ready} />);
  expect(screen.getByText(/2022-01-04 至 2026-12-25/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /仅防御 2013–2019/ }));
  expect(screen.getByText(/2013-02-01 至 2019-03-29/)).toBeInTheDocument();
  expect(screen.getByLabelText('分红组合规则')).toHaveValue('QUIET');
  await user.click(screen.getByRole('button', { name: '起点与成本' }));
  const peer = screen.getByLabelText('多起点参照');
  expect(peer).toHaveValue('510880');
  expect(within(peer).queryByText(/原组合|512890/)).not.toBeInTheDocument();
  await user.selectOptions(peer, 'BALANCED');
  await user.selectOptions(screen.getByLabelText('多起点规则'), 'RAW');
  await user.click(screen.getByRole('button', { name: '回撤与停牌' }));
  expect(screen.getByRole('heading', { name: '改用原始强度 · 无成交持仓' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '归因与检验' }));
  expect(screen.getByText(/三项等权减改用原始强度/)).toBeInTheDocument();
  expect(screen.getByText(/74 个完整月/)).toBeInTheDocument();
  expect(readAlphaReport).not.toHaveBeenCalled();
});

test('fetch the optional study only when deferred and reject a different source even if data is valid', async () => {
  const report = { incomeDeferred: true, through: '2026-12-25', digest: 'current', styleFunds: { digest: 'fund' } } as Ready;
  const response = { status: 'READY', through: report.through, baseline: report.digest, styles: 'fund', incomeStrength: fixture() };
  vi.mocked(readAlphaReport).mockResolvedValueOnce({ ...response, styles: 'other' }).mockResolvedValueOnce(response);
  const { rerender } = render(<IncomeStudy report={report} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('版本不匹配');
  rerender(<IncomeStudy report={{ ...report }} />);
  expect(await screen.findByRole('table', { name: '分红与强度分段表现' })).toBeInTheDocument();
  expect(readAlphaReport).toHaveBeenLastCalledWith({ mode: 'longHorizonIncome' }, expect.any(AbortSignal));
  expect(readAlphaReport).toHaveBeenCalledTimes(2);
});

function appendix(data: IncomeReport): OpeningStress {
  const parts = Object.fromEntries(eras.map(era => {
    const { launches, dates } = data.parts[era];
    const fund = periods[era].fund;
    const summary = Object.fromEntries([1, 2].flatMap(cost => delays.map(delay => {
      const net = cost === 2 && delay === 3 ? .00012 : 0;
      const full = { ...launches[0].accounts.BALANCED.base, net, exposure: .92 };
      return [keyFor(cost, delay), {
        friction: cost, delay, full, leads: net > 0, count: launches.length - 1, losses: 0, minimum: 0, pending: 0,
        unresolved: 0, gaps: { [fund]: net, '510300': net }, wins: { [fund]: 0, '510300': 0 },
      }];
    })));
    const full = { net: 0, shared: 0, added: 0, omitted: 0 };
    const annual = Object.fromEntries(dates.slice(1).map(d => [d.slice(0, 4), { ...full }]));
    return [era, { summary, explained: 0, attribution: { full, annual, positive: [], negative: [] },
      checks: { accounts: launches.length * 10, controls: launches.length * 3, fills: 40, priceChecks: 40,
        accountDays: launches.reduce((s, r) => s + r.days, 0) * 10 } }];
  }));
  return { study: data.digest, digest: 'timing', parts: { past: parts.past, middle: parts.middle, latest: parts.latest } };
}

test('all opening delays use the same period and controls, and only the optional tab fails on bad evidence', async () => {
  const user = userEvent.setup();
  const data = fixture();
  const stress = appendix(data);
  expect(validOpeningStudy(data, stress)).toBe(true);
  const changes: ((a: OpeningStress) => void)[] = [
    a => { a.study = 'old'; },
    a => { a.parts.middle.checks.controls--; },
    a => { a.parts.latest.summary.cost1_day2.full.drawdown = -.1; },
    a => { a.parts.latest.summary.cost1_day5.gaps['512890'] = -.1; },
    a => { a.parts.past.attribution.annual['2014'].net = .3; },
    a => { a.parts.middle.explained = 1; },
    a => { delete a.parts.latest.summary.cost2_day4; },
  ];
  for (const alter of changes) {
    const changed = structuredClone(stress);
    alter(changed);
    expect(validOpeningStudy(data, changed)).toBe(false);
  }
  const report = (openingStress?: OpeningStress) => ({ incomeStrength: { ...data, openingStress } } as Ready);
  const { rerender } = render(<IncomeStudy report={report()} />);
  await user.selectOptions(screen.getByLabelText('分红组合规则'), 'RAW');
  await user.click(screen.getByRole('button', { name: '时点压力' }));
  expect(screen.getByRole('status')).toHaveTextContent('暂无开盘');
  rerender(<IncomeStudy report={report(stress)} />);
  expect(screen.queryByLabelText('分红组合规则')).not.toBeInTheDocument();
  const grid = screen.getByRole('table', { name: '双倍佣金与滑点开盘日对照' });
  expect(within(grid).getAllByRole('row')).toHaveLength(6);
  expect(within(grid).getByRole('cell', { name: '+0.012' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '2013–2019' }));
  expect(screen.getByText(/风格 510880/)).toBeInTheDocument();
  rerender(<IncomeStudy report={report({ ...stress, study: 'wrong' })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('暂停展示该附件');
  await user.click(screen.getByRole('button', { name: '三段表现' }));
  expect(screen.getByLabelText('分红组合规则')).toHaveValue('RAW');
  expect(screen.getByRole('table', { name: '分红与强度分段表现' })).toBeInTheDocument();
});

test('yearly as-of returns include the signal close, local peak and exact goal, with no partial final month', () => {
  const part = fixture().parts.latest;
  const first = part.launches[1];
  const dates = part.dates;
  const path = part.nav.BALANCED;
  path[1] = 125000;
  path[dates.indexOf(first.end)] = 375000;
  path[path.length - 1] = 5000000;
  first.accounts.BALANCED.base = { net: -.1, drawdown: -.12, costRate: .02, fills: 4, pending: 1 };
  const rows = annualWindows(part, 'BALANCED', '512890');
  expect(rows).toHaveLength(48);
  expect(rows[47].end.slice(0, 7)).toBe('2026-11');
  expect(rows[0].carry).toEqual({ net: .5, excess: .5, style: .5, drawdown: -.5 });
  expect(rows[0].cash.drawdown).toBe(-.12);
  expect(rows[0].cashPending).toBe(true);
  expect(annualSummary(rows.slice(0, 1), 'carry').goals).toBe(1);
  const two = rows.slice(0, 2);
  two[0].cash.excess = .1;
  two[1].cash.excess = .4999999;
  expect(annualSummary(two, 'cash')).toMatchObject({ losses: 1, wins: 2, relativeOnly: 1, goals: 0, low: 0, high: 1 });
  expect(annualSummary(two, 'cash').mid).toBeCloseTo(.29999995);
  expect(annualSummary(rows.slice(2, 5), 'cash')).toMatchObject({ wins: 0, style: 0, mid: 0 });
});

test('rolling years keep the chosen window across starting modes and only display one era of bars', async () => {
  const user = userEvent.setup();
  const data = fixture();
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  await user.click(screen.getByRole('button', { name: '滚动一年' }));
  const chart = screen.getByRole('group', { name: /各月起点滚动/ });
  const chooser = screen.getByLabelText('滚动窗口起点');
  expect(screen.getByText(/0 \/ 133/)).toBeInTheDocument();
  expect(within(chart).getAllByRole('button')).toHaveLength(48);
  expect(chooser).toHaveValue(data.parts.latest.launches[48].start);
  const bars = within(chart).getAllByRole('button');
  await user.click(bars[3]);
  await user.keyboard('{ArrowRight}');
  expect(bars[4]).toHaveFocus();
  expect(chooser).toHaveValue(data.parts.latest.launches[5].start);
  await user.click(screen.getByRole('button', { name: '空仓重启' }));
  expect(bars[4]).toHaveAttribute('aria-pressed', 'true');
  await user.click(screen.getByRole('button', { name: '查看 2013–2019 滚动一年' }));
  expect(within(chart).getAllByRole('button')).toHaveLength(63);
  expect(screen.getByText('比 510880 / 点')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '最低差' }));
  expect(chooser).toHaveValue(data.parts.past.launches[1].start);
  await user.click(screen.getByRole('button', { name: '最近满一年' }));
  expect(chooser).toHaveValue(data.parts.past.launches[63].start);
});
