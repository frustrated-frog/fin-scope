import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { DecayCashReplay } from './DecayCashReplay';
import { DecayExperiment } from './DecayExperiment';
import type { CashReplay, Experiment, Lead, TrialInterval } from './decayExperimentModel';
import type { Report } from './decayModel';

const lead: Lead = {
  stage: 'buy', metric: 'NET',
  before: { base: '2026-01-05', end: '2026-04-30', days: 12, perUnit: .0065, mean: .0003 },
  after: { base: '2026-04-30', end: '2026-09-10', days: 14, perUnit: -.004, mean: -.0001 },
  contributionChange: -.0004, unitChange: -.0105, excessChange: .00022, hypothesis: '弱势入场拖累表现',
  change: '只过滤新开仓', falsifier: '扣费净额未超过原版', counterexample: '可能错过反弹',
};

function interval(): TrialInterval {
  return {
    start: '2026-01-05', end: '2026-09-10', strategy: { net: -647.78, fees: 225, fills: 41, drawdown: .14 },
    control: { net: -935.84, fees: 281, fills: 51, drawdown: .15 }, benchmark: -.03,
    hits: 19, hitDays: 19, checked: 42, missing: 0, fillDays: 40, targetDays: 81, test: { netGap: 288.06, met: true },
  };
}

function experiment(): Experiment {
  return {
    parent: 46, candidate: '入场确认', job: 69, versions: [65, 66], diagnosis: lead,
    frozenAt: '2026-12-20T01:41:00+08:00', fingerprint: 'abcdef', through: '2026-12-11', capital: 10000,
    window: 20, criterion: '比较扣费净额', metric: 'NET', eligible: true, phases: { development: interval(),
      holdout: { ...interval(), start: '2026-09-11', end: '2026-12-11',
        strategy: { ...interval().strategy, net: -1519.47 }, control: { ...interval().control, net: -1200.04 },
        test: { netGap: -319.43, met: false } } },
    forward: { base: '2026-12-21', started: '2026-12-20T02:04:00+08:00', days: 0, window: 20 },
  };
}

function report(item?: Experiment): Report {
  return {
    job: 46, family: 'DISCLOSURE', source: 'daily', asOf: '2026-12-20T03:00:00+08:00', minimum: 20, minActive: 10,
    regimeMinimum: 10, development: { reason: '待核' }, holdout: { reason: '待核' },
    comparison: { reason: '资料不足' }, experiment: item,
  };
}

it('展示原始亏损、同本金净差和未启动的前向窗口，链接原版、子版和真实配对账户', () => {
  const inspect = vi.fn();
  const data = report(experiment());
  const { rerender } = render(<DecayExperiment data={data} inspect={inspect} />);
  const table = within(screen.getByRole('table'));
  expect(table.getByText('-647.78')).toHaveClass('dc-down');
  expect(table.getByText('+288.06')).toHaveClass('dc-up');
  expect(table.getByText('-319.43')).toHaveClass('dc-down');
  expect(screen.getByRole('progressbar')).toHaveAttribute('value', '0');
  expect(screen.getByText(/等待 2026-12-21/)).toBeVisible();
  expect(screen.getByRole('link', { name: /子版/ })).toHaveAttribute('href', '#cross-research-69-decay');
  expect(screen.getByRole('link', { name: /账户/ })).toHaveAttribute('href', '#cross-research-69-forward');
  fireEvent.click(screen.getByText(/依据与反例/));
  fireEvent.click(screen.getByRole('button', { name: '定位买入当日分项' }));
  expect(inspect).toHaveBeenCalledWith('buy');
  expect(screen.getByText(/可能错过反弹/)).toBeVisible();
  rerender(<DecayExperiment data={{ ...data, job: 69 }} inspect={inspect} />);
  expect(screen.getByRole('link', { name: /原版/ })).toHaveAttribute('href', '#cross-research-46-decay');
  expect(screen.queryByRole('button', { name: /定位/ })).toBeNull();
});

it('单段缺口不抹去另一段的实际结果，未开户时不显示前向收益', () => {
  const item = experiment();
  delete item.job;
  delete item.forward;
  delete item.versions;
  item.eligible = false;
  item.gaps = { development: { openings: 2, unresolved: 0, examples: [{ day: '2026-03-13', code: '000725' }] } };
  item.phases = { development: { reason: '缺行情' }, holdout: item.phases?.holdout };
  render(<DecayExperiment data={report(item)} inspect={vi.fn()} />);
  expect(screen.getByText(/缺开盘五分钟行情 2/)).toBeVisible();
  expect(screen.getByText('-319.43')).toBeVisible();
  expect(screen.queryByText('+288.06')).toBeNull();
  expect(screen.getByText(/未进入模拟/)).toBeVisible();
  expect(screen.queryByRole('progressbar')).toBeNull();
  fireEvent.click(screen.getByText(/依据与反例/));
  expect(screen.getByText(/000725/)).toBeVisible();
});

