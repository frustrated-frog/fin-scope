import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import { readAlphaReport } from './alphaReportRead';
import { annualRiskCsv } from './annualRiskCsv';
import { annualSummary, annualWindows } from './annualWindowReturns';
import { compareRisk, validAnnualRisk, type AnnualRisk } from './annualRiskReport';
import { IncomeStudy } from './IncomeStudy';
import { eras, incomeRules, peers, periods, validIncome, type Era, type IncomeReport } from './incomeReport';
import { delays, keyFor, validOpeningStudy, type OpeningStress } from './incomeTimingReport';
import type { Ready } from './longHorizonReport';
import { legs, monthlyDifferences, rules as switchRules, validParticipation, type Participation } from './participationReport';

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

function participationFixture(data: IncomeReport): Participation {
  function part(era: Era) {
    const { fund, months: n } = periods[era];
    const { dates, launches } = data.parts[era];
    const refs = [fund, '000300', '510300'];
    const names = Object.keys(switchRules);
    const all = Object.fromEntries([...names, ...refs].map(k => [k, 0]));
    const effects = Object.fromEntries(Object.keys(legs).map(k => [k, 0]));
    const flat = { nets: all, effects: { ADAPT: effects, BALANCED: effects } };
    const months = Array.from({ length: n }, (_, i) => ({
      ...flat, start: dates[i + 1], end: i === n - 1 && era !== 'latest' ? periods[era].end : dates[i + 1],
      market60: i % 2 === 0 ? 0 : -.01,
    }));
    const windows = launches.slice(1).map(row => ({ start: row.start, end: row.end, cash: flat, carry: flat }));
    const outcome = { net: 0, exposure: .9, drawdown: -.1, costRate: .025, pending: 0, fills: 100 };
    const full = Object.fromEntries(names.map(k => [k, Object.fromEntries(scenarios.map(s =>
      [s, { ...outcome, net: k === 'ADAPT' && s === 'friction' ? -.1234 : 0 }]))]));
    const stats = { count: windows.length, wins: all, goals: 0, losses: 0, worst: 0 };
    const cell = (count: number) => ({ count, means: count ? all : {}, wins: all, lagWithStyle: 0,
      interaction: count ? 0 : null });
    const peers = [...names.filter(k => k !== 'ADAPT'), '510300', fund];
    const test = { months: n, iterations: 10000, block: 3, mean: 0, lower: 0, upper: 0, p: null, adjusted: null };
    return {
      full, months, windows, references: all, effects: { ADAPT: { effects }, BALANCED: { effects } },
      risk: { ADAPT: { pending: 0, longGaps: 0 } },
      checks: { accounts: launches.length * 30, controls: launches.length * 5, fills: 99, priceChecks: 99 },
      regimes: { up: cell(0), down: cell(n), strongUp: cell(0), weakUp: cell(0),
        strongDown: cell(Math.ceil(n / 2)), weakDown: cell(Math.floor(n / 2)) },
      exposure: { strong: { days: 15, beta: all }, weak: { days: 14, beta: all } },
      gates: { up: false, down: true, drawdown: false, data: true, majority: false, base: false,
        delay: false, friction: false, significant: false },
      tests: Object.fromEntries(peers.map(k => [k, test])),
      annual: Object.fromEntries(names.map(k => [k, { carry: stats, cash: stats }])),
      linked: { start: months[0].start, end: months[n - 1].end, original: 0, candidate: 0,
        effects: { strongUp: 0, weakUp: 0, strongDown: 0, weakDown: 0 } },
    };
  }
  return {
    version: 'participation-v1', digest: 'summary', audit: 'prefixes', replay: 'a'.repeat(64), study: data.digest,
    parts: Object.fromEntries(eras.map(k => [k, part(k)])),
    notices: { digest: 'supplement', rights: {}, affected: 25, ordersChanged: 18,
      full: { credited: 116, before: { net: .1 }, after: { net: .09 } } },
  } as unknown as Participation;
}

