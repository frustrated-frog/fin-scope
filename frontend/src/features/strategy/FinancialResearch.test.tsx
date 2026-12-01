import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { FinancialResearch, initialPanelQuery } from './FinancialResearch';

test('uses the submitted sample across methods and opens a single event without a second request', async () => {
  const run = vi.fn(async () =>
    apiResponse({
      days: 1,
      stocks: 1,
      eligible: 1,
      archiveDays: ['2026-11-18'],
      fields: [],
      correlations: [],
      groups: [],
      series: [{ day: '2026-11-20', sourceDay: '2026-11-18', pool: 0.01, benchmark: 0, n: 1, eligible: 1 }],
      distribution: { n: 1, bins: [0, 0, 0, 0, 1, 0], mean: 0.01, quantiles: [0.01, 0.01, 0.01] },
      events: {
        eligible: 1,
        covered: ['2026-11-20'],
        curve: [{ offset: 0, aar: 0.01, caar: 0.01 }],
        observations: [
          { day: '2026-11-20', code: '600001', name: '样本股份', ar: [0, 0, 0, 0.01, 0, 0, 0], car: 0.01 },
        ],
      },
    }),
  );
  vi.stubGlobal('fetch', run);
  const detail = vi.fn();
  function Page() {
    const [query, apply] = useState(() => initialPanelQuery('2026-11-30'));
    return <FinancialResearch query={query} apply={apply} openDay={detail} />;
  }
  const user = userEvent.setup();
  render(<Page />);
  await user.click(await screen.findByRole('button', { name: /查看 2026-11-18 成分/ }));
  expect(detail).toHaveBeenCalledWith('2026-11-18');
  await user.selectOptions(screen.getByLabelText('市场'), 'SZ');
  await user.click(screen.getByRole('button', { name: '事件研究' }));
  await user.click(screen.getByRole('button', { name: /样本股份/ }));
  expect(await screen.findByRole('heading', { name: '样本股份 · 2026-11-20' })).toBeInTheDocument();
  expect(run).toHaveBeenCalledTimes(1);
  await user.selectOptions(screen.getByLabelText('事件类型'), 'BROKEN_LIMIT');
  await user.click(screen.getByRole('button', { name: '应用条件' }));
  expect(await screen.findByRole('heading', { name: '开板事件窗口' })).toBeInTheDocument();
  expect(run).toHaveBeenLastCalledWith(
    '/api/quant/financial-research',
    expect.objectContaining({
      body: JSON.stringify({
        ...initialPanelQuery('2026-11-30'),
        market: 'SZ',
        event: 'BROKEN_LIMIT',
        poolDay: null,
      }),
    }),
  );
});

test('shows missing financials last when sorting and identifies the selected release vintage', async () => {
  const { FinancialCrossSection } = await import('./FinancialCrossSection');
  const row = {
    code: '600001',
    name: '甲公司',
    industry: '设备',
    values: { cap: 3e8, pe: 25, pb: 3, roe: 0.12, revenue: null },
    momentum: null,
    technicalDay: null,
    period: '2026-09-30',
    notice: '2026-10-27',
    revision: '2026-11-04',
  };
  render(
    <FinancialCrossSection
      data={{
        day: '2026-11-30',
        sourceDay: '2026-11-30',
        fields: [{ key: 'pe', label: '市盈率 TTM', count: 1 }],
        rows: [{ ...row, code: '000001', name: '乙公司', values: { ...row.values, pe: null } }, row],
      }}
    />,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '市盈率 TTM' }));
  await user.click(screen.getByRole('button', { name: '市盈率 TTM ↓' }));
  const items = screen.getAllByRole('row');
  expect(items[1]).toHaveTextContent('甲公司');
  expect(items[2]).toHaveTextContent('乙公司');
  await user.click(screen.getByRole('button', { name: '甲公司 ↗' }));
  expect(screen.getByText('版本可用日 2026-11-04')).toBeInTheDocument();
  await user.type(screen.getByLabelText('筛选截面股票'), '乙');
  expect(screen.queryByRole('button', { name: '甲公司 ↗' })).toBeNull();
});
