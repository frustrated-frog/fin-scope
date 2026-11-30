import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { ForwardPerformanceLedger, PerformanceLedger } from './PerformanceLedger';

const dates = ['2026-11-23', '2026-11-24', '2026-11-25'];
const report = {
  state: 'READY', start: dates[0], end: dates[2], dates, opening: 1000, closing: 1016, net: 16, market: -120,
  marketOpening: 1000, gap: 136, maxDrawdown: 0, fees: 5, covered: 2, names: {},
  rows: [
    { start: dates[0], end: dates[1], daily: true, opening: 1000, closing: 1009, net: 9, market: -200,
      marketClosing: 800, gap: 209, cash: 898, stocks: [{ code: '600001', net: 8, fees: 2, openingValue: 0,
        closingValue: 110, stale: false }], fees: 2, fills: 1, rights: 1, residual: 0 },
    { start: dates[1], end: dates[2], daily: true, opening: 1009, closing: 1016, net: 7,
      market: 80, marketClosing: 880, gap: -73, cash: 1015, stocks: null, fees: 3, fills: 1, rights: null, residual: null },
  ],
};

test('opens the largest gap, drills to a missing attribution, and requests a rebased interval', async () => {
  const user = userEvent.setup();
  const fetch = vi.fn(async (path: string) => apiResponse(path.includes('&start=') ? {
    ...report, start: dates[1], opening: 1009, rows: report.rows.slice(1), covered: 1,
  } : report));
  vi.stubGlobal('fetch', fetch);
  render(<PerformanceLedger version={8} source="HISTORY" stockNames={{ '600001': '示例股票' }}/>);
  expect(await screen.findByText('示例股票')).toBeVisible();
  expect(screen.getByRole('button', { name: dates[1] })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByText('600001')).toBeNull();
  await user.click(screen.getByRole('button', { name: dates[2] }));
  expect(within(screen.getByRole('region', { name: '所选区间贡献' })).getByText(/个股贡献待核实/)).toBeVisible();
  await user.selectOptions(screen.getByLabelText('期初收盘'), dates[1]);
  expect(await screen.findByText('基准已对齐 1 / 1 段')).toBeVisible();
  expect(fetch.mock.calls.map(([p]) => p)).toEqual([
    '/api/quant/paper/versions/8/performance-ledger?source=HISTORY',
    '/api/quant/paper/versions/8/performance-ledger?source=HISTORY&start=2026-11-24&end=2026-11-25',
  ]);
});

test('simulated performance reads its own ledger only when expanded', async () => {
  const fetch = vi.fn(async (_: string) => apiResponse({ state: 'INSUFFICIENT_CLOSES', dates: dates.slice(0, 1) }));
  vi.stubGlobal('fetch', fetch);
  render(<ForwardPerformanceLedger version={1}/>);
  expect(fetch).not.toHaveBeenCalled();
  await userEvent.click(screen.getByText('查看模拟区间绩效与逐日核对'));
  expect(await screen.findByText(/目前有 1 个有效收盘日/)).toBeVisible();
  expect(fetch.mock.calls[0][0]).toBe('/api/quant/paper/versions/1/performance-ledger?source=FORWARD');
});

test('links the curve, stock detail, fills and dated AI explanation', async () => {
  const user = userEvent.setup();
  const fetch = vi.fn(async (path: string) => apiResponse(path.includes('/lesson?') ?
    { model: 'Luna', observation: '本段来自账本', calculation: '9 元', limits: '两个收盘时点' } : report));
  vi.stubGlobal('fetch', fetch);
  render(<PerformanceLedger version={8} source="HISTORY" stockNames={{ '600001': '示例股票' }} trades={[
    { at: dates[1] + 'T11:00:00', available: dates[1] + 'T10:55:00', action: '成交', code: '600001', side: 'BUY', reason: '测试信号', quantity: 10, price: 10, fee: 2 },
  ]}/>);
  const detail = await screen.findByRole('region', { name: '所选区间贡献' });
  await user.click(within(detail).getByRole('button', { name: /示例股票/ }));
  expect(screen.getByText(/10 股 × ¥ 10/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'AI 解释这一天' }));
  expect(await screen.findByText('本段来自账本')).toBeVisible();
  expect(fetch.mock.calls.slice(-1)[0]?.[0]).toContain('day=' + dates[1]);
  await user.hover(screen.getByRole('img').querySelector('[data-day="2026-11-25"]')!);
  expect(within(detail).getByText(dates[2] + ' 损益明细')).toBeVisible();
  expect(screen.queryByText('本段来自账本')).toBeNull();
});
