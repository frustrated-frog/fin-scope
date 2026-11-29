import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { CapitalStudy } from './CapitalStudy';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
afterEach(() => vi.resetAllMocks());
const endpoint = '/api/quant/capital-studies';
const catalog = { sources: [{ id: 8, name: '双均线', days: 37, capital: 10000 }], studies: [] };
const days = ['2026-11-25', '2026-11-26', '2026-11-27'];
const samples = days.map((day, i) => ({
  day,
  equity: 10000 + i * 20,
  cash: 5000,
  marketDay: '2026-11-24',
  drawdown: 0,
  fees: i,
  dayFees: i,
  fills: i,
  target: 0.5,
  actual: 0.45,
  decision: { signal: 0.65, ceiling: 0.8, target: 0.5 },
  targets: { '601288': 0.5 },
  executions: [],
  blockers: [],
}));
const report = {
  id: 1,
  name: '双均线',
  version: 8,
  method: 'TREND',
  capital: 10000,
  first: days[0],
  last: days[2],
  market: [
    {
      day: '2026-11-24',
      trend: 'UP',
      return20: 0.035,
      vol20: 0.12,
      breadth: null,
      publishedStage: 'RANGE_ROTATION',
    },
  ],
  names: { '601288': '农业银行' },
  accounts: {},
  calibration: { first: '2026-10-12', last: '2026-11-24', days: 24, fixed: 0.35, meanTarget: 0.31 },
  legs: ['DYNAMIC', 'MATCHED', 'FIXED'].map((leg) => ({
    leg,
    net: 0.01,
    drawdown: 0.02,
    meanActual: 0.45,
    meanTarget: 0.5,
    fees: 2,
    slippage: 1,
    fills: 2,
    daily: samples,
  })),
};
it('runs the selected experiment and opens the matched independent account only after deployment', async () => {
  const open = vi.fn();
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === endpoint) {
      return catalog;
    }
    if (path.endsWith('/accounts')) {
      return { DYNAMIC: 14, MATCHED: 15 };
    }
    return report;
  });
  render(<CapitalStudy onAccount={open} onBack={vi.fn()} />);
  await screen.findByRole('option', { name: /#8 双均线/ });
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '运行三组对照' }));
  expect(await screen.findByText(/农业银行 50.0%/)).toBeInTheDocument();
  expect(screen.queryByText('601288')).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('slider'), { target: { value: '0' } });
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', days[0]);
  fireEvent.click(screen.getByRole('button', { name: '回撤' }));
  expect(screen.getByRole('img', { name: /日末回撤/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '启动两组模拟' }));
  fireEvent.click(await screen.findByRole('button', { name: '匹配固定仓位账户 ↗' }));
  expect(open).toHaveBeenCalledWith(15);
});
it('separates the archived market classification from the historical price reconstruction', async () => {
  vi.mocked(api).mockImplementation(async (path) => (path.endsWith('/market') ? report.market : catalog));
  render(<CapitalStudy onAccount={vi.fn()} onBack={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: '历史市场状态' }));
  expect(await screen.findByRole('cell', { name: '震荡轮动' })).toBeInTheDocument();
  expect(screen.getByRole('cell', { name: '上涨' })).toBeInTheDocument();
});
