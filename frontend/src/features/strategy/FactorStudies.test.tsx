import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { annualReview, validCarry, validReinvestment, type CarryReport, type Reinvested } from './carryReport';
import { readAlphaReport } from './alphaReportRead';
import { FactorStudies } from './FactorStudies';
import { LongHorizon } from './LongHorizon';
import { cases, gateKeys, groups, validStudy, type Era, type FactorStudy, type Part } from './factorReport';
import type { Ready } from './longHorizonReport';

vi.mock('./alphaReportRead', () => ({ readAlphaReport: vi.fn() }));
beforeEach(() => vi.mocked(readAlphaReport).mockReset());
const through = '2026-12-25';
const map = <T,>(keys: string[], fn: (key: string) => T) => Object.fromEntries(keys.map(k => [k, fn(k)]));

function part(era: Era, primary: FactorStudy['primary']): Part {
  const rules = groups[primary].rules;
  const n = { past: 63, middle: 22, latest: 48 }[era];
  const start = { past: '2013-02-01', middle: '2019-04-01', latest: '2022-01-04' }[era];
  const end = { past: '2019-03-29', middle: '2021-12-31', latest: through }[era];
  const refs = { '000300': .05, '510300': .055, [era === 'past' ? '510880' : '512890']: .06 };
  const nets = map(rules, k => k === primary ? .15 : .1);
  const row = (net: number) => map(rules, k => ({ net: k === primary ? net : .1, drawdown: -.2, flagged: 0 }));
  const stat = (net: number, main: boolean) => ({ count: n, positive: n, winBase: main ? n : 0, winIndex: n,
    goals: 0, low: net, median: net, high: net, best: net - .05, flagged: 0 });
  const first = new Date(start);
  return {
    start, end, refs, years: [{ start, end, complete: false, nets: { ...nets, ...refs } }],
    windows: Array.from({ length: n }, (_, i) => {
      const date = (month: number, day: number) =>
        new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + month, day)).toISOString().slice(0, 10);
      return { start: i === 0 ? start : date(i, 1), end: date(i + 11, 26), refs, cash: row(.15), carry: row(.18) };
    }),
    metrics: map(rules, k => map(Object.keys(cases), () => ({ net: nets[k], drawdown: -.2, pending: 0, fills: 10,
      exposure: .9, basisGaps: 0, costRate: .02 })) as Part['metrics'][string]),
    pending: map(rules, () => 0), attribution: map(rules, () => ({ gains: [['000001', 200]], losses: [['000002', -40]] })),
    gates: map(gateKeys(primary), k => k !== 'paired' &&
      !(primary === 'RISK_PATH' && era === 'past' && ['drawdown', 'stressDrawdown'].includes(k))),
    ...(primary === 'RISK_PATH' && {
      risk: { months: n + (era === 'latest' ? 12 : 11), reduced: 2, average: .98, minimum: .5,
        peak: .36, day: start, required: era === 'past' ? .05 : -.03 },
      stress: map(rules, () => ({ peak: 0, days: 0, drawdown: -.2 })),
    }),
    annual: map(rules, k => ({ cash: stat(nets[k], k === primary), carry: stat(k === primary ? .18 : .1, k === primary) })),
    tests: Array.from({ length: primary === 'RISK_PATH' ? 7 : 9 }, () => ({ left: primary, right: 'BALANCED', months: n + 11,
      mean: .001, adjusted: .8, lower: -.02, upper: .02 })),
    checks: { accounts: (n + 1) * 5 * rules.length, fills: 10, priceChecks: 10 }, prefixes: 4,
  };
}

function study(primary: FactorStudy['primary'] = 'DURABLE'): FactorStudy {
  const past = primary !== 'DURABLE';
  return { primary, base: 'BALANCED', plan: '12345678', passed: false, family: primary === 'RISK_PATH' ? 21 : past ? 27 : 18,
    digest: (past ? 'a' : 'b').repeat(64), parts: { ...(past && { past: part('past', primary) }),
      middle: part('middle', primary), latest: part('latest', primary) } };
}

