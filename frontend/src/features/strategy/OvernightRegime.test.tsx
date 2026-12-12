import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { HoldingDistribution } from './OvernightDistribution';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import type { RegimeProfile, RegimeStudy, ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }));
const day = '2026-12-10';
const createdAt = '2026-12-06T19:12:10';
const choice = { days: 18, trainingDays: 60, selected: 'recent' as const, weight: .75,
  scores: { long: .25, recent: .21, state: .24 } };
const brier = { long: .25, state: .24, recent: .21, adaptive: .21, original: .18 };
const training = { days: 216, samples: 24862, start: '2026-01-13', end: '2026-12-03', through: '2026-12-04',
  choices: { BROAD_UP: choice, MIXED: choice, BROAD_DOWN: { ...choice, days: 3, selected: 'long' as const } },
  folds: [{ start: '2026-08-03', end: '2026-09-02', trainingThrough: '2026-07-31', labelsThrough: '2026-09-03' }],
  holdout: { start: '2026-11-06', end: '2026-12-03', days: 20, samples: 2150, brier } };
const up = { days: 8, samples: 106, switched: 3, actual: .32, adaptive: .45, brier };
const loss = { days: 7, samples: 93, switched: 1, actual: .24, adaptive: .31, brier };
const empty = { days: 0, samples: 0, switched: 0 };
const profile: RegimeProfile = {
  cutoff: '14:30', costBps: 20, start: '2026-11-30', end: day, createdAt, audit: { up: training, loss: training },
  windows: 21, covered: 8, total: 376, available: 142, verified: 106,
  groups: [{ regime: 'ALL', up, loss }, { regime: 'BROAD_UP', up: empty, loss: empty }],
  top: { windows: 8, days: 7, direction: -.006, long: -.008, adaptive: -.007, betterDays: 3, withoutBest: -.004 },
};
const forward: ShadowSummary = { origin: 'FORWARD', start: null, end: null, through: '2026-12-12T20:00',
  directions: [], groups: [], accounts: [] };
const replay: ShadowSummary = { ...forward, origin: 'REPLAY', start: day,
  regime: { version: 'v1', profiles: [profile, { ...profile, costBps: 25, verified: 81 },
    { ...profile, cutoff: '14:45', verified: 52 }, { ...profile, cutoff: '15:00', costBps: 10, top: undefined }] } };
const data = { start: '', end: '', groups: [], shadow: { forward, replay } };

test('separates actual candidate pairs, weekly diagnostics and forward evidence', async () => {
  render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  await click('动态择模');
  expect(screen.getByText(/可核验输入 106 \/ 142 条/)).toBeVisible();
  expect(screen.getByText('8 日 / 106 条', { selector: 'b' })).toBeVisible();
  expect(screen.getByText('-0.400 个百分点')).toBeVisible();
  expect(screen.getByText('暂无配对结果')).toBeVisible();
  expect(screen.queryByRole('group', { name: '排名范围' })).toBeNull();
  await userEvent.click(screen.getByText(/查看最近周档/));
  const table = screen.getByRole('table', { name: '周档模型选择' });
  expect(within(table).getByText('长历史（回退）')).toBeVisible();
  expect(screen.getByText(/留出 2026-11-06/)).toBeVisible();
  await click('25 bp');
  expect(screen.getByText(/可核验输入 81 \/ 142 条/)).toBeVisible();
  await click('次日 10:00 亏损 ≥ 2%');
  expect(screen.queryByText('-0.400 个百分点')).toBeNull();
  await click('14:45');
  expect(screen.getByText(/可核验输入 52 \/ 142 条/)).toBeVisible();
  expect(screen.getByText('7 日 / 93 条', { selector: 'b' })).toBeVisible();
  await click('前向冻结');
  expect(screen.getByText(/等待首个按时冻结/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '分状态概率误差' })).toBeNull();
});

test('keeps holding comparisons separate from tail rankings and flags partial evidence', async () => {
  const partial = { ...replay, regimeError: 'INCOMPLETE' };
  render(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={{ ...data, shadow: { forward, replay: partial } }} />);
  await click('动态择模');
  expect(screen.getByRole('alert')).toHaveTextContent('统计不完整');
  expect(screen.getByText(/卖出 10 bp/)).toBeVisible();
  expect(screen.queryByText(/方向前三/)).toBeNull();
  expect(screen.queryByRole('button', { name: '14:30' })).toBeNull();
});

test('shows only forecast probabilities and checks both holding identifiers even without a distribution', async () => {
  const regime: RegimeStudy = { createdAt, asOf: day + 'T14:30', audit: { up: training },
    market: { date: '2026-12-09', count: 105, regime: 'MIXED', breadth: .55 },
    rows: [{ code: 'A', reportId: '1', up: { long: .3, recent: .42, state: .35, adaptive: .42 } },
      { code: 'B', reportId: '2', missing: 'FEATURES' }] };
  const fit = { days: 8, samples: 96, through: '2026-12-01T10:15', minimumDays: 8, pairedDays: 0 };
  const job: OvernightAutomationJob = { key: 'job', phase: 'PREDICT', mode: 'TAIL_ENTRY', status: 'COMPLETED',
    signalDate: day, cutoff: '14:30', attempts: 1, startedAt: '', shadowStudy: {
      origin: 'LATE', computedAt: day + 'T14:36:00', count: 2, costBps: 20, targets: { '10:00': fit }, regime,
    } };
  const pick = vi.fn();
  const view = render(<ShadowRanking job={job} onSelect={pick} />);
  await click('动态择模');
  expect(screen.getByText('原始特征无法核验')).toBeVisible();
  expect(screen.getByText('42.0%')).toBeVisible();
  expect(screen.queryByText(/实际/)).toBeNull();
  await click('A');
  expect(pick).toHaveBeenCalledWith('A');
  view.rerender(<HoldingDistribution job={job} code="B" reportId="1" />);
  expect(screen.queryByText(/动态择模/)).toBeNull();
  view.rerender(<HoldingDistribution job={job} code="A" reportId="2" />);
  expect(screen.queryByText(/动态择模/)).toBeNull();
  view.rerender(<HoldingDistribution job={job} code="A" reportId="1" />);
  expect(screen.getByText(/超时回看.*上涨 42.0%/)).toBeVisible();
});
