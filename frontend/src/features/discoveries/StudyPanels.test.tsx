import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { DiscoveriesView } from './DiscoveriesView';
import { ReviewBoard } from './ReviewBoard';
import { TransmissionBoard } from './TransmissionBoard';
import type { Transmission, Trigger } from './studyModel';

const day = '2026-12-15';
const trigger: Trigger = { id: 37, kind: '板块分化', name: '电池 / 能源金属', sector: '电池',
  value: 60.73, prior: 30, matches: 0, day, seen: '2026-12-16T15:00' };
const archive = { events: [trigger], completed: [37], warnings: [], asOf: day, scannedAt: '2026-12-16T15:00' };
const none = { median: null, count: 0, positive: 0 };

it('loads exactly the linked case lazily and separates replay, zeroes, gaps and unfinished periods', async () => {
  const request = vi.fn(async (path: string) => {
    const data = path.endsWith('radar') ? { ...archive, checked: 100, skipped: 1, unavailable: [], signals: [{
      ...trigger, start: '2026-09-01', unit: '个百分点', source: '行情', detail: '样本', extremeDay: '2026-12-11',
      extreme: 54.44, recent: { '2026-12-14': -14.56, [day]: 60.73 }, sectors: []
    }] } : path.endsWith('reviews') ? archive : { event: trigger, left: '电池', right: '能源金属',
      windows: [
        { span: 1, end: '2026-12-16', outcome: { left: 0, right: 1, benchmark: -.2 }, similar: none, ordinary: none },
        { span: 3, end: '2026-12-18', outcome: null, similar: none, ordinary: none },
        { span: 5, end: null, outcome: null, similar: none, ordinary: none }
      ] };
    return { ok: true, text: async () => JSON.stringify({
      success: true, data, code: 'OK', message: '', traceId: 'test', timestamp: day
    }) };
  });
  vi.stubGlobal('fetch', request);
  const user = userEvent.setup();
  render(<DiscoveriesView />);
  await user.click(await screen.findByRole('button', { name: /查看后续验证/ }));
  expect(await screen.findByText('到期行情缺失')).toBeVisible();
  expect(screen.getByText('待到期')).toBeVisible();
  expect(screen.getByText('0.00%')).toBeVisible();
  expect(screen.getByText('原落后一方反超')).toBeVisible();
  expect(request.mock.calls.map(([path]) => path)).toEqual([
    '/api/discoveries/radar', '/api/discoveries/reviews', '/api/discoveries/reviews/37'
  ]);
  await user.click(screen.getByRole('button', { name: '当日捕获' }));
  expect(screen.queryByRole('article')).toBeNull();
});

it('skips pending events when filtering for records with at least one completed window', async () => {
  const user = userEvent.setup();
  const request = vi.fn(() => new Promise(() => {}));
  vi.stubGlobal('fetch', request);
  const pending = { ...trigger, day: '2026-12-16', id: 38 };
  render(<ReviewBoard data={{ ...archive, events: [pending, trigger] }}
    initial="" query="" setQuery={vi.fn()} version={0} />);
  expect(screen.getByRole('button', { name: /待验证/ })).toHaveAttribute('aria-current', 'true');
  await user.click(screen.getByRole('button', { name: '已有结果' }));
  expect(screen.queryByRole('button', { name: /待验证/ })).toBeNull();
  expect(screen.getByRole('button', { name: /2026-12-15/ })).toHaveAttribute('aria-current', 'true');
  expect(request).toHaveBeenLastCalledWith('/api/discoveries/reviews/37', expect.anything());
});

it('never silently substitutes another date when the radar has not yet been captured', () => {
  render(<ReviewBoard data={archive} initial="anomaly-板块分化-电池 / 能源金属-2026-12-16"
    query="" setQuery={vi.fn()} version={0} />);
  expect(screen.getByText(/所选异象尚未归档/)).toBeVisible();
  expect(screen.queryByRole('article')).toBeNull();
});

it('changes the whole chain together and uses absolute stock changes and complete curves', async () => {
  const dates = ['12-08', '12-09', '12-10', '12-11', '12-14', '12-15'].map(d => '2026-' + d);
  const data: Transmission = { day, routes: [{ dates, name: '电池链', question: '传导了吗？', caveat: '现货另计',
    stages: ['碳酸锂', '碳酸锂仓单', '能源金属', '电池'].map((name, i) => ({
      name, unit: i === 1 ? '原值' : '点', source: i >= 2 ? '同花顺行业指数' : '行情',
      values: [100, i === 2 ? null : 110, 120, 130, 140, 150]
    })), periods: [
      { span: 1, start: dates[4], changes: [-1, 4, 2, -2], flows: [] },
      { span: 5, start: dates[0], changes: [2, -312, -1, 3], flows: [] }
    ] }], warnings: [] };
  const review = vi.fn();
  const user = userEvent.setup();
  render(<TransmissionBoard data={data} initial="" review={review} />);
  expect(screen.getByText(/仓单减少 312/)).toBeVisible();
  expect(screen.getByRole('img')).toHaveAttribute('aria-label', '碳酸锂与电池变化');
  await user.click(screen.getByRole('button', { name: '1 日' }));
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('电池较能源金属弱 4.00');
  expect(screen.getByText('+4')).toBeVisible();
  await user.click(within(screen.getByRole('article')).getByRole('button', { name: '电池 ↗' }));
  expect(review).toHaveBeenCalledWith('电池');
});
