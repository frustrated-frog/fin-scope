import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { FactorRiskPanel, LedgerFactorRisk, type FactorModel } from './FactorRiskPanel';

const model: FactorModel = {
  state: 'READY', modelVersion: 'daily-ols-v1', annualRiskFree: 0, asOf: '2026-04-01T15:00:00+08:00',
  minimum: 20, n: 28, subjectDays: 30, first: '2026-02-02', last: '2026-04-01',
  factors: [{ key: 'CSI300_MARKET', name: '沪深300市场', version: '1', source: '本地行情',
    basis: 'RAW_RETURN', matched: 28, beta: -0.4, varianceShare: .36 }],
  risk: { rSquared: .36, residualShare: .64, annualAlpha: 0, totalVol: .1, systematicVol: .06, residualVol: .08 },
};

test('shows signed exposure, variance shares and the basis of the estimate', async () => {
  render(<FactorRiskPanel model={model} subject="回测净值" />);
  expect(screen.getByText('-0.40')).toBeVisible();
  expect(screen.getByText('36.0%')).toBeVisible();
  expect(screen.getByText('64.0%')).toBeVisible();
  await userEvent.click(screen.getByText('因子来源与解读'));
  expect(screen.getByText(/行业因子收益待接入/)).toBeVisible();
});

test('reads the selected ledger and cutoff and explains missing common samples', async () => {
  const fetch = vi.fn(async (_path: string) => apiResponse({ ...model, state: 'INSUFFICIENT_DATA', n: 2, risk: null }));
  vi.stubGlobal('fetch', fetch);
  const { rerender } = render(<LedgerFactorRisk version={12} source="HISTORY" />);
  expect(await screen.findByText(/目前可用 2 个/)).toBeVisible();
  rerender(<LedgerFactorRisk version={12} source="FORWARD" day="2026-04-01" />);
  expect(await screen.findByText(/模拟账户净值 · 近/)).toBeVisible();
  expect(fetch.mock.calls.map(([path]) => path)).toEqual([
    '/api/quant/paper/versions/12/factor-risk?source=HISTORY',
    '/api/quant/paper/versions/12/factor-risk?source=FORWARD&day=2026-04-01',
  ]);
  expect(screen.queryByText('0.0%')).toBeNull();
});
