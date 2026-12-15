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
    const data = url.endsWith('topics') ? { topics: [], totals: {} } :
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
  expect(await screen.findByRole('alert')).toHaveTextContent('市场行情');
  await user.click(screen.getByRole('button', { name: '行业财报' }));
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
  expect(request).toHaveBeenCalledTimes(6);
});
