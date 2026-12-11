import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';

import { api } from '../../shared/api/client';
import { DashboardIntelligenceDeck } from './DashboardIntelligenceDeck';

vi.mock('../../shared/api/client', () => ({
  api: vi.fn()
}));

const mockedApi = vi.mocked(api);

beforeEach(() => {
  mockedApi.mockReset();
  mockedApi.mockImplementation(async (path: string) => {
    if (path.startsWith('/api/global-markets/')) {
      const id = path.split('/').pop();
      return {
        series: {
          symbol: id,
          source: 'MOCK',
          asOf: '2026-12-11T15:00:00+08:00',
          price: id === 'XAU' ? 2685.4 : id === 'BTC' ? 98420.5 : 3740.2,
          reference: id === 'XAU' ? 2650.0 : id === 'BTC' ? 96000.0 : 3800.0,
          closes: {
            '2026-12-09': 2630,
            '2026-12-10': 2650,
            '2026-12-11': 2685.4
          }
        },
        fallback: false,
        retrievedAt: '2026-12-11T15:00:00Z'
      };
    }
    if (path === '/api/market-pulse/latest') {
      return {
        businessDate: '2026-12-11',
        qualityStatus: 'READY',
        regime: {
          marketStage: 'RANGE_ROTATION',
          confidenceScore: 76,
          trendState: 'RANGE',
          liquidityState: 'EXPANDING',
          riskAppetiteState: 'NEUTRAL',
          rotationState: 'FAST'
        },
        breadth: {
          advanceCount: 3120,
          flatCount: 180,
          declineCount: 1840,
          advanceRatio: 0.607,
          medianChangePct: 0.86,
          totalAmount: 1_840_000_000_000
        },
        sectors: [
          { sectorCode: 'BK01', sectorName: '半导体', return1d: 3.42, rotationScore: 86 },
          { sectorCode: 'BK02', sectorName: '算力服务', return1d: 2.65, rotationScore: 82 },
          { sectorCode: 'BK03', sectorName: '煤炭开采', return1d: -1.94, rotationScore: 31 },
          { sectorCode: 'BK04', sectorName: '银行', return1d: -0.82, rotationScore: 42 }
        ]
      };
    }
    if (path === '/api/watchlist') {
      return [
        { id: 1, code: '600519', type: 'STOCK', name: '贵州茅台', price: 1520.5, changePct: 2.35, quoteValid: true },
        { id: 2, code: '300750', type: 'STOCK', name: '宁德时代', price: 248.1, changePct: -3.12, quoteValid: true }
      ];
    }
    if (path === '/api/quant/stock-discoveries/latest') {
      return {
        report: {
          as_of_date: '2026-12-11',
          candidates: [
            { code: '688981', name: '中芯国际', admitted: true, sector_names: ['半导体', '晶圆代工'] }
          ]
        }
      };
    }
    return {};
  });
});

test('renders cross-asset ribbon, market pulse structure, and watchlist/discovery switcher', async () => {
  const onChangeView = vi.fn();
  render(<DashboardIntelligenceDeck onChangeView={onChangeView} />);

  await waitFor(() => {
    expect(screen.getByText('震荡轮动')).toBeInTheDocument();
  });

  expect(screen.getByText('现货黄金')).toBeInTheDocument();
  expect(screen.getByText('比特币')).toBeInTheDocument();
  expect(screen.getByText('以太坊')).toBeInTheDocument();
  expect(screen.getByText('60.7%')).toBeInTheDocument();
  expect(screen.getByText('1.84 万亿')).toBeInTheDocument();
  expect(screen.getByText('半导体')).toBeInTheDocument();
  expect(screen.getByText('宁德时代')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: /现货黄金/ }));
  expect(onChangeView).toHaveBeenCalledWith('globalMarkets', 'XAU');

  await userEvent.click(screen.getByRole('tab', { name: '策略发现' }));
  expect(screen.getByText('中芯国际')).toBeInTheDocument();

  await userEvent.click(screen.getByRole('button', { name: /中芯国际/ }));
  expect(onChangeView).toHaveBeenCalledWith('strategy');
});