test('monthly participation keeps the regime, keyboard cursor, yearly attribution and scenarios aligned', async () => {
  const data = fixture();
  data.participation = participationFixture(data);
  const user = userEvent.setup();
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  const click = (name: string) => user.click(screen.getByRole('button', { name }));
  await click('行情参与');
  const selector = screen.getByRole('combobox', { name: '查看完整月份' });
  expect(selector.querySelectorAll('option')).toHaveLength(59);
  expect(screen.getByRole('button', { name: '强后上涨 0 个月' })).toBeDisabled();
  expect(screen.getByLabelText('上涨月与红利风格对照')).toHaveTextContent('指数未涨的 59 个月');
  await click('弱后未涨 29 个月');
  const bars = within(screen.getByRole('group', { name: /按月份查看/ })).getAllByRole('button');
  expect(bars[1]).toHaveAttribute('aria-pressed', 'true');
  await user.click(bars[1]);
  await user.keyboard('{ArrowRight}');
  expect(bars[2]).toHaveFocus();
  expect(selector).toHaveValue(data.participation.parts.latest.months[2].end);
  await click('全期归因');
  expect(screen.getByRole('heading', { name: '2022-01-04 至 2026-12-25' })).toBeVisible();
  await click('2013–2019');
  expect(screen.getByRole('combobox', { name: '查看完整月份' }).querySelectorAll('option')).toHaveLength(74);
  await click('六组回测');
  await click('双倍摩擦');
  expect(screen.getByRole('table', { name: '换股与仓位的六组独立回测' })).toHaveTextContent('-12.34%');
  await click('空仓重启');
  await click('换股与减仓拆分');
  const split = screen.getByRole('table', { name: '换股与减仓对月均净收益差的影响' });
  expect(split).toHaveTextContent('指数上涨0无样本');
  expect(split).toHaveTextContent('全部完整月74');
  expect(screen.queryByRole('button', { name: '空仓重启' })).toBeNull();
  await click('2019–2021');
  expect(split).toHaveTextContent('全部完整月33');
  await click('涨跌月与滚动一年');
  expect(screen.getByRole('button', { name: '空仓重启' })).toHaveAttribute('aria-pressed', 'true');
  await click('2013–2019');
  await click('验收与检验');
  expect(screen.getByText(/统一 Holm 校正后显著 0 \/ 21 项/)).toBeVisible();
  await click('滚动一年');
  await click('最低差');
  await click('空仓重启');
  expect(screen.getByRole('heading', { name: /空仓重启归因 · 2013-02-01/ })).toBeVisible();
  await user.selectOptions(screen.getByRole('combobox', { name: '分红组合规则' }), 'QUIET');
  expect(screen.queryByRole('table', { name: /收益差归因/ })).toBeNull();
});

test('joint monthly effect uses arithmetic returns and compares each intervention to the same book', () => {
  const part = participationFixture(fixture()).parts.middle;
  part.months = [
    { ...part.months[0], nets: { BALANCED: .01, UP_BETA: .03, CUT: .02, ADAPT: .09 } },
    { ...part.months[1], nets: { BALANCED: -.05, UP_BETA: -.07, CUT: -.04, ADAPT: -.09 } },
  ];
  const [all, up] = monthlyDifferences(part);
  expect(all.count).toBe(2);
  expect(all.effects?.stock).toBeCloseTo(0, 12);
  expect(all.effects?.budget).toBeCloseTo(.01, 12);
  expect(all.effects?.interaction).toBeCloseTo(.01, 12);
  expect(all.effects?.both).toBeCloseTo(.02, 12);
  expect(all.effects?.vsStock).toBeCloseTo(.02, 12);
  expect(all.effects?.vsBudget).toBeCloseTo(.01, 12);
  expect(up.effects).toBeNull();
});

