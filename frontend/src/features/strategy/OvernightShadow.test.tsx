import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import type { ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const forward: ShadowSummary = {
  origin: 'FORWARD', start: null, end: null, through: '2026-12-12T20:00', groups: [], directions: [], accounts: [],
};
const replay: ShadowSummary = {
  ...forward, origin: 'REPLAY', start: '2026-11-10', end: '2026-12-10',
  directions: [{ cutoff: '15:00', days: 8, count: 32, original: .25, shadow: .26,
    originalHit: .5, shadowHit: .44, actualUp: .6 }],
  groups: [{ cutoff: '14:30', target: 'OPEN', method: 'selected', k: 3, windows: 10, paired: 8,
    original: -.03, shadow: -.01, winRate: .3, originalWinRate: .4 }],
  accounts: [{ cutoff: '14:30', capital: 10000, end: '2026-12-11', method: 'selected',
    windows: 10, return: -.1, drawdown: -.12, fees: 51, fills: 10, unfilled: 3, remaining: 1, warnings: 0 }],
};

test('separates replay, frozen observations, holding errors and independent budgets', async () => {
  const data = { start: '', end: '', groups: [], shadow: { forward, replay } };
  const view = render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  expect(screen.getByText('8 / 10')).toBeVisible();
  expect(screen.getByText('+2.00')).toBeVisible();
  expect(screen.getByText('-10.00%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '10 万元' }));
  expect(screen.queryByText('-10.00%')).toBeNull();
  expect(screen.getByText('所选本金暂无账户记录。')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '1 万元' }));
  expect(screen.getByText('-10.00%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '前 5 名' }));
  expect(screen.queryByText('8 / 10')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/等待首个窗口/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  view.rerender(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByText('0.2600')).toBeVisible();
  expect(screen.queryByText('前 5 名')).toBeNull();
});

test('keeps the frozen score order, switches the 10:00 comparator and opens the correct code', async () => {
  const pick = vi.fn();
  const training = { days: 10, samples: 128, minimumDays: 8, through: '2026-12-09T15:10', pairedDays: 0 };
  const job: OvernightAutomationJob = {
    key: 'test', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:30', shadowStudy: {
      origin: 'LATE', computedAt: '2026-12-10T14:36:03', costBps: 20, count: 3,
      targets: { OPEN: training, '10:00': { ...training, rows: [
        { code: 'A', reportId: '1', score: 1, expected: -.012, riskScore: .4, lossProbability: .2 },
        { code: 'B', reportId: '2', score: 0, expected: .01, riskScore: .6, lossProbability: null },
      ] } },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  expect(screen.getByText(/超时，仅供回看/)).toBeVisible();
  expect(screen.getByRole('button', { name: /1\s+A/ })).toBeVisible();
  await userEvent.click(screen.getByText('10:00 涨跌风险对照'));
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
  await userEvent.click(screen.getByText('开盘'));
  expect(screen.getByText(/收益无区分度/)).toBeVisible();
});
