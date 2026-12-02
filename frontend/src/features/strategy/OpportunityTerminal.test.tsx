import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { OpportunityTerminal } from './OpportunityTerminal';
import {AccountRanking} from './AccountRanking';
vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
beforeEach(() => vi.resetAllMocks());
it('filters frozen opportunities and separates experimental advice and fills', async () => {
  vi.mocked(api).mockResolvedValue({
    day: '2026-12-03',
    dates: ['2026-12-03'],
    accounts: [{ id: 'A06/rev2', title: '两日反转' }],
    history: { metrics: [], events: [] },
    frames: {},
    reversal: [],
    rows: [
      { account: 'A06/rev2', name: '候选甲', code: '000001', stage: '新增机会' },
      {
        account: 'A06/rev2',
        name: '委托乙',
        code: '000002',
        stage: '等待入场',
        order: { side: 'BUY', maxShares: 100 },
      },
    ],
  });
  render(<OpportunityTerminal />);
  fireEvent.click(await screen.findByRole('button', { name: /等待入场/ }));
  expect(screen.queryByRole('button', { name: /候选甲/ })).toBeNull();
  expect(screen.getByText(/尚无成交记录/)).toBeVisible();
  expect(screen.getByText(/买入 · 100 股/)).toBeVisible();
});
it('requires explicit confirmation before altering a running account', async () => {
  vi.mocked(api).mockResolvedValue({
    dates: [],
    rows: [{ id: 'A07/event', title: '事件账户', state: 'OPENED', days: 0, reason: '缺少收盘' }],
  });
  render(<AccountRanking onChange={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: '切换至 V2' }));
  fireEvent.click(screen.getByText('取消'));
  expect(vi.mocked(api)).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText('暂停'));
  fireEvent.click(screen.getByText('确认操作'));
  await waitFor(() =>
    expect(vi.mocked(api).mock.calls.some(([, v]) => String(v?.body).includes('"action":"PAUSED"'))).toBe(
      true,
    ),
  );
});
