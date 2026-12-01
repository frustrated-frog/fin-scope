import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { ManagedPortfolio } from './ManagedPortfolio';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
it('runs the saved portfolio through replay and paper execution while keeping the scenario date out of the policy', async () => {
  const policy = {
    version: 14,
    second: 15,
    mode: 'portfolio',
    method: 'EQUAL',
    capital: 10000,
    split: 40,
    stockCap: 0.3,
    industryCap: 0.6,
    momentumCap: 1,
    riskCap: 0.25,
    riskDays: 10,
    benchmark: 'POOL',
    fraction: 1,
    participation: 0.05,
  };
  const spec = { name: '组合甲', policy, execution: 'TWAP', slots: 6, continuous: false };
  const snapshot = {
    at: null,
    planAt: null,
    reason: '等待收盘配置',
    holdings: {},
    equity: 10000,
    cash: 10000,
    net: 0,
    fees: 0,
    fills: 0,
    orders: [],
    lastOrders: [],
    trades: [],
    sourceFees: { 14: 0, 15: 0 },
  };
  const run = { snapshot, curve: [] };
  let saved = false,
    tested = false,
    running = false;
  const detail = () => ({
    id: 7,
    spec,
    stockNames: {},
    history: tested ? run : null,
    account: running ? { ...run, lifecycle: 'RUNNING' } : null,
    memberState: { 14: 'RUNNING', 15: 'RUNNING' },
  });
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path.endsWith('/portfolios')) {
      if (options?.method === 'POST') {
        const payload = JSON.parse(String(options.body));
        expect(payload.policy).toEqual(policy);
        expect(payload.execution).toEqual('TWAP');
        saved = true;
        return { id: 7 };
      }
      return saved ? [{ id: 7, spec }] : [];
    }
    if (path.endsWith('/BACKTEST')) {
      tested = true;
    }
    if (path.endsWith('/START')) {
      running = true;
    }
    return detail();
  });
  const user = userEvent.setup();
  render(
    <ManagedPortfolio body={JSON.stringify({ ...policy, date: '2026-11-26' })} member={(n) => '策略 ' + n} />,
  );
  await user.type(screen.getByLabelText('组合名称'), '组合甲');
  await user.selectOptions(screen.getByLabelText('执行算法'), 'TWAP');
  await user.click(screen.getByRole('button', { name: '保存当前配置' }));
  await user.click(await screen.findByRole('button', { name: '运行历史回测' }));
  expect(running).toBe(false);
  await user.click(await screen.findByRole('button', { name: '启动组合模拟' }));
  await waitFor(() =>
    expect(screen.getByRole('button', { name: '持续模拟' })).toHaveAttribute('aria-pressed', 'true'),
  );
  expect(screen.getByRole('button', { name: '暂停组合模拟' })).toBeInTheDocument();
});
