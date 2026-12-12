import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { DatedStockSelection, type Selection } from './DatedStockSelection';

it('按冻结规则展示行业组合、补数结果和实际配置方式', () => {
  const selection: Selection = {
    mode: 'MARKET_MINUTE', names: { A: '样本甲' },
    rule: { filters: [], count: 2, descending: true, rankBy: 'cap', industryRelative: true,
      factors: [{ field: 'roe', weight: 2 }, { field: 'pb', weight: -1 }] },
    sessions: { '2026-12-09': { universe: 60, candidates: ['A', 'B'], ready: ['A'], supplemented: 1,
      minuteGaps: { PRICE_CONFLICT: 1 }, weights: { A: .2 },
      allocations: [{ method: 'RISK_PARITY', horizon: 5, intervals: 12 }, null] } },
  };
  const view = render(<DatedStockSelection selection={selection} />);
  expect(screen.getByText(/行业内百分位/)).toHaveTextContent('ROE × 2、市净率 × -1');
  expect(screen.getByText(/其中补齐/)).toHaveTextContent('价格冲突 1 只');
  expect(screen.getByText(/风险平价/)).toHaveTextContent('12 个不重叠区间');
  expect(screen.getByText('20.0%')).toBeInTheDocument();
  view.rerender(<DatedStockSelection selection={{ ...selection, mode: 'MARKET_DAILY',
    rule: { filters: [], count: 2, descending: false, rankBy: 'cap' } }} />);
  expect(screen.getByText(/总市值升序/)).toHaveTextContent('日线直接回测');
  expect(screen.queryByText(/其中补齐/)).toBeNull();
});
