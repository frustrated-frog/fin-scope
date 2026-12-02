import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { AlphaAccountDetail, AlphaRuleDetail } from './AlphaAccountDetail';
import { alignForward } from './ForwardExcess';
import type { AlphaAccount, AlphaVersion } from './alphaCatalog';

const version: AlphaVersion = {
  id: 'A06',
  title: 'A06 两日反转',
  rationale: '放量超跌后企稳',
  rule: '企稳次日开盘',
  days: 2,
  stop: 6,
  accounts: ['A06/rev2'],
  status: '研究模拟',
  history: [],
  reference: [
    {
      phase: '检验',
      start: '2026-10-26',
      end: '2026-12-01',
      capital: 10000,
      net: 0.1802,
      excess: 0.1859,
      dd: 0.0528,
      fills: 45,
      fees: 245,
    },
  ],
};
const account: AlphaAccount = {
  id: 'A06/rev2',
  strategy: 'A06',
  title: '两日反转',
  first: '2026-12-03',
  state: '已开户',
  management: '固定规则',
  capital: 10000,
  cash: 10000,
  equity: 10000,
  fees: 0,
  fills: 0,
  holdings: [],
  sessions: [],
  curve: [],
};

it('keeps historical results separate from an unfunded position and links to its own study', () => {
  render(<AlphaAccountDetail account={account} version={version} />);
  expect(screen.getByText(/尚无开户后收盘估值/)).toBeInTheDocument();
  expect(screen.getByText(/当前空仓，现金/)).toBeInTheDocument();
  expect(screen.getByText(/同风控历史检验/)).toHaveTextContent('+18.02%');
  expect(screen.getByRole('link', { name: /打开回测/ })).toHaveAttribute(
    'href',
    expect.stringContaining('alphaStudy=A06'),
  );
});

it('does not imply a research-only strategy has an account', () => {
  render(<AlphaRuleDetail version={{ ...version, id: 'A04', accounts: [] }} />);
  expect(screen.getByText('仅保留研究，未开模拟账户。')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /账户/ })).toBeNull();
});

it('rebases both accounts and their benchmarks on common forward valuation dates only', () => {
  const point = (day: string, equity: number, benchmark: number | null) => ({ day, equity, benchmark });
  const chart = alignForward(
    [point('1', 50, 20), point('2', 110, 25), point('3', 40, null), point('5', 132, 27.5)],
    [point('2', 500, 100), point('3', 1000, 102), point('4', 900, 110), point('5', 510, 110)],
  );
  expect(chart.days).toEqual(['2', '5']);
  expect(chart.left[0]).toBe(0);
  expect(chart.left[1]).toBeCloseTo(10);
  expect(chart.right[1]).toBeCloseTo(-8);
});

it('shows intended budget separately from shares already filled', () => {
  render(<AlphaAccountDetail account={{...account, sessions:[{day:'2026-12-03',status:'盘前方案已冻结', candidates:[],
    orders:[{code:'600001',name:'样本',side:'BUY',note:'企稳确认',budget:3333.33}]}]}} version={version}/>);
  expect(screen.getByText('3,333.33 元')).toBeInTheDocument();
  expect(screen.getByText(/待撮合.*企稳确认/)).toBeInTheDocument();
  expect(screen.getByText(/累计成交 0 笔/)).toBeInTheDocument();
});