function riskFixture(data: Participation): AnnualRisk {
  const parts = Object.fromEntries(eras.map(era => {
    const n = data.parts[era].windows.length;
    const group = () => Object.fromEntries(Object.keys(switchRules).map(key => [key, {
      net: Array(n).fill(0), drawdown: Array(n).fill(key === 'BALANCED' ? 0 : -.06), flagged: Array(n).fill(0),
    }]));
    return [era, Object.fromEntries(scenarios.map(c => [c, { carry: group(), cash: group() }]))];
  }));
  return { digest: 'b'.repeat(64), replay: data.replay, version: 'participation-risk-v1', parts } as AnnualRisk;
}

test('annual risk CSV covers all account pairs and keeps the parent, benchmark, flags and downside separate', () => {
  const report = fixture();
  const data = participationFixture(report);
  const risk = riskFixture(data);
  report.cases.smaller.capital = 100000;
  const group = risk.parts.latest.smaller.carry;
  group.STATIC.net[3] = -.03;
  group.BALANCED.net[3] = -.07;
  group.BALANCED.drawdown[3] = -.09;
  group.BALANCED.flagged[3] = 1;
  group.ADAPT.net[3] = .5;
  expect(validAnnualRisk(data, report, risk)).toBe(true);
  const csv = annualRiskCsv({ report, data, risk });
  expect(csv.startsWith('\ufeff区间,窗口开始,窗口结束')).toBe(true);
  const [header, ...rows] = csv.trim().split('\r\n').map(line => line.split(','));
  expect(header).toHaveLength(27);
  expect(rows).toHaveLength(7980);
  expect(rows.every(row => row.length === header.length)).toBe(true);
  expect(new Set(rows.map(row => row.slice(0, 5).concat(row[7]).join('|'))).size).toBe(rows.length);
  expect(rows[0][17]).toBe('510880');
  const target = data.parts.latest.windows[3];
  const sample = rows.filter(r => r[1] === target.start && r[3] === '连续持仓' && r[4] === '10万元');
  expect(sample).toHaveLength(6);
  expect(sample.find(r => r[7] === 'STATIC')).toEqual([
    '2022–2026', target.start, target.end, '连续持仓', '10万元', '100000', '固定目标仓位71.25%', 'STATIC',
    ...[-3, -6, -7, -9, 4, 3, 0, -3, 0].map(v => v.toFixed(10)), '512890', '0.0000000000', '-3.0000000000',
    '否', '是', '是', '是', '否', 'aaaaaaaaaaaa', 'bbbbbbbbbbbb',
  ]);
  expect(sample.find(r => r[7] === 'ADAPT')?.[24]).toBe('是');
  expect(sample.find(r => r[7] === 'BALANCED')?.slice(22, 24)).toEqual(['原组', '原组']);
});

test('annual risk rejects non-numeric principal and unexpected text in exported fields', () => {
  const report = fixture();
  const data = participationFixture(report);
  const risk = riskFixture(data);
  report.cases.larger.capital = Infinity;
  expect(validAnnualRisk(data, report, risk)).toBe(false);
  report.cases.larger.capital = 1000000;
  data.parts.middle.windows[3].start = '2020-01-02,=1+1';
  expect(validAnnualRisk(data, report, risk)).toBe(false);
});

test('annual drawdown keeps each account paired by date and separates ties, flags and losses', () => {
  const result = compareRisk({
    BALANCED: { net: [.1, .2, -.1, .08], drawdown: [-.15, -.1, -.2, -.2], flagged: [0, 0, 1, 0] },
    STATIC: { net: [.1, .22, -.07, .15], drawdown: [-.12, -.1, -.15, -.1], flagged: [1, 0, 1, 0] },
  }, 'STATIC');
  expect(result).toMatchObject({ count: 4, losses: 1, protectedCount: 3, higher: 3, both: 2, flagged: 2 });
  expect(result.gaps[2]).toMatchObject({ losing: true, pending: true });
  expect(result.medianReturn).toBeCloseTo(.125);
  expect(result.medianDrawdown).toBeCloseTo(-.11);
});

