import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { MarketSnapshot } from './MarketSnapshot';
import type { MarketPulseWorkspace } from './marketPulseTypes';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));

const dates = ['2026-12-11', '2026-12-10', '2026-12-09'];
const workspace: MarketPulseWorkspace = {
  businessDate: dates[0], qualityStatus: 'READY',
  breadth: {
    businessDate: dates[0], validCount: 5580, sourceCode: 'TDX_OFFICIAL_DAILY_PACKAGE',
    advanceCount: 2924, flatCount: 177, declineCount: 2479, advanceRatio: 2924 / 5580,
    totalAmount: 17247.17e8, medianChangePct: .17,
    trendBreadth: { ma20Ratio: .68, ma20ValidCount: 4705 },
    history: [{ businessDate: dates[0], totalAmount: 4.42e12 }],
    indices: [{ code: 'A', businessDate: dates[1], name: '错日指数', return1d: 3 }]
  },
  sectors: [
    { sectorCode: 'A', sectorName: '小家电', rotationScore: 85, return1d: 4, mainNetInflow: -2e8 },
    { sectorCode: 'B', sectorName: '银行', rotationScore: 20, return1d: -1, mainNetInflow: 1e8 }
  ],
  historyPoints: [{ businessDate: dates[1], advanceRatio: .8368 }, { businessDate: dates[2], advanceRatio: .4 }]
};
const props = { workspace, dates, onLoad: vi.fn(), onOpenBreadth: vi.fn(), onOpenSector: vi.fn() };

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api).mockImplementation(async path => {
    const day = path.split('/').pop();
    return { businessDate: day, qualityStatus: 'READY',
      breadth: { businessDate: day, sourceCode: 'TENCENT_BATCH_A_SPOT', validCount: 5582, totalAmount: 16786.55e8,
        advanceRatio: day === dates[1] ? .8368 : .4, trendBreadth: { ma20Ratio: .4, ma20ValidCount: 281 } },
      sectors: [{ sectorName: '更名前', sectorCode: 'A', return1d: 1.66, mainNetInflow: -1e8 }] };
  });
});

test('compares actual snapshots, flags coverage and source changes and does not borrow sample turnover', async () => {
  render(<MarketSnapshot {...props} />);
  expect(await screen.findByText('+2.74%')).toBeVisible();
  expect(screen.getByText('17,247.17')).toBeVisible();
  expect(screen.getByText(/样本 281 → 4,705，不比较/)).toBeVisible();
  expect(screen.getByText(/来源有变化/)).toBeVisible();
  expect(screen.queryByText('错日指数')).not.toBeInTheDocument();
  expect(screen.getByText('-31.28个百分点')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /2026-12-09 上涨占比/ }));
  expect(screen.getByLabelText('速读对照日')).toHaveValue(dates[2]);
  expect(await screen.findByText('+12.40个百分点')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /2026-12-11 上涨占比/ }));
  expect(screen.queryByText('+12.40个百分点')).not.toBeInTheDocument();
  expect(props.onLoad).not.toHaveBeenCalled();
});

test('matches sectors by code and keeps units, ordering and links when switching metrics', async () => {
  render(<MarketSnapshot {...props} />);
  const table = within(screen.getByRole('table', { name: '行业指标排行' }));
  expect(await table.findByText('+2.34')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '净流入' }));
  expect(table.getAllByRole('rowheader')[0]).toHaveTextContent('银行');
  fireEvent.click(screen.getByRole('button', { name: /高到低/ }));
  expect(table.getAllByRole('rowheader')[0]).toHaveTextContent('小家电');
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '家电' } });
  expect(table.getAllByRole('rowheader')).toHaveLength(1);
  expect(table.getAllByRole('cell').map(cell => cell.textContent)).toEqual(['-1.00', '-2.00', '-1.00']);
  fireEvent.click(table.getByRole('button', { name: '小家电' }));
  expect(props.onOpenSector).toHaveBeenCalledWith('A');
});

test('keeps the selected date when the comparison returns an unrelated snapshot', async () => {
  vi.mocked(api).mockResolvedValueOnce(workspace);
  render(<MarketSnapshot {...props} />);
  expect(await screen.findByText(/对照日快照缺失/)).toBeVisible();
  expect(screen.getByText('17,247.17')).toBeVisible();
  expect(screen.queryByText('+2.74%')).not.toBeInTheDocument();
});
