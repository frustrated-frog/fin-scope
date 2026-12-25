import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteSources, type SourceAudit } from './MinuteSources';
import type { DayCheck, PointCheck } from './MinuteAcceptance';

const day = '2026-12-25';
const stamp = (t: string) => day + 'T' + t + '+08:00';
const daily = {
  id: 1, due: 2, pending: 0, missing: 0, points: 2, archived: 2, timed: 2, used: 4, verified: 4, invalid: 0,
  unverified: 0, cached: 0, unusedCached: 0, partial: 0, early: 0, late: 0, mismatch: 0, recovered: 0,
};
const inputs = { expected: 2, used: 2, primary: 2, standby: 0, cached: 0, unusedCached: 0, unknown: 0 };
const point: PointCheck = { id: 1, state: 'RECORDED', verified: 2, invalid: 0, unverified: 0 };
const decision = { inputs };
const props = { linked: true, tick: 0 };

function show(acceptance: DayCheck, audit: Partial<SourceAudit>) {
  vi.spyOn(client, 'api').mockResolvedValue({ days: [day, '2026-12-24'], audit: { day, acceptance, polls: { runs: 2 }, ...audit } });
  return render(<MinuteSources {...props} />);
}

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, '', '/');
});

it('按动态同步账户筛缺口和仍需等待的决策，逐轮计数与账户全池覆盖互不替代', async () => {
  const other = { ...daily, id: 91, missing: 1, points: 1, archived: 1, timed: 1, partial: 1, early: 1,
    unusedCached: 1, used: 1, verified: 1 };
  show({ result: 'REVIEW', closed: true, reconciled: 0, accounts: [daily, other] }, {
    comparison: { id: 91, inputs: { '14:25': { ...inputs, used: 1, primary: 1, unusedCached: 1 } } },
    slots: [
      { at: '10:40', polls: 0, batch: null, decision, checks: [point, { id: 91, state: 'MISSING', gap: 'NO_POLL' }] },
      { at: '14:25', polls: 2, batch: null, decision,
        sharedFull: { at: stamp('14:28:41'), count: 65, verified: false },
        checks: [point, { ...point, id: 91, started: stamp('14:26:48'), readyAt: stamp('14:27:11'),
          finishedAt: stamp('14:27:12'), firstFullAt: null, partial: true, early: true, verified: 1 }],
        rounds: [{ started: stamp('14:26:48'), phase: 'COMPLETE', received: 65, current: 2, timedOut: 0,
          requested: 65, account: null, latest: stamp('14:25:00') }] },
    ],
  });
  expect(await screen.findByText('收盘核验 · 需复核')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '筛选 #91 缺决策 1' }));
  expect(screen.getByText('无决策点 · 无窗口内轮询记录')).toBeVisible();
  expect(screen.queryByRole('button', { name: '筛选 #1 缺决策 1' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '筛选 #91 仍应等待 1' }));
  expect(screen.getByRole('button', { name: '14:25 输入不全' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('该轮当期 2/65 只')).toBeVisible();
  expect(screen.getByText('+132.0 秒')).toBeVisible();
  expect(screen.getByText(/14:28:41.*65\/65.*无法确认全池/)).toBeVisible();
  expect(screen.getByRole('row', { name: /#91 14:26:48 14:27:11 14:27:12 未证实 仍应等待/ })).toBeVisible();
  expect(screen.queryByRole('button', { name: '10:40' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '10:40 缺决策' }));
  expect(screen.getByRole('button', { name: '全部 2' })).toHaveAttribute('aria-pressed', 'true');
  expect(new URLSearchParams(location.search).get('minuteAt')).toBe('10:40');
});

it('盘中等待和未运行窗口不报缺决策，链接可定位正常收线，换日清空时点', async () => {
  window.history.replaceState({}, '', '/?proposalDay=2026-11-30&minuteAt=14%3A30#minute-sources');
  show({ result: 'PENDING', closed: false, reconciled: 0, accounts: [{ ...daily, pending: 1 }] }, {
    slots: [
      { at: '14:20', polls: 0, batch: null, decision: null, checks: [{ id: 1, state: 'INACTIVE' }] },
      { at: '14:25', polls: 1, batch: null, decision, checks: [{ ...point, unverified: 1, reasons: { MISSING_TIME: 1 } }] },
      { at: '14:30', polls: 1, batch: null, decision, checks: [point] },
      { at: '14:35', polls: 0, batch: null, decision: null, checks: [{ id: 1, state: 'PENDING' }] },
    ],
  });
  expect(await screen.findByText('盘中核验 · 窗口未全部截止')).toBeVisible();
  expect(screen.getByRole('button', { name: '14:30 其他时点' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: '需核对 1' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '14:20 未运行' }));
  expect(screen.getByText('该窗口未全程运行')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '14:35 待截止' }));
  expect(screen.getByText('等待本窗口截止')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '需核对 1' }));
  expect(screen.getByText('#1 时间证据不全 1 只')).toBeVisible();
  fireEvent.change(screen.getByLabelText('行情核验交易日'), { target: { value: '2026-12-24' } });
  expect(location.search).toContain('proposalDay=2026-11-30');
  expect(location.search).not.toContain('minuteAt');
  await screen.findByRole('alert');
});