it('版本对应错误、提前评价或净额无法核平时拒绝展示', () => {
  const item = experiment();
  const { rerender } = render(<DecayExperiment data={{ ...report(item), job: 13 }} inspect={vi.fn()} />);
  expect(screen.getByText(/暂停展示/)).toBeVisible();
  rerender(<DecayExperiment data={report({ ...item, forward: {
    base: '2026-12-21', started: item.frozenAt, days: 0, window: 20, test: { netGap: 100, met: true },
  } })} inspect={vi.fn()} />);
  expect(screen.getByText(/暂停展示/)).toBeVisible();
  rerender(<DecayExperiment data={report({ ...item, phases: {
    ...item.phases,
    development: { ...interval(), test: { netGap: 500, met: true } },
  } })} inspect={vi.fn()} />);
  expect(screen.queryByRole('table')).toBeNull();
});

it('前向满窗时复核双方成交、触发与净额，保留负结果和无触发原因', () => {
  const item = experiment();
  const leg = { pnl: -11, fees: 10, fills: 2, drawdown: .01 };
  const total = { strategy: leg, control: { ...leg, pnl: 20 }, benchmark: .03, fillDays: 1 };
  const checks = { checked: 2, hits: 1, hitDays: 1, missing: 0, targetDays: 1 };
  const forward = {
    base: '2026-12-21', started: item.frozenAt, end: '2027-01-21', days: 20, window: 20, total, checks,
    test: { netGap: -31, met: false },
  };
  const view = (sample: Experiment['forward']) => <DecayExperiment
    data={{ ...report({ ...item, forward: sample }), asOf: '2027-01-21T16:30:00+08:00' }} inspect={vi.fn()} />;
  const { rerender } = render(view(forward));
  expect(screen.getByText('-31.00')).toHaveClass('dc-down');
  rerender(view({ ...forward, test: { netGap: 31, met: true } }));
  expect(screen.getByText(/暂停展示/)).toBeVisible();
  rerender(view({ ...forward, total: { ...total, strategy: { ...leg, fills: 0 } } }));
  expect(screen.getByText(/暂停展示/)).toBeVisible();
  rerender(view({ ...forward, checks: { ...checks, hits: 0, hitDays: 0 }, test: { reason: '规则没有有效触发' } }));
  expect(screen.getByText('规则没有有效触发')).toBeVisible();
  expect(screen.queryByText('-31.00')).toBeNull();
});

it('只有开发段线索时不出现虚构的实验和收益', () => {
  render(<DecayExperiment data={{ ...report(), diagnosis: lead }} inspect={vi.fn()} />);
  fireEvent.click(screen.getByText(/研究线索/));
  expect(screen.getByText(/尚未冻结/)).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
});

it('分红跨整手门槛时分别列出原收益、修正收益、股息和成交变化日', () => {
  const leg: CashReplay['strategy'] = {
    original: -.01, revised: -.009, delta: 10, income: [{ day: '2026-11-03', code: '300735', amount: 8.5 }],
    other: 1.5, fills: [1, 2], fees: [5, 10], orderDays: ['2026-11-04'], fillDays: ['2026-11-04'],
  };
  const data = report();
  data.development = { reason: '原权益未核平', cashReplay: {
    base: '2026-09-02', end: '2026-11-24', createdAt: data.asOf, benchmark: -.1, capital: 10000, strategy: leg,
    control: { ...leg, income: [], fillDays: [], orderDays: [], revised: -.01, delta: 0, other: 0, fills: [1, 1], fees: [5, 5] },
  } };
  render(<DecayCashReplay data={data} />);
  expect(screen.getByText(/后续整手成交发生变化/)).toBeVisible();
  expect(screen.getByText('+8.50')).toBeVisible();
  expect(screen.getByText('+1.50')).toBeVisible();
  fireEvent.click(screen.getByText(/分红明细/));
  expect(screen.getByText(/300735/)).toHaveTextContent('成交变化日 2026-11-04');
  expect(screen.getByText(/未回写原账户/)).toBeVisible();
});
