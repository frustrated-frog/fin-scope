import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { PortfolioOrders } from './PortfolioOrders';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
it('shows a child fill and amends only the selected live remainder', async () => {
  const parent = {
    planAt: '2026-11-26T15:00:00+08:00',
    code: 'A',
    side: 'BUY',
    quantity: 600,
    done: 200,
    status: '部分成交',
    method: 'TWAP',
    referencePrice: 10,
    sources: { 14: { weight: 0.24, at: '2026-11-26T14:45:00+08:00' } },
    children: [
      {
        at: '2026-11-27T09:35:00+08:00',
        sent: 200,
        filled: 200,
        remaining: 400,
        price: 10.02,
        fee: 5,
        action: '成交',
        reason: '按本时段行情成交',
      },
    ],
  };
  const journal = { day: '2026-11-26', days: ['2026-11-26'], orders: [parent], stockNames: { A: '甲公司' } };
  vi.mocked(api).mockImplementation(async (url, init) => {
    if (url.endsWith('/amend')) {
      expect(JSON.parse(String(init?.body))).toEqual({
        planAt: parent.planAt,
        code: 'A',
        done: 200,
        quantity: 600,
        remaining: 100,
      });
      return { ...journal, orders: [{ ...parent, quantity: 300 }] };
    }
    return journal;
  });
  const user = userEvent.setup(),
    changed = vi.fn();
  render(
    <PortfolioOrders id={7} source="account" running revision={1} member={() => '趋势策略'} onChange={changed} />,
  );
  expect(await screen.findByRole('table', { name: '子单执行明细' })).toBeVisible();
  expect(screen.getByText('趋势策略')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '调整剩余委托' }));
  await user.type(screen.getByLabelText('新余量（股）'), '100');
  await user.click(screen.getByRole('button', { name: '确认缩量' }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(screen.getByText('200 / 300 股')).toBeVisible();
});
