import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { DailyAnalytics } from './DailyAnalytics';
import type { QuantExperiment } from './quantTypes';

vi.mock('../../shared/api/client', () => ({ api: async () => [] }));
it('选择月底时按相同的日期核对日频持仓与成交', async () => {
  const experiment: QuantExperiment = {
    id: 1,
    strategyVersionId: 1,
    datasetFingerprint: 'fixture',
    engineVersion: 'v1',
    status: 'SUCCEEDED',
    result: {
      metrics: {
        totalReturn: 0.02,
        annualizedReturn: 0,
        annualizedVolatility: 0,
        maxDrawdown: 0,
        sharpeRatio: 0,
        calmarRatio: 0,
        winRate: 0,
        turnover: 0,
        tradeCount: 1,
        benchmarkReturn: 0,
        excessReturn: 0.02,
      },
      equityCurve: ['2026-01-29', '2026-01-30', '2026-02-02'].map((tradeDate, i) => ({
        tradeDate,
        portfolioNav: 1 + i * 0.01,
        benchmarkNav: 1,
        drawdown: 0,
      })),
      positions: [],
      warnings: [],
      annualPerformance: [],
      trades: [
        {
          tradeDate: '2026-01-30',
          signalDate: '2026-01-29',
          instrumentCode: 'A',
          side: 'BUY',
          quantity: 100,
          price: 8,
          fee: 5,
        },
      ],
    },
  };
  render(<DailyAnalytics experiment={experiment} spec={null} />);
  await userEvent.click(screen.getByRole('button', { name: '2026年1月区间' }));
  const panel = screen.getByRole('heading', { name: '2026-01-30 持仓与成交' }).closest('section')!;
  expect(within(panel).getByText('买入 100 股')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '全区间' }));
  expect(screen.getByRole('heading', { name: '2026-02-02 持仓与成交' })).toBeVisible();
});
