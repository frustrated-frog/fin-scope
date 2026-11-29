import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { PortfolioAllocation } from './PortfolioAllocation';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
afterEach(() => vi.resetAllMocks());

const names = { A: '第一策略', B: '第二策略', C: '第三策略' };
const initial = [
  { key: 'A', weight: 55 },
  { key: 'B', weight: 45 },
];
const assets = initial.map((a) => ({ key: a.key, count: 24, basis: ['收盘账本净值'] }));
const coverage = { count: 24, first: '2026-04-01', last: '2026-05-12', assets };
const point = {
  annualVol: 0.14,
  annualReturn: 0.084,
  weights: [0.5, 0.4],
  cash: 0.1,
  riskShares: [0.6, 0.4],
  turnover: 0.1,
  cost: 0.0001,
};

it('calculates only on request, shows the comparison, and clears stale results after an edit', async () => {
  vi.mocked(api).mockResolvedValue({
    state: 'READY',
    coverage,
    reference: point,
    target: point,
    frontier: [point],
    active: [{ kind: 'CAP', index: 0 }],
    budgets: [0.5, 0.5],
    correlation: [
      [1, 0.5],
      [0.5, 1],
    ],
  });
  render(<PortfolioAllocation source="FORWARD" names={names} initial={initial} asOf="2026-05-12" />);
  fireEvent.click(screen.getByText('策略资金配置'));
  expect(api).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '计算目标配置' }));
  expect(await screen.findByRole('img', { name: /有效前沿/ })).toBeInTheDocument();
  const [path, req] = vi.mocked(api).mock.calls[0];
  expect(path).toBe('/api/quant/portfolio-allocation');
  expect(JSON.parse(String(req?.body))).toMatchObject({
    source: 'FORWARD',
    policy: { cash: 0.1 },
    assets: [
      { key: 'A', current: 0.55 },
      { key: 'B', current: 0.45 },
    ],
  });
  expect(screen.getByText(/达到上限的约束.*第一策略权重/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('第一策略参考权重'), { target: { value: '56' } });
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '计算目标配置' })).toBeDisabled();
});

it('shows coverage gaps without generating an illustrative curve', async () => {
  vi.mocked(api).mockResolvedValue({
    state: 'INSUFFICIENT_DATA',
    coverage: { ...coverage, count: 2 },
    message: '共同样本不足',
  });
  render(<PortfolioAllocation source="STOCK" names={names} initial={initial} />);
  fireEvent.click(screen.getByText('多资产组合配置'));
  fireEvent.change(screen.getByLabelText('加入配置对象'), { target: { value: 'C' } });
  fireEvent.click(screen.getByRole('button', { name: '计算目标配置' }));
  expect(await screen.findByText('共同样本不足')).toBeInTheDocument();
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  const [, req] = vi.mocked(api).mock.calls[0];
  expect(JSON.parse(String(req?.body)).assets).toHaveLength(3);
});
