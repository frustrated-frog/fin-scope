import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { StrategyBasket } from './StrategyBasket';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
afterEach(() => vi.resetAllMocks());
const endpoint = '/api/quant/strategy-baskets';
const sources = ['趋势', '反转'].map((name, i) => ({
  id: i + 4,
  name,
  family: i ? 'REVERSION' : 'TREND',
  historyDays: 3,
  account: 'RUNNING',
  forwardDays: 0,
}));
const sleeves = sources.map((s) => ({
  version: s.id,
  name: s.name,
  initial: 0.5,
  final: 0.5,
  contribution: 0,
  feeRate: null,
  observed: 3,
  first: '2026-11-25',
  last: '2026-11-27',
  missing: [],
}));
const curve = ['2026-11-25', '2026-11-26', '2026-11-27'].map((day) => ({
  day,
  nav: 1,
  legs: [1, 1],
  benchmark: 1,
}));
const report = {
  common: 3,
  sleeves,
  curve,
  drawdown: { start: '2026-11-25', end: '2026-11-26', change: 0, contributions: [0, 0] },
  pairs: [],
  dailySamples: 2,
  exposure: { day: '2026-11-27', cash: 1, receivable: 0, missing: [], holdings: [], industries: [] },
};
it('keeps forward books separate and carries the attribution date into the holdings query', async () => {
  vi.mocked(api).mockImplementation(async (path, opts) => {
    if (path === endpoint) {
      return { sources, saved: [] };
    }
    const query = JSON.parse(String(opts?.body));
    if (query.mode === 'FORWARD') {
      return { common: 0, sleeves, curve: [] };
    }
    return { ...report, exposure: { ...report.exposure, day: query.day ?? report.exposure.day } };
  });
  render(<StrategyBasket onBack={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: '看期初持仓' }));
  expect(await screen.findByText('2026-11-25 收盘')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '持续模拟' }));
  expect(await screen.findByText('尚无共同收盘记录')).toBeInTheDocument();
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
});
it('only saves the applied allocation and restores a saved recipe', async () => {
  const saved = {
    id: 7,
    mode: 'HISTORY',
    sleeves: [
      { version: 4, bps: 2000 },
      { version: 5, bps: 8000 },
    ],
  };
  vi.mocked(api).mockImplementation(async (path) =>
    path === endpoint ? { sources, saved: [saved] } : path.endsWith('/save') ? saved : report,
  );
  render(<StrategyBasket onBack={() => {}} />);
  await screen.findByRole('img');
  fireEvent.change(screen.getByLabelText('策略 1 权重'), { target: { value: '60' } });
  expect(screen.getByRole('button', { name: '计算组合' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '保存组合' })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('已保存的组合'), { target: { value: '7' } });
  await screen.findByRole('img');
  fireEvent.click(screen.getByRole('button', { name: '保存组合' }));
  await waitFor(() =>
    expect(vi.mocked(api).mock.calls.find(([p]) => p.endsWith('/save'))?.[1]?.body).toBe(
      JSON.stringify({ mode: saved.mode, sleeves: saved.sleeves }),
    ),
  );
});
