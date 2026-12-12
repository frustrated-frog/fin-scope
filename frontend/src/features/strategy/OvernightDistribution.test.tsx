import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { HoldingDistribution } from './OvernightDistribution';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import type { DistributionGroup, ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }));
const row = { code: 'A', reportId: 'a', direction: null, expected: .011, p10: -.032, median: .012, p90: .042,
  profit: .59, loss: .18, downside: .002, score: .009, actual: -.089 };
const training = { days: 10, samples: 80, minimumDays: 8, through: '2026-11-30T15:10', pairedDays: 0 };
const job: OvernightAutomationJob = {
  key: 'a', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
  signalDate: '2026-12-01', cutoff: '14:30', shadowStudy: {
    origin: 'LATE', computedAt: '2026-12-01T14:36:03', costBps: 20, count: 3,
    targets: { '10:00': training },
    distribution: { version: 'v1', asOf: '2026-12-01T14:30', costBps: 20, targets: {
      '10:00': { ...training, rows: [row] }, OPEN: { ...training, days: 5 },
    } },
  },
};
const forward: ShadowSummary = {
  origin: 'FORWARD', start: null, end: null, through: '2026-12-12T20:00', groups: [], directions: [], accounts: [],
};
const arm = { net: -.01, profit: .5, loss: .18, wins: 0, withoutBest: null };
const model = { mae: .018, profitBrier: .225, lossBrier: .099, coverage: .81, pinball: .004 };
const group: DistributionGroup = {
  cutoff: '14:30', costBps: 20, target: '10:00', windows: 3, days: 2, samples: 10, predictions: 18,
  start: '2026-11-27', end: '2026-12-01', latest: [row], model, prior: { ...model, coverage: .75 },
  ranks: [{ k: 3, windows: 3, paired: 1, direction: arm, expected: arm, score: { ...arm, net: -.005, wins: 1 } },
    { k: 6, windows: 2, paired: 0 }],
  accounts: [{ method: 'score', capital: 10000, cutoff: '14:30', end: '2026-12-02', windows: 3, fills: 2,
    unfilled: 5, remaining: 0, warnings: 1, return: -.015, fees: 12, drawdown: -.02 }],
};
const replay: ShadowSummary = {
  ...forward, origin: 'REPLAY', start: group.start, end: group.end, distribution: { version: 'v1', groups: [
    group, { ...group, costBps: 25, samples: 7, ranks: [], accounts: [] },
    { ...group, costBps: 10, cutoff: '15:00', ranks: undefined, accounts: undefined },
  ] },
};
const data = { start: '', end: '', groups: [], shadow: { forward, replay } };

test('isolates paired days and accounts by origin, cost, time and list size', async () => {
  const view = render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  await click('收益分布');
  expect(screen.getByText(/核验 2 \/ 3 日，10 \/ 18 条/)).toBeVisible();
  expect(screen.getByText(/完整配对 1 \/ 3 日/)).toBeVisible();
  expect(within(screen.getByRole('table', { name: '三榜同日净收益' })).getByText('+0.500')).toBeVisible();
  expect(screen.getByText('-1.50%')).toBeVisible();
  expect(screen.getByText('81.0%')).toBeVisible();
  await click('前 6 名');
  expect(screen.getByText(/暂无三份榜单/)).toBeVisible();
  expect(screen.queryByText('独立账户')).toBeNull();
  await click('前 3 名');
  await click('往返 25 bp');
  expect(screen.getByText(/7 \/ 18 条/)).toBeVisible();
  expect(screen.queryByText('+0.500')).toBeNull();
  await click('收盘');
  expect(screen.getByText(/暂无次日收盘的历史回放收益分布/)).toBeVisible();
  await click('10:00');
  await click('前向冻结');
  expect(screen.getByText(/暂无次日10:00的前向冻结收益分布/)).toBeVisible();
  expect(screen.queryByText('81.0%')).toBeNull();
  await click('历史回放');
  await click('14:45');
  expect(screen.getByText(/14:45 暂无/)).toBeVisible();
  view.rerender(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByText('-8.90%')).toBeVisible();
  expect(screen.queryByText('前 3 名')).toBeNull();
  expect(screen.queryByText('独立账户')).toBeNull();
});

test('never reveals the realized outcome in a frozen prediction or crosses holding reports', async () => {
  const pick = vi.fn();
  const view = render(<ShadowRanking job={job} onSelect={pick} />);
  await click('收益分布');
  expect(screen.queryByText('-8.90%')).toBeNull();
  expect(screen.getByText(/不计入配对/)).toBeVisible();
  await click(/1\s+A/);
  expect(pick).toHaveBeenCalledWith('A');
  await click('开盘');
  expect(screen.getByText(/当前 5 日/)).toBeVisible();
  view.rerender(<HoldingDistribution job={job} code="A" reportId="other" />);
  expect(screen.queryByText('+1.10%')).toBeNull();
  view.rerender(<HoldingDistribution job={job} code="A" reportId="a" />);
  expect(screen.getByText('+1.10%')).toBeVisible();
  expect(screen.getByText(/超时回看/)).toBeVisible();
  expect(screen.queryByText('-8.90%')).toBeNull();
});

test('splits only matched days and removes timing evidence for another cost or size', async () => {
  const method = { early: -.01, late: -.005, wins: 1, overlap: .5, withoutBest: null,
    split: { early: -.011, delayed: -.013, late: -.004, fromBars: 2, revised: 1 } };
  const timing = [{ target: group.target, costBps: 20, ranks: [{ k: 3, windows: 3, paired: 2, splitDays: 1,
    start: group.start, end: group.end, direction: method, expected: method, score: method }] }];
  const study = { ...replay, distribution: { version: 'v1', groups: replay.distribution!.groups, timing } };
  render(<ShadowPerformance mode="TAIL_ENTRY" data={{ ...data, shadow: { forward, replay: study } }} />);
  await click('收益分布');
  await userEvent.click(screen.getByText(/同日对照.*配对 2 \/ 3 日.*可拆分 1 日/));
  const split = within(screen.getByRole('table', { name: '入场时间与换股差额' }));
  expect(split.getAllByText('-0.200')).toHaveLength(3);
  expect(split.getAllByText('+0.900')).toHaveLength(3);
  expect(split.getAllByText('2 / 3')).toHaveLength(3);
  await click('前 6 名');
  expect(screen.queryByText(/同日对照/)).toBeNull();
  await click('前 3 名');
  await click('往返 25 bp');
  expect(screen.queryByText(/同日对照/)).toBeNull();
});