const inline = (...studies: FactorStudy[]) => ({
  through, factorStudies: { studies, errors: [] },
}) as unknown as Ready;

test('the desktop keeps selected group, window, mode and attribution synchronized', () => {
  render(<FactorStudies report={inline(study(), study('STEADY_PATH'))} />);
  expect(screen.getByText(/主组未通过全部区间/)).toBeInTheDocument();
  const bars = () => within(screen.getByRole('group', { name: /滚动超额/ })).getAllByRole('button');
  expect(bars()).toHaveLength(48);
  fireEvent.click(screen.getByRole('button', { name: '连续持有' }));
  expect(screen.getByText('超额 +13.00 点')).toBeInTheDocument();
  fireEvent.keyDown(bars()[47], { key: 'Home' });
  expect(bars()[0]).toHaveFocus();
  fireEvent.keyDown(bars()[0], { key: 'ArrowRight' });
  expect(bars()[1]).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '原分红组合' }));
  expect(screen.getByText('超额 +5.00 点')).toBeInTheDocument();
  expect(screen.getByText('单股损益贡献 · 原分红组合')).toBeInTheDocument();
  expect(screen.getByText('主组验收 · 持续盈利与估值')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2019–2021' }));
  expect(bars()).toHaveLength(22);
  fireEvent.click(screen.getByRole('button', { name: '跑赢频率与隔夜风险' }));
  fireEvent.click(screen.getByRole('button', { name: '2013–2019' }));
  expect(bars()).toHaveLength(63);
  expect(screen.getByText('成交与资金压力 · 跑赢频率与过滤')).toBeInTheDocument();
  expect(readAlphaReport).not.toHaveBeenCalled();
});

test('a missing gate, tampered yearly return, account count or rolling result cannot be shown', () => {
  const data = study();
  const p = data.parts.latest!;
  expect(validStudy(data, through)).toBe(true);
  expect(validStudy(data, '2026-12-24')).toBe(false);
  p.checks.priceChecks++;
  expect(validStudy(data, through)).toBe(false);
  p.checks.priceChecks--;
  p.years[0].nets.DURABLE += .3;
  expect(validStudy(data, through)).toBe(false);
  p.years[0].nets.DURABLE -= .3;
  p.annual.DURABLE.cash.goals++;
  expect(validStudy(data, through)).toBe(false);
  p.annual.DURABLE.cash.goals--;
  expect(validStudy(data, through)).toBe(true);
  delete p.gates.delay;
  render(<FactorStudies report={inline(data, study('STEADY_PATH'))} />);
  expect(screen.getByRole('alert')).toHaveTextContent('部分实验');
  expect(screen.getByText('主组验收 · 跑赢频率与过滤')).toBeInTheDocument();
});

test('deferred requests must match both parents and are cancelled on exit', async () => {
  const report = { digest: 'original', styleFunds: { digest: 'styles' }, through, factorDeferred: true } as Ready;
  vi.mocked(readAlphaReport).mockResolvedValue({ ...inline(study()), baseline: 'other', styles: 'styles', status: 'READY' });
  const view = render(<FactorStudies report={report} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
  expect(readAlphaReport).toHaveBeenCalledWith({ mode: 'longHorizonFactors' }, expect.any(AbortSignal));
  vi.mocked(readAlphaReport).mockResolvedValue({ ...inline(study()), baseline: 'original', styles: 'styles', status: 'READY' });
  view.rerender(<FactorStudies report={{ ...report }} />);
  expect(await screen.findByText('主组验收 · 持续盈利与估值')).toBeInTheDocument();
  view.unmount();
  expect(vi.mocked(readAlphaReport).mock.calls[1][1].aborted).toBe(true);
});

test('a direct visit checks only the factor archive, supports retry and loads other pages on demand', async () => {
  const read = vi.mocked(readAlphaReport);
  read.mockResolvedValueOnce({ ...inline(study()), status: 'READY' });
  read.mockResolvedValueOnce({ ...inline(study()), baseline: 'a'.repeat(64), styles: 'b'.repeat(64), status: 'READY' });
  read.mockResolvedValueOnce({ status: 'NOT_RUN', through, archive: { rows: [], summary: { holdout: { count: 0 } } } });
  const original = window.location.href;
  try {
    render(<LongHorizon initialView="factors" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }));
    expect(await screen.findByText('主组验收 · 持续盈利与估值')).toBeInTheDocument();
    expect(read.mock.calls.map(([q]) => q.mode)).toEqual(['longHorizonFactors', 'longHorizonFactors']);
    fireEvent.click(screen.getByRole('button', { name: '策略对照' }));
    expect(read.mock.calls[2][0].mode).toBe('longHorizon');
    expect(read.mock.calls[1][1].aborted).toBe(true);
    await screen.findByText(/完整回放尚未封存/);
  } finally {
    window.history.replaceState(null, '', original);
  }
});