it('取价成功但策略计算或写账超时，按窗口过期解释缺口', async () => {
  show({ result: 'REVIEW', closed: true, reconciled: 1, accounts: [
    { ...daily, due: 1, missing: 1, points: 0, archived: 0, used: 0, timed: 0, verified: 0 },
  ] }, {
    slots: [{ at: '14:05', polls: 1, batch: null, decision: null,
      checks: [{ id: 1, state: 'MISSING', gap: 'WINDOW_EXPIRED' }],
      rounds: [{ started: stamp('14:05:15'), phase: 'COMPLETE', received: 2, current: 2, timedOut: 0,
        requested: 2, account: 'WINDOW_EXPIRED', latest: stamp('14:05:00') }] }],
  });
  fireEvent.click(await screen.findByRole('button', { name: '筛选 #1 缺决策 1' }));
  expect(screen.getByText('无决策点 · 末次记录为超出五分钟决策窗口，未入账')).toBeVisible();
  expect(screen.queryByText(/各轮当期覆盖均为零/)).toBeNull();
});

it('来源时间通过但窗口价量损坏时保留决策并显示输入异常', async () => {
  show({ result: 'REVIEW', closed: true, reconciled: 1, accounts: [
    { ...daily, due: 1, points: 1, archived: 1, used: 2, timed: 1, verified: 1, invalid: 1 },
  ] }, {
    slots: [{ at: '14:05', polls: 1, batch: null, decision,
      checks: [{ ...point, verified: 1, invalid: 1, reasons: { INVALID_WINDOW: 1 } }] }],
  });
  fireEvent.click(await screen.findByRole('button', { name: '筛选 #1 输入未通过 1' }));
  expect(screen.getByText('#1 行情窗口数据异常 1 只')).toBeVisible();
  expect(screen.queryByRole('button', { name: '筛选 #1 缺决策 1' })).toBeNull();
});

it('旧档缺记录时不显示零缓存，未通过与缓存两个入口都可定位到问题时点', async () => {
  show({ result: 'REVIEW', closed: true, reconciled: 0, accounts: [
    { ...daily, verified: 2, invalid: 2, cached: 2 }, { ...daily, id: 91, timed: 0, archived: 0, used: 0, verified: 0 },
  ] }, {
    comparison: { id: 91, inputs: { '14:05': null, '14:10': null } },
    slots: [
      { at: '14:05', polls: 1, batch: null, decision: { inputs: { ...inputs, primary: 0, cached: 2 } },
        checks: [{ ...point, verified: 0, invalid: 2, reasons: { STALE_FALLBACK: 2 } }, { id: 91, state: 'NO_ARCHIVE' }] },
      { at: '14:10', polls: 1, batch: null, decision, checks: [point, { id: 91, state: 'NO_ARCHIVE' }] },
    ],
  });
  expect(await screen.findByText('入口留存 0/2 轮')).toBeVisible();
  expect(screen.getByText('缺少可读归档，无法核对输入')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '筛选 #91 缺归档 2' }));
  expect(screen.getByText('#91 · 缺归档 · 2 个时点')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '筛选 #1 输入未通过 2' }));
  expect(screen.getByText('#1 · 输入未通过 · 1 个时点')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '筛选 #1 已用缓存 2' }));
  expect(screen.getByText('#1 已用缓存 2 只')).toBeVisible();
  expect(screen.queryByText(/缓存拦截/)).toBeNull();
});

it('分开显示入口目标命中、跳过和可用耗时样本，全天与时段独立切换', async () => {
  const stats = { attempts: 2, ok: 1, skipped: 0, samples: 2, p50Ms: 0, p95Ms: 187, maxMs: 187 };
  const feed = {
    tracked: 1, requested: 2, routes: { primary: { OK: 1, LATE_BAR: 1 }, standby: { CIRCUIT_OPEN: 1 } },
    outcomes: { FRESH_PRIMARY: 1, UNAVAILABLE: 1 }, maxDurationMs: 187, maxStaleSeconds: null,
    routeStats: { primary: stats, standby: { attempts: 0, ok: 0, skipped: 1, samples: 0, p50Ms: null, p95Ms: null, maxMs: null } },
  };
  show({ result: 'VERIFIED', closed: true, reconciled: 2, accounts: [daily] }, {
    slots: [{ at: '14:05', polls: 1, batch: null, decision, checks: [point], feed }],
    feed: { ...feed, tracked: 2, routeStats: { ...feed.routeStats, primary: { ...stats, attempts: 4, ok: 3, samples: 4 } } },
  });
  expect(await screen.findByText('收盘核验 · 账户输入通过')).toBeVisible();
  const timings = within(screen.getByRole('table', { name: '入口尝试与耗时（毫秒）' }));
  expect(timings.getByRole('row', { name: '主入口 1/2 0 2 0 187 187' })).toBeVisible();
  expect(timings.getByRole('row', { name: '备用入口 未尝试 1 无样本 — — —' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '全天' }));
  expect(timings.getByRole('row', { name: '主入口 3/4 0 4 0 187 187' })).toBeVisible();
});
