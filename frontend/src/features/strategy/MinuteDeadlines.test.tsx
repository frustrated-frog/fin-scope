import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteDeadlines, type DeadlineAudit } from './MinuteDeadlines';
import { MinuteSources, type SourceAudit } from './MinuteSources';

const day = '2026-12-09';
const time = (clock: string) => day + 'T' + clock + '+08:00';
const row = {
  id: 3, at: '09:55', started: time('09:59:48'), finished: time('10:00:26.460000'),
  outcome: 'COMMITTED' as const, overtimeMs: 26460,
};
const audit: DeadlineAudit = {
  accounts: 23, committed: 403, late: 3, expired: 1, unverified: 1,
  rows: [
    { ...row, signals: [{
      action: '信号', side: 'SELL', code: '002571', availableAt: time('10:00:26.456692'),
      resolution: { at: time('10:15:00'), action: '未成交', reason: '委托过期' },
    }] },
    { ...row, id: 14, signals: [] },
    { ...row, id: 15 },
    { ...row, id: 42, at: '10:15', started: time('10:16:01'), finished: time('10:20:00.001000'),
      overtimeMs: 1, outcome: 'WINDOW_EXPIRED' },
  ],
};

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, '', '/');
});

it('链接自动定位全账户晚发记录，区分处理结束、信号可用、缺证及已回滚', async () => {
  window.history.replaceState({}, '', '/?minuteDay=' + day + '&minuteAt=09%3A55#minute-sources');
  const source: SourceAudit = { day, deadlines: audit, polls: { runs: 2 },
    slots: ['09:55', '10:15'].map(at => ({ at, decision: null, batch: null, polls: 1 })) };
  vi.spyOn(client, 'api').mockResolvedValue({ days: [day], audit: source });
  render(<MinuteSources tick={0} linked />);
  const table = await screen.findByRole('table', { name: '普通模拟各账户跨窗口记录' });
  expect(table).toBeVisible();
  expect(screen.getByText(/确认晚发 1 条信号/)).toBeVisible();
  expect(screen.getByText(/时间待核实 1 次/)).toBeVisible();
  expect(within(table).getByText('002571 · 10:00:26.456')).toBeVisible();
  expect(within(table).getByText(/卖出信号 · 10:15 未成交 · 委托过期/)).toBeVisible();
  expect(within(table).getByText('未见晚发信号')).toBeVisible();
  expect(within(table).getByText('缺少可核对的账本事件')).toBeVisible();
  expect(within(table).getByText('已回滚，未入账')).toBeVisible();
  expect(within(table).getByText('0.001')).toBeVisible();
  fireEvent.click(within(table).getByRole('button', { name: '定位 #42 收线 10:15' }));
  expect(within(table).getByText('#42').closest('tr')).toHaveAttribute('aria-current', 'true');
  expect(new URLSearchParams(location.search).get('minuteAt')).toBe('10:15');
});

it('无处理记录时不报零回滚，有未核实信号时不显示未见晚发', () => {
  const props = { day, active: row.at, locate: vi.fn() };
  const view = render(<MinuteDeadlines {...props} audit={{ ...audit, accounts: 0, rows: [] }} />);
  expect(screen.getByText(/缺少入账或过期回滚/)).toBeVisible();
  expect(screen.queryByText(/过期回滚 0 次/)).toBeNull();
  view.rerender(<MinuteDeadlines {...props} audit={{
    ...audit, accounts: 1, late: 1, rows: [{ ...row, signals: [], unverifiedSignals: 1 }],
  }} />);
  fireEvent.click(screen.getByText(/普通模拟时限/));
  expect(screen.getByText(/1 条信号时间待核实/)).toBeVisible();
  expect(screen.queryByText('未见晚发信号')).toBeNull();
});
