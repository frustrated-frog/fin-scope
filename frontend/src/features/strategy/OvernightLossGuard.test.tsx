import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { HoldingDistribution } from './OvernightDistribution';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import type { LossDay, LossGroup, ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }));
const first = ['A', 'B', 'C'];
const lists = { direction: first, score: ['B', 'C', 'D'], directSwap: ['A', 'C', 'D'], distributionSwap: first };
const rows = ['A', 'B', 'C', 'D'].map((code, i) => ({
  code, reportId: code + '-id', direction: .6 - i * .05, direct: .43 - i * .1, loss: .41,
  prior: .3, lane: 'MOMENTUM', actual: i === 0 ? .042 : -.02,
}));
const day: LossDay = { day: '2026-12-01', lists, rows: Object.fromEntries(rows.map(r => [r.code, r])),
  net: { direction: .01, score: -.04, directSwap: .015, distributionSwap: .01 } };
const second = { ...day, day: '2026-12-02', net: { direction: .01, score: .02, directSwap: -.01, distributionSwap: .01 } };
const base = { net: .01, losses: 2, severe: 0, positive: 3, changed: 0, wins: 0, replaced: 0, addedLoss: 0,
  removedLoss: 0, removedUp: 0, addedUp: 0, withoutBest: 0, withoutWorst: 0 };
const comparison = { windows: 3, paired: 2, daily: [day, second], arms: { direction: base, score: { ...base, net: -.01 },
  directSwap: { ...base, replaced: 2, addedLoss: 1, changed: 2, wins: 1 }, distributionSwap: base } };
const group: LossGroup = { cutoff: '14:30', costBps: 20, windows: 3, days: 3, samples: 12, predictions: 15,
  start: day.day, end: second.day, actual: .3, brier: { prior: .2, direct: .21, loss: .22 },
  sourcePairs: [
    { name: 'PRICE_STRENGTH', baseline: 'BROAD_RESEARCH', windows: 3, paired: 2, net: .002, base: -.004,
      wins: 1, severeGap: 1e-17, withoutBest: -.01 },
    { name: 'MOMENTUM', baseline: 'BROAD_RESEARCH', windows: 2, paired: 0 },
  ],
  buckets: [{ kind: 'lane', name: 'MOMENTUM', total: 3, count: 0 }], comparison, accounts: [
    { method: 'directSwap', cutoff: '14:30', capital: 10000, end: second.day, windows: 3, return: -.09,
      drawdown: -.1, fees: 6, fills: 12, unfilled: 0, remaining: 0, warnings: 0 },
  ] };
const forward: ShadowSummary = { origin: 'FORWARD', start: null, end: null, through: '2026-12-12T20:00',
  directions: [], groups: [], accounts: [] };
const replay: ShadowSummary = { ...forward, origin: 'REPLAY', start: day.day,
  lossGuard: { version: 'v1', target: '10:00', groups: [
    group, { ...group, cutoff: '14:45', samples: 11 }, { ...group, costBps: 25, comparison: { daily: [], windows: 1, paired: 0 } },
    { ...group, cutoff: '15:00', costBps: 10, comparison: undefined, accounts: undefined,
      buckets: [], sourcePairs: undefined, latest: [{ ...rows[0], actual: null }] },
  ] } };
const data = { start: '', end: '', groups: [], shadow: { forward, replay } };

test('links the largest shortfall to stocks and keeps method selection across cutoff changes', async () => {
  render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  await click('亏损预警');
  expect(screen.getByText(/四榜完整配对 2 \/ 3 日/)).toBeVisible();
  expect(screen.getByRole('button', { name: /2026-12-01 差额 -5.000/ })).toHaveAttribute('aria-pressed', 'true');
  const table = screen.getByRole('table', { name: '当日换股得失' });
  expect(within(table).getByText('换出').closest('tr')).toHaveTextContent('A');
  await click(/2026-12-02 差额/);
  expect(screen.getByText('+1.000 个百分点')).toBeVisible();
  await click('分类概率换股');
  expect(screen.getByText('2 次')).toBeVisible();
  expect(screen.getByText('换出').closest('tr')).toHaveTextContent('B');
  await click('14:45');
  expect(screen.getByRole('button', { name: '分类概率换股' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText(/11 \/ 15 条/)).toBeVisible();
  await click('14:30');
  await click('往返 25 bp');
  expect(screen.getByText(/暂没有四份名单/)).toBeVisible();
  expect(screen.queryByText('换入')).toBeNull();
});

test('never mixes holding, unresolved, replay and account evidence', async () => {
  const view = render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  await click('亏损预警');
  await click('候选来源');
  expect(screen.getByText('来源 · 量价强势')).toBeVisible();
  const pairs = within(screen.getByRole('table', { name: '候选来源同日配对' }));
  expect(pairs.getByText('+0.600')).toBeVisible();
  expect(pairs.getByText('0.000')).toBeVisible();
  expect(pairs.getByText('两组均完整结算的日期不足')).toBeVisible();
  expect(screen.getByText('待核验')).toBeVisible();
  await click('整手模拟');
  expect(screen.getByText('-9.00%')).toBeVisible();
  await click('10 万元');
  expect(screen.getByText('所选本金暂无账户记录。')).toBeVisible();
  await click('前向冻结');
  expect(screen.getByText(/暂无前向冻结的亏损预警/)).toBeVisible();
  expect(screen.queryByText('0.21000')).toBeNull();
  await click('历史回放');
  view.rerender(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByRole('table', { name: '持仓亏损预警核验' })).toHaveTextContent('待核验');
  expect(screen.queryByText('整手模拟')).toBeNull();
  expect(screen.queryByRole('table', { name: '候选来源同日配对' })).toBeNull();
  expect(screen.queryByText('换股得失')).toBeNull();
});

test('keeps live inputs free from realized prices and matches holdings by report as well as stock', async () => {
  const fit = { days: 8, samples: 96, through: '2026-12-01T10:15', minimumDays: 8, pairedDays: 0 };
  const job: OvernightAutomationJob = { key: 'job', phase: 'PREDICT', mode: 'TAIL_ENTRY', status: 'COMPLETED',
    signalDate: second.day, cutoff: '14:30', attempts: 1, startedAt: '', shadowStudy: {
      origin: 'LATE', computedAt: second.day + 'T14:36:00', count: 4, costBps: 20,
      targets: { '10:00': fit }, distribution: { version: 'v1', costBps: 20, asOf: second.day, targets: {} },
      lossGuard: { ...fit, status: 'READY', rows, lists, prior: .3 },
    } };
  const pick = vi.fn();
  const view = render(<ShadowRanking job={job} onSelect={pick} />);
  await click('亏损预警');
  expect(screen.getByText(/超时，仅供回看/)).toBeVisible();
  expect(screen.queryByText('+4.20%')).toBeNull();
  await click(/1\s+A/);
  expect(pick).toHaveBeenCalledWith('A');
  view.rerender(<HoldingDistribution job={job} code="A" reportId="B-id" />);
  expect(screen.queryByText(/直接分类/)).toBeNull();
  view.rerender(<HoldingDistribution job={job} code="A" reportId="A-id" />);
  expect(screen.getByText(/直接分类 43.0%/)).toBeVisible();
});
