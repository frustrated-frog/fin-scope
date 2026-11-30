import { expect, test } from 'vitest';
import { monitorSnapshot } from './accountMonitors';
import { stockExposure } from './ExecutionWorkbench';

test('keeps actual executions separate from missed slots on a later date', () => {
  const day = '2026-11-27';
  const at = day + 'T14:45:00+08:00';
  const healthDay = '2026-11-30';
  const decision = { code: '600001', side: 'SELL', reason: '可卖股数为零' };
  const result = monitorSnapshot({ day, stockNames: { '600001': '示例股票' },
    points: [{ at, events: ['信号','未成交'].map(action => ({ ...decision, action })) }],
    daySummary: { at, pnl: 0, fills: 0, decisions: [{ action: '信号', count: 1 }, { action: '未成交', count: 1 }] },
    executionHealth: { date: healthDay, days: [{ date: healthDay, missed: 2, missingTimes: ['09:35','09:40'] }] } });
  expect(result).toMatchObject({ day, healthDay, missed: 2, blocked: 1, fills: 0, pnl: 0 });
  expect(result.recent.map(e => [e.action,e.at,e.name])).toEqual([
    ['未成交', at, '示例股票'], ['漏跑', healthDay + 'T09:40:00+08:00', '到期时点未执行'] ]);
});

test('distinguishes missing observations from zero and excludes dividend receivables from stock exposure', () => {
  expect(monitorSnapshot({ day: '', points: [] })).toMatchObject({ pnl: undefined, fills: undefined, blocked: undefined, missed: undefined });
  expect(stockExposure(undefined)).toBeNull();
  expect(stockExposure({ equity: 1000, cash: 400, fees: 0, fills: 2, realized: 0, dividendReceivable: 100,
    positions: { stock: { price: 10, cost: 500, lots: [['2026-11-27',30],['2026-11-30',20]] } } })).toBe(.5);
});
