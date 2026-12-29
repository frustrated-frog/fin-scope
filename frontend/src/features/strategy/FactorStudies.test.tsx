import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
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
