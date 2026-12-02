import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { AlphaPair, type Pair } from './AlphaPair';

it('separates a matching rehearsal from executed trades and carries no synthetic return', () => {
  const book = { cash: 10000, fees: 0, fills: 0, positions: {} };
  const block = { book, orders: [], targets: { '600001': 100 }, reason: '测试持仓', state: '固定规则' };
  const pair: Pair = {
    created: '2026-12-02T12:00:00+08:00',
    first: '2026-12-03',
    spec: { title: 'A03' },
    status: '已开户',
    books: { fixed: book, managed: book },
    curve: [],
    plans: {},
    preview: {
      day: '2026-12-02',
      status: '演练 · 无委托执行',
      arms: { fixed: block, managed: { ...block, state: 'Codex' } },
    },
  };
  render(<AlphaPair pair={pair} />);
  expect(screen.getByText('两组目标持仓一致')).toBeInTheDocument();
  expect(screen.getByText(/尚无前向收盘记录/)).toBeInTheDocument();
  expect(screen.getByText('样本未满')).toBeInTheDocument();
});