test('missing local summaries do not cause execution or network requests', () => {
  render(<FactorStudies report={{ through } as Ready} />);
  expect(screen.getByRole('status')).toHaveTextContent('没有封存');
  expect(readAlphaReport).not.toHaveBeenCalled();
});

test('exposure and haircut thresholds bind to the original overnight control', async () => {
  const data = study('RISK_PATH');
  expect(validStudy(data, through)).toBe(true);
  const p = data.parts.past!;
  p.gates.drawdown = true;
  expect(validStudy(data, through)).toBe(false);
  p.gates.drawdown = false;
  p.risk!.minimum = .75;
  expect(validStudy(data, through)).toBe(false);
  p.risk!.minimum = .5;
  p.stress!.FIXED.drawdown = -.7;
  expect(validStudy(data, through)).toBe(false);
  p.stress!.FIXED = { days: 5, peak: .06, drawdown: -.23 };
  render(<FactorStudies report={inline(data)} />);
  expect(screen.getByText(/60 次月末信号中降仓 2 次/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2013–2019' }));
  fireEvent.click(screen.getByRole('button', { name: '隔夜固定 75% 倍率' }));
  expect(screen.getByText(/标准账户有 5 天/)).toHaveTextContent('-23.00%');
  expect(screen.getByText('较隔夜组回撤改善至少 5 点')).toBeInTheDocument();
  expect(screen.getByText(/21 项 Holm/)).toBeInTheDocument();
});

function flatAccount(): CarryReport {
  const dates = Array.from({ length: 168 }, (_, i) => new Date(Date.UTC(2013, i + 1, 0)).toISOString().slice(0, 10));
  dates[167] = through;
  const start = '2013-02-01';
  const rules = groups.RISK_PATH.rules;
  const refs = ['000300', '510300', '510880'];
  const keys = [...rules, ...refs];
  const profile = { net: 0, drawdown: 0, annualized: 0, high: dates[0], low: dates[0], recovery: dates[0] };
  return {
    digest: 'f'.repeat(64), plan: '87654321', primary: 'RISK_PATH', tested: 'OVERNIGHT', family: 3,
    dates, start, end: through, days: 3375, funds: map(refs, () => profile), nav: map(keys, () => dates.map(() => 1)),
    years: Array.from({ length: 14 }, (_, i) => ({
      start: i ? String(2013 + i) + '-01-01' : start, end: dates[11 + i * 12], complete: i > 0 && i < 13,
      nets: map(keys, () => 0),
    })),
    attribution: map(rules, () => ({ gains: [], losses: [] })),
    metrics: map(rules, () => map(Object.keys(cases), k => {
      const capital = k === 'smaller' ? 100000 : k === 'larger' ? 1000000 : 250000;
      return { ...profile, capital, equity: capital, cash: capital - 1000, receivable: 1000,
        withoutReceivable: -1000 / capital, longGaps: 0, staleDays: 0, pending: 0, fills: 1, exposure: 0, basisGaps: 0, costRate: 0 };
    }) as CarryReport['metrics'][string]),
    windows: map(keys, () => [12, 36, 60].map(months => ({ start, end: dates[months], months,
      count: 167 - months, positive: 0, beats: 0, goals: months === 12 ? 0 : null, median: 0, worst: 0 }))),
    tests: map(['BALANCED', '510300', '510880'], () => ({ months: 166, lower: -.01, upper: .01, adjusted: .8, mean: 0 })),
    checks: { accounts: 30, accountDays: 101250, fills: 30, priceChecks: 30 },
  };
}

test('one deposit, selected group, reference, cash and segmented starts stay distinct', () => {
  const data = { ...study('RISK_PATH'), continuous: flatAccount() };
  render(<FactorStudies report={inline(data)} />);
  expect(screen.getByText('一次入金 · 隔夜强势降仓')).toBeInTheDocument();
  expect(screen.getByRole('table', { name: '期末权益与应收' })).toHaveTextContent('-0.40%');
  fireEvent.click(screen.getByRole('button', { name: '偏好隔夜强势' }));
  expect(screen.getByText('连续持有风险 · 偏好隔夜强势')).toBeInTheDocument();
  expect(screen.getByText('单股损益贡献 · 偏好隔夜强势')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2022–2026' }));
  expect(screen.getByText(/分段重新入金/)).toBeInTheDocument();
  expect(screen.queryByText(/期末资金/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '全期一次入金' }));
  expect(screen.getByText('一次入金 · 偏好隔夜强势')).toBeInTheDocument();
  expect(readAlphaReport).not.toHaveBeenCalled();
});

test('bad continuous totals, dates, prices or holding windows only disable that extension', () => {
  const c = flatAccount();
  expect(validCarry(c, through)).toBe(true);
  expect(validCarry(c, '2026-12-24')).toBe(false);
  c.nav.BALANCED[36] = 1.5;
  expect(validCarry(c, through)).toBe(false);
  c.nav.BALANCED[36] = 1;
  c.windows.OVERNIGHT[0].goals = 1;
  expect(validCarry(c, through)).toBe(false);
  c.windows.OVERNIGHT[0].goals = 0;
  c.metrics.RISK_PATH.base.receivable -= 1;
  render(<FactorStudies report={inline({ ...study('RISK_PATH'), continuous: c })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('已保留分段结果');
  expect(screen.getByText('主组验收 · 隔夜强势降仓')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '全期一次入金' })).toBeNull();
});

test('payment view keeps its own cash totals, switches back and isolates altered transfers', () => {
  const continuous = flatAccount();
  const paid = flatAccount() as Reinvested;
  paid.digest = 'a'.repeat(64);
  paid.payments = { events: 510, confirmed: 467, later: 29, reasons: { confirmed: 467, missing: 43 } };
  Object.assign(paid.checks, { settledCents: 300000, payments: 30 });
  for (const group of Object.values(paid.metrics)) {
    for (const m of Object.values(group)) {
      Object.assign(m, { credits: 2, confirmed: 1, changed: 2, newEvents: 0, settled: 100,
        receivable: 900, cash: m.capital - 900, withoutReceivable: -900 / m.capital });
    }
  }
  expect(validReinvestment(continuous, paid)).toBe(true);
  const data = { ...study('RISK_PATH'), continuous, reinvested: paid };
  const ui = render(<FactorStudies report={inline(data)} />);
  const account = () => screen.getByRole('table', { name: '期末权益与应收' });
  expect(account()).toHaveTextContent('-0.40%');
  fireEvent.click(screen.getByRole('button', { name: '确认派发后再投' }));
  expect(account()).toHaveTextContent('-0.36%');
  expect(screen.getByText(/笔股息在派发日/)).toHaveTextContent('100 元');
  fireEvent.click(screen.getByRole('button', { name: '只计应收' }));
  expect(account()).toHaveTextContent('-0.40%');
  paid.metrics.OVERNIGHT.base.settled += .01;
  expect(validReinvestment(continuous, paid)).toBe(false);
  ui.unmount();
  render(<FactorStudies report={inline({ ...data, reinvested: { ...paid } })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('派发金额');
  expect(screen.queryByRole('button', { name: '确认派发后再投' })).toBeNull();
  expect(account()).toHaveTextContent('-0.40%');
  expect(readAlphaReport).not.toHaveBeenCalled();
});

function reviewedAccount() {
  const data = flatAccount();
  const mark = { staleDays: 0, longGaps: 0, peak: 0, peakDay: null, drawdown: 0, haircutDrawdown: 0, zeroDrawdown: 0 };
  const rules = map(groups.RISK_PATH.rules, key => ({
    ...mark,
    years: data.years.map((y, i) => ({ ...mark, start: y.start, end: y.end, opening: 250000, closing: 250000,
      costs: i + (key === 'OVERNIGHT' ? 100 : 0), exposure: .7, gains: [], losses: [] })),
  }));
  data.review = { digest: '2'.repeat(64), rules };
  return data;
}

test('annual costs, attribution and stress follow shared year and rule, independent of the segmented view', () => {
  const continuous = reviewedAccount();
  const year = continuous.review!.rules.RISK_PATH.years[2];
  const event = { staleDays: 1, peak: .1, peakDay: '2015-07-08', zeroDrawdown: -.11, haircutDrawdown: -.04 };
  Object.assign(continuous.review!.rules.RISK_PATH, event);
  Object.assign(year, event, { gains: [['600001', 72.1]], losses: [['600002', -72.1]] });
  continuous.metrics.RISK_PATH.base.staleDays = 1;
  render(<FactorStudies report={inline({ ...study('RISK_PATH'), continuous })} />);
  const costs = () => within(screen.getByRole('table', { name: '年度损益和交易成本' }));
  expect(costs().getByText('13')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2015' }));
  expect(costs().getByText('2')).toBeInTheDocument();
  expect(screen.getByRole('table', { name: '年度亏损贡献' })).toHaveTextContent('600002-72.1');
  expect(screen.getByRole('table', { name: '持仓缺价与估值压力' })).toHaveTextContent('10.00%2015-07-08');
  expect(screen.getByRole('table', { name: '不同缺价估值下的最大回撤' })).toHaveTextContent('-4.00%-11.00%');
  fireEvent.click(screen.getByRole('button', { name: '偏好隔夜强势' }));
  expect(costs().getByText('102')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2022–2026' }));
  expect(screen.queryByRole('table', { name: '年度损益和交易成本' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '全期一次入金' }));
  expect(screen.getByRole('button', { name: '2015' })).toHaveAttribute('aria-pressed', 'true');
  expect(costs().getByText('102')).toBeInTheDocument();
});

test('altered opening wealth, annual dates, pressure or contributions disable just the affected review', () => {
  const continuous = reviewedAccount();
  const group = continuous.review!.rules.RISK_PATH;
  expect(annualReview(continuous, 'RISK_PATH')).toBe(group);
  const first = group.years[0];
  for (const change of [{ opening: 250000.01 }, { closing: 249999.99 }, { end: '2023-01-01' },
    { longGaps: 2 }, { peak: .1 }, { zeroDrawdown: -1.2 }, { losses: [['600002', 1]] }, { costs: NaN }]) {
    Object.assign(group.years, { 0: { ...first, ...change } });
    expect(annualReview(continuous, 'RISK_PATH')).toBeUndefined();
  }
  render(<FactorStudies report={inline({ ...study('RISK_PATH'), continuous })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('逐年损益');
  expect(screen.getByRole('table', { name: '逐年净收益' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '偏好隔夜强势' }));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('table', { name: '年度损益和交易成本' })).toBeInTheDocument();
});
