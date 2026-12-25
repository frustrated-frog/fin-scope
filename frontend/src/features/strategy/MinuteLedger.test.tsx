import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteSources, type SourceAudit } from './MinuteSources';
import type { StockIssue } from './MinuteLedger';

const day = '2026-12-09';
const clock = (at: string) => day + 'T' + at + ':00+08:00';
const sample: StockIssue = {
  code: '603626', reason: 'STALE_FALLBACK', used: true, labelAt: clock('14:40'), receivedAt: clock('14:41'),
  shares: 0, value: null, events: [{ action: '信号', side: 'BUY', availableAt: clock('14:41'),
    resolution: { at: clock('14:50'), action: '未成交', reason: '可用资金不足一个交易单位' } }],
};
const absent: StockIssue = {
  code: '600343', reason: 'FETCH_ERROR', used: false, labelAt: null, receivedAt: null, shares: 100, value: 1558,
  events: [{ action: '未成交', side: 'SELL', reason: '该股票行情缺失' }],
};
const daily = {
  id: 1, due: 1, pending: 0, missing: 0, points: 1, archived: 1, timed: 1, used: 1, verified: 0, invalid: 1,
  unverified: 0, cached: 1, unusedCached: 0, partial: 1, early: 1, late: 0, mismatch: 0, recovered: 0,
};
const inputs = { expected: 2, used: 1, primary: 0, standby: 0, cached: 1, unusedCached: 0, unknown: 0 };

function show(first: StockIssue[], second: StockIssue[]) {
  const audit: SourceAudit = {
    day, polls: { runs: 1 }, comparison: { id: 37, inputs: { '14:40': inputs } },
    acceptance: { result: 'REVIEW', closed: true, reconciled: 0, accounts: [daily, { ...daily, id: 37 }] },
    slots: [{ at: '14:40', polls: 1, batch: null, decision: { inputs },
      checks: [first, second].map((stocks, i) => ({ id: i ? 37 : 1, state: 'RECORDED', stocks,
        reasons: { STALE_FALLBACK: 1 }, invalid: 1, partial: true, early: true })) },
      { at: '14:45', polls: 1, batch: null, decision: null, checks: [{ id: 1, state: 'PENDING' }] }],
  };
  vi.spyOn(client, 'api').mockResolvedValue({ days: [day], audit });
  render(<MinuteSources linked tick={0} />);
}

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, '', '/');
});

it('从账户筛选进入对应账本，分开显示同一只股票的委托后续与本时点事件', async () => {
  const other = { ...sample, events: [{ action: '信号', side: 'BUY', resolution: { at: clock('14:50'),
    action: '成交', quantity: 200, price: 10.25 } }] } satisfies StockIssue;
  show([sample, absent], [other, { ...absent, events: [], shares: 0, value: null }]);
  fireEvent.click(await screen.findByRole('button', { name: '筛选 #37 已用缓存 1' }));
  fireEvent.click(screen.getByText('14:40 异常证券与委托 · #1 2 只 · #37 2 只'));
  const otherTable = within(screen.getByRole('table', { name: '#37 14:40 异常证券与账本' }));
  expect(screen.getByRole('button', { name: '账户 #37' })).toHaveAttribute('aria-pressed', 'true');
  expect(otherTable.getByText('买入信号 · 14:50 成交 · 200 股 × 10.2500 元')).toBeVisible();
  expect(screen.getByText('信号 1 · 成交 0 · 未成交 0')).toBeVisible();
  expect(otherTable.queryByText('600343')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '全部异常 2' }));
  expect(screen.getByText('600343')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '账户 #1' }));
  const table = within(screen.getByRole('table', { name: '#1 14:40 异常证券与账本' }));
  expect(table.getByText('买入信号 · 14:50 未成交 · 可用资金不足一个交易单位')).toBeVisible();
  expect(table.getByRole('row', { name: /600343 未用 · 取价异常 缺记录 缺记录 100 1,558.00 卖出未成交/ })).toBeVisible();
  expect(screen.queryByText(/10.2500 元/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '14:45 待截止' }));
  expect(screen.queryByText(/异常证券与委托/)).toBeNull();
});

it('没有唯一匹配时不宣称已成交或未成交，未归档估值不按零展示', async () => {
  show([{ ...sample, events: [{ action: '信号', side: 'BUY' }], shares: 100 },
    { ...absent, reason: 'STALE_FALLBACK', shares: null, value: null, events: [] }], []);
  fireEvent.click(await screen.findByText('14:40 异常证券与委托 · #1 2 只'));
  expect(screen.getByText('买入信号 · 当日无唯一匹配结果')).toBeVisible();
  expect(screen.getByText('缺估值')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '全部异常 2' }));
  expect(screen.getByText('未用 · 缓存')).toBeVisible();
  expect(screen.getByText('未留存')).toBeVisible();
  expect(screen.queryByText('0.00')).toBeNull();
});
