import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { AlphaMechanisms, type MechanismStudy } from './AlphaMechanisms';

it('switches mechanism, funding and sample, preserving zero fills and unknown correlation', () => {
  const day = '2026-11-02';
  const base = {
    key: 'a03',
    capital: 10000,
    net: 0.01,
    excess: 0.02,
    dd: 0.01,
    fees: 5,
    fills: 1,
    candidates: 1,
    corrA03: null,
    issues: {},
    curve: [{ day, net: 0.01, index: -0.01, weight: 0.5 }],
    orders: [],
    contributions: [],
  };
  const rows = [
    base,
    { ...base, key: 'event', fills: 0 },
    { ...base, key: 'event', capital: 100000, fills: 0 },
  ];
  const study: MechanismStudy = {
    start: day,
    split: day,
    end: day,
    symbols: 1,
    newsVersions: 0,
    methods: { a03: ['原始回踩', 20, '条件甲'], event: ['订单催化', 5, '条件乙'] },
    results: { 检验: rows, 开发: rows },
    legacy: {},
    coverage: {},
    examples: [],
  };
  render(<AlphaMechanisms study={study} />);
  expect(screen.getByText('条件甲')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /A07/ }));
  expect(screen.getByText('条件乙')).toBeVisible();
  fireEvent.change(screen.getByLabelText('初始资金'), { target: { value: '100000' } });
  fireEvent.change(screen.getByLabelText('样本'), { target: { value: '开发' } });
  expect(screen.getByText(/模拟成交 0 笔/)).toBeVisible();
  expect(screen.getByText(/样本无波动/)).toBeVisible();
});
