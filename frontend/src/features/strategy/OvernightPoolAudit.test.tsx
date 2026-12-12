import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { OvernightPoolAudit } from './OvernightPoolAudit';
import type { PoolAudit, PoolGroup } from './overnightPoolTypes';

const counts = { count: 10, settled: 9, strong: 3, weak: 2, up: 6, mean: .012 };
const stock = { name: '观察甲', code: '600001.SH', reasons: ['ACQUISITION_LIMIT'], eligible: true, qualified: true,
  changePct: 1.23, close: 10, nextClose: 10.31, return: .031, alternate: true };
const first = { day: '2026-12-07', target: '2026-12-08', snapshotAt: '2026-12-07T14:20:01', source: 'EASTMONEY_LIVE',
  selected: counts, outside: counts, qualified: { ...counts, strong: 1 }, missing: { NO_TRADE: 1 },
  qualifiedExamples: [stock], examples: [{ ...stock, name: '观察乙', reasons: ['LOW_LIQUIDITY'], qualified: false }] };
const latest = { ...first, day: '2026-12-08', target: '2026-12-09', snapshotAt: '2026-12-08T14:20:03',
  qualified: { ...counts, strong: 2 }, qualifiedExamples: [{ ...stock, name: '观察丙' }] };
const group: PoolGroup = {
  origin: 'REPLAY', cutoff: '14:30', size: 18, start: first.day, end: latest.day, days: [latest, first],
  selected: counts, outside: { ...counts, strong: 6 }, qualified: counts, eligible: counts, unknownEligibility: 5,
  reasons: [{ ...counts, name: 'MULTIPLE' }], missing: { NO_TRADE: 1 },
  matched: { days: 2, inside: { mean: .01, upRate: .6, weakRate: .12, strongRate: .23 },
    outside: { mean: .02, upRate: .5, weakRate: .18, strongRate: .21 } },
  comparison: { days: 1, windows: 2, changed: 1, better: 1, withoutBest: null,
    base: { mean: .01, upRate: .55, strong: 5, weak: 2 }, alternate: { mean: .02, upRate: .61, strong: 6, weak: 1 } },
};
const data: PoolAudit = {
  through: '2026-12-12T16:00:00', version: 'test', skipped: { NO_SCAN: 1 }, strongThreshold: .03,
  groups: [group, { ...group, size: 6, end: first.day, days: [first] }],
};
const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }));

test('keeps missed stock examples tied to day, eligibility scope, size and evidence origin', async () => {
  render(<OvernightPoolAudit data={data} />);
  expect(screen.getByText('观察丙')).toBeVisible();
  expect(screen.getByText(/峰值日 12-08 · 占本组 66.7%/)).toBeVisible();
  expect(screen.getByText('+1.23%')).toBeVisible();
  expect(screen.getByText('+3.10%')).toBeVisible();
  await click(/2026-12-07 · 1 条/);
  expect(screen.getByText('观察甲')).toBeVisible();
  await click('全部未入选');
  expect(screen.getByText('观察乙')).toBeVisible();
  await click('6 个名额');
  expect(screen.getByText('观察甲')).toBeVisible();
  await click('前向冻结');
  expect(screen.getByText(/等待 14:30 按时冻结/)).toBeVisible();
  expect(screen.queryByText('观察甲')).toBeNull();
  await click('14:45');
  await click('历史回放');
  expect(screen.getByText(/14:45 暂无可核对/)).toBeVisible();
});

test('separates comparable days, all rejection reasons and full list comparisons', async () => {
  render(<OvernightPoolAudit data={data} />);
  const table = screen.getByRole('table', { name: '同条件涨跌对照' });
  expect(within(table).getByText('12.0%')).toBeVisible();
  expect(within(table).getByText('23.0%')).toBeVisible();
  await click('落选原因');
  expect(screen.getByText('多项条件')).toBeVisible();
  await click('同名额实验');
  expect(screen.getByText('完整核验 1 / 2 日')).toBeVisible();
  expect(screen.getByText('成交额优先')).toBeVisible();
  expect(screen.getByText('样本不足')).toBeVisible();
});

test('pending forward scans have no spurious zero returns and never show replay examples', async () => {
  const pending = { ...counts, mean: null, settled: 0, strong: 0, weak: 0, up: 0 };
  const day = { ...latest, qualified: pending, qualifiedExamples: [], missing: { PENDING: 10 } };
  render(<OvernightPoolAudit data={{ ...data, groups: [group, { ...group, origin: 'FORWARD', days: [day],
    qualified: pending, matched: { days: 0 }, comparison: { days: 0, windows: 1, changed: 0 } }] }} />);
  expect(screen.getByText(/等待入选与未入选/)).toBeVisible();
  expect(screen.getByText(/当日还没有可核验/)).toBeVisible();
  expect(screen.queryByText('观察丙')).toBeNull();
  await click('同名额实验');
  expect(screen.getByText(/等待两份名单/)).toBeVisible();
});