test('annual risk selection sticks across mode, stress and comparison switches', async () => {
  const data = fixture();
  const addon = participationFixture(data);
  data.participation = addon;
  addon.annualRisk = riskFixture(addon);
  const stress = addon.annualRisk.parts.latest.delay;
  stress.cash.STATIC.net[4] = -.045;
  stress.cash.STATIC.flagged[4] = 1;
  stress.cash.ADAPT.net[4] = .12;
  stress.carry.STATIC.net[4] = -.03;
  expect(validAnnualRisk(addon, data, addon.annualRisk)).toBe(true);
  const user = userEvent.setup();
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  const click = (name: string) => user.click(screen.getByRole('button', { name }));
  await click('行情参与');
  await click('年度回撤');
  const picker = screen.getByLabelText('年度回撤窗口起点');
  const chart = screen.getByRole('group', { name: '各年度窗口相对原组的差额' });
  const detail = screen.getByRole('table', { name: '所选年度回撤和收益对照' });
  expect(screen.getByRole('button', { name: '导出全部 7,980 条 CSV' })).toBeEnabled();
  expect(screen.getByLabelText('三段配对窗口的回撤代价')).toHaveTextContent('0 / 133');
  await user.click(within(chart).getAllByRole('button')[3]);
  await user.keyboard('{ArrowRight}');
  await click('延后一天');
  expect(detail).toHaveTextContent('-3.00%');
  await click('空仓重启');
  expect(detail).toHaveTextContent('-4.50%');
  expect(detail).toHaveTextContent('待核');
  await click('换股＋减仓');
  await click('收益差');
  expect(detail).toHaveTextContent('+12.00%');
  expect(picker).toHaveValue(data.parts.latest.launches[5].start);
  await click('最高值');
  expect(picker).toHaveValue(data.parts.latest.launches[5].start);
  await click('2013–2019');
  expect(within(chart).getAllByRole('button')).toHaveLength(63);
  expect(picker).toHaveValue(data.parts.past.launches[63].start);
  expect(screen.getByRole('button', { name: '空仓重启' })).toHaveAttribute('aria-pressed', 'true');
});

test('a stale or mismatched annual risk series never hides the original attribution', async () => {
  const data = fixture();
  const addon = participationFixture(data);
  expect(validAnnualRisk(addon, data, riskFixture(addon))).toBe(true);
  for (const alter of [
    (r: AnnualRisk) => { r.replay = 'stale'; },
    (r: AnnualRisk) => { r.digest = '=1+1'; },
    (r: AnnualRisk) => { r.parts.middle.base.carry.CUT.net[1] = .02; },
    (r: AnnualRisk) => { r.parts.past.delay.cash.BALANCED.net[2] = .1; },
    (r: AnnualRisk) => { r.parts.past.smaller.carry.STATIC.drawdown[4] = -.5; },
    (r: AnnualRisk) => { r.parts.latest.larger.cash.ADAPT.flagged[0] = 1; },
    (r: AnnualRisk) => { r.parts.latest.larger.cash.ADAPT.flagged.pop(); },
  ]) {
    addon.annualRisk = riskFixture(addon);
    alter(addon.annualRisk);
    expect(validAnnualRisk(addon, data, addon.annualRisk)).toBe(false);
  }
  data.participation = addon;
  const user = userEvent.setup();
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  await user.click(screen.getByRole('button', { name: '行情参与' }));
  expect(screen.getByLabelText('上涨月与红利风格对照')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '年度回撤' }));
  expect(screen.getByRole('alert')).toHaveTextContent('年度收益与回撤核对失败');
  expect(screen.queryByRole('button', { name: /导出全部/ })).toBeNull();
});

