import { StrictMode } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { DiscoveriesView } from './DiscoveriesView';

function load() {
  const companies = Array.from({ length: 6 }, (_, i) => ({
    code: '00000' + i, sector: '芯片', name: '样本' + i, profit: i, priorProfit: 1, revenue: 7,
    peChange: 2, earningsChange: -1, capChange: .98
  }));
  const request = vi.fn(async (url: string) => {
    if (url.endsWith('tape')) {
      throw new Error('offline');
    }
    const data = url.endsWith('radar') ? {
      scannedAt: '2026-12-16T10:30', checked: 53, skipped: 1, unavailable: [], signals: [{
        name: '沪铝', kind: '仓单增减', unit: '原值', detail: '沪铝仓单', start: '2026-10-09',
        recent: { '2026-12-14': 3, '2026-12-15': 8 }, extremeDay: '2026-12-05', extreme: 6,
        prior: 30, matches: 0, source: '测试', sectors: []
      }]
    } : url.endsWith('indicators') ? {
      topics: [], sectors: [], unavailable: [], series: [
        { symbol: 'AL', name: '沪铝', sector: '工业金属', feed: 'WARRANT', unit: '原值', values: { '2026-12-15': 50 } }
      ]
    } : url.endsWith('topics') ? { topics: [], totals: {} } :
      { day: '2026-12-09', quarter: '2026-09-30', prior: '2026-06-30', base: '2026-09-01', interval: 60, companies };
    return { ok: true, text: async () => JSON.stringify({ success: true, data, code: 'OK', message: '', traceId: 't', timestamp: '' }) };
  });
  vi.stubGlobal('fetch', request);
  return request;
}

it('shows partial results, switches evidence and drills into a company outside the watchlist', async () => {
  const request = load();
  const user = userEvent.setup();
  render(<DiscoveriesView />);
  await user.click(screen.getByRole('button', { name: '行业财报' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('市场行情');
  const body = within(screen.getByRole('article'));
  expect(body.getByText('6 家 · 点列名排序，点公司看个股')).toBeVisible();
  await user.type(screen.getByRole('searchbox'), '000002');
  await user.click(body.getByRole('button', { name: /样本2/ }));
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('样本2与芯片的行业中位数');
  expect(screen.getByText('估值日 2026-12-09')).toBeVisible();
  await user.click(screen.getByText('← 返回行业'));
  await user.click(within(screen.getByRole('article')).getByRole('button', { name: /定价变化/ }));
  expect(screen.getByText('市值变化 ↓')).toBeVisible();
  expect(request).toHaveBeenCalledTimes(3);
});

it('supports an empty search and independent refresh', async () => {
  const request = load();
  const user = userEvent.setup();
  render(<DiscoveriesView />);
  await screen.findByRole('article');
  await user.type(screen.getByRole('searchbox'), '不存在');
  expect(screen.queryByRole('article')).toBeNull();
  await user.click(screen.getByRole('button', { name: /更新/ }));
  expect(request).toHaveBeenCalledTimes(2);
});

it('requests only the summary first and loads the matching archive in a single request', async () => {
  const request = load();
  const user = userEvent.setup();
  render(<StrictMode><DiscoveriesView /></StrictMode>);
  expect(await screen.findByRole('heading', { level: 2 })).toHaveTextContent('沪铝仓单数量 +8');
  expect(request.mock.calls.map(([url]) => url)).toEqual(['/api/discoveries/radar']);
  await user.click(screen.getByRole('button', { name: /查看沪铝的产业数据/ }));
  expect(await screen.findByRole('heading', { level: 2 })).toHaveTextContent('沪铝仓单数量 50');
  await user.click(screen.getByRole('button', { name: '市场异象' }));
  await user.click(screen.getByRole('button', { name: '产业跟踪' }));
  expect(request.mock.calls.map(([url]) => url)).toEqual(['/api/discoveries/radar', '/api/discoveries/indicators']);
});
