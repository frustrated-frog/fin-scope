import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { CashLaunches } from './CashLaunches';
import type { CashStarts, Launch } from './longHorizonReport';

function sample(): CashStarts {
  const cases = Object.fromEntries(['base', 'friction', 'delay', 'smaller', 'larger'].map(id =>
    [id, { capital: id === 'smaller' ? 100000 : 250000, friction: 1, delay: 1 }]));
  const keys = ['DOWNSIDE', 'L1', 'L4', 'EP_ONLY'];
  const references = { '512890': .10, '510880': .07, '510300': .05, '000300': 0 };
  function book(kind: Launch['kind'], start: string, end: string, result: number): Launch {
    const accounts = Object.fromEntries(keys.map(key => [key, Object.fromEntries(
      Object.keys(cases).map(id => [id, { net: result + (key === 'EP_ONLY' ? .05 : 0) - (id === 'smaller' ? .01 : 0),
        fills: 123, drawdown: -.12, costRate: .02, pending: id === 'smaller' ? 1 : 0 }]))]));
    return { kind, start, end, signal: '2021-12-31', days: 242, accounts, references };
  }
  const stats = { count: 2, losses: 1, wins: { '512890': 1, '510880': 1, '510300': 1, '000300': 1 },
    minimum: -.01, maximum: .23, median: .11, pending: 0, worstDrawdown: -.12 };
  const summary = Object.fromEntries(keys.map(k => [k, Object.fromEntries(Object.keys(cases).map(id => [id, stats]))]));
  return { cases, summary, original: 'original', reviewed: 'reviewed', styles: 'styles', digest: 'digest', launches: [
    book('full', '2022-01-04', '2026-12-25', .18), book('holdout', '2025-01-02', '2026-12-25', .04),
    book('year', '2022-01-04', '2022-12-30', -.01), book('year', '2022-02-07', '2023-01-20', .23),
  ] };
}

test('links cash start, reference, rule and charge selection without mixing partial-year and complete accounts', async () => {
  render(<CashLaunches data={sample()} initial="L2" />);
  const user = userEvent.setup();
  const heatmap = within(screen.getByRole('table', { name: '各月从现金启动的十二个月回报' }));
  const pressure = screen.getByRole('table', { name: '同一起点的压力对照' });
  const calendar = screen.getByRole('table', { name: '现金启动区间' });
  expect(screen.getByLabelText('多起点规则')).toHaveValue('L4');
  expect(pressure).toHaveTextContent('+4.00%');
  expect(heatmap.getAllByText('未满期')).toHaveLength(10);
  await user.click(heatmap.getByRole('button', { name: '2022-02 起步 +23.0%' }));
  expect(pressure).toHaveTextContent('+23.00%');
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2022-02-07 至 2023-01-20');
  await user.selectOptions(screen.getByLabelText('多起点参照'), '510880');
  await user.click(screen.getByRole('button', { name: '较参照 / 百分点' }));
  expect(heatmap.getByRole('button', { name: '2022-02 起步 +16.0' })).toHaveAttribute('aria-pressed', 'true');
  await user.selectOptions(screen.getByLabelText('多起点规则'), 'EP_ONLY');
  await user.click(within(pressure).getByRole('button', { name: '10 万元' }));
  expect(screen.getByText(/现金 100,000 元/)).toBeInTheDocument();
  expect(screen.getByText(/所选账本有待核/)).toBeInTheDocument();
  expect(heatmap.getByRole('button', { name: '2022-02 起步 +20.0' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(within(calendar).getByRole('button', { name: '2022' }));
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2022-01-04 至 2022-12-30');
});