test('omitting a period keeps comparison, interval and remaining months in sync', async () => {
  const user = userEvent.setup();
  const data = fixture();
  data.participation = participationFixture(data);
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  const click = (name: string) => user.click(screen.getByRole('button', { name }));
  await click('行情参与');
  await click('时段依赖');
  const picker = () => screen.getByLabelText('选择剔除时段');
  const bars = () => within(screen.getByRole('group', { name: '剔除各时段后的累计差' })).getAllByRole('button');
  expect(bars()).toHaveLength(48);
  await user.click(bars()[3]);
  await user.keyboard('{ArrowRight}');
  expect(picker()).toHaveValue('2022-05');
  expect(bars()[4]).toHaveFocus();
  await click('换股＋减仓 比 原三项等权');
  await click('自然年');
  expect(bars()).toHaveLength(5);
  await user.selectOptions(picker(), '2026-01');
  const detail = screen.getByRole('table', { name: '剔除前后两边各自的累计净收益' });
  expect(detail).toHaveTextContent('换股＋减仓');
  expect(detail).toHaveTextContent('仅剔除段11');
  expect(detail).toHaveTextContent('剩余48');
  await click('单月');
  expect(bars()).toHaveLength(59);
  await click('2013–2019');
  expect(bars()).toHaveLength(63);
  expect(picker()).toHaveValue('2013-02');
  expect(screen.getByRole('button', { name: '原三项等权 比 510880' })).toHaveAttribute('aria-pressed', 'true');
});

test('the desk restores the shared research tab and period while leaving the outer route intact', async () => {
  const old = window.location.href;
  try {
    const data = fixture();
    data.participation = participationFixture(data);
    const user = userEvent.setup();
    window.history.replaceState(null, '', '?quantTab=longHorizon&incomeView=participation&incomeEra=middle');
    const report = { incomeDeferred: true, through: '2026-12-25', digest: 'current', styleFunds: { digest: 'fund' } } as Ready;
    vi.mocked(readAlphaReport).mockResolvedValueOnce({
      status: 'READY', through: report.through, baseline: report.digest, styles: 'fund', incomeStrength: data,
    });
    render(<IncomeStudy report={report} />);
    expect(await screen.findByRole('button', { name: '行情参与' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '2019–2021' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: '2022–2026' }));
    await user.click(screen.getByRole('button', { name: '滚动一年' }));
    const params = new URLSearchParams(window.location.search);
    expect(params.get('quantTab')).toBe('longHorizon');
    expect(params.get('incomeEra')).toBe('latest');
    expect(params.get('incomeView')).toBe('windows');
  } finally {
    window.history.replaceState(null, '', old);
  }
});

test('an untrusted participation attachment cannot change or hide the original study', async () => {
  const data = fixture();
  data.participation = participationFixture(data);
  expect(validParticipation(data)).toBe(true);
  for (const change of [
    (v: Participation) => { v.study = 'another'; },
    (v: Participation) => { v.parts.latest.months.pop(); },
    (v: Participation) => { v.parts.middle.windows[0].carry.effects.ADAPT.cash = .03; },
    (v: Participation) => { v.parts.middle.regimes.weakDown.interaction = -.003; },
    (v: Participation) => { v.parts.past.regimes.up.interaction = 0; },
    (v: Participation) => { v.parts.past.linked.effects.strongUp = -.1; },
    (v: Participation) => { v.parts.latest.tests.BALANCED.months++; },
    (v: Participation) => { v.parts.latest.gates.significant = true; },
    (v: Participation) => { v.parts.latest.annual.CUT.cash.goals = 3; },
  ]) {
    const attachment = structuredClone(data.participation);
    change(attachment);
    expect(validParticipation({ ...data, participation: attachment })).toBe(false);
  }
  data.participation.study = 'different';
  const user = userEvent.setup();
  render(<IncomeStudy report={{ incomeStrength: data } as Ready} />);
  await user.click(screen.getByRole('button', { name: '行情参与' }));
  expect(screen.getByRole('alert')).toHaveTextContent('原分红研究仍可查看');
  await user.click(screen.getByRole('button', { name: '三段表现' }));
  expect(screen.getByRole('table', { name: '分红与强度分段表现' })).toBeVisible();
});
