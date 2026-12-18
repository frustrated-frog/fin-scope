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

test('separates action waits from other gaps without reporting fills or a zero return', () => {
  const date = '2026-12-18';
  const snapshot = monitorSnapshot({ day: '', points: [], executionHealth: { date, days: [
    { date, missed: 3, missingTimes: ['09:35','09:40','15:00'], actionWaitTimes: ['09:35','15:00'] },
  ] } });
  expect(snapshot).toMatchObject({ missed: 3, actionMissed: 2, fills: undefined, pnl: undefined });
  expect(snapshot.recent).toMatchObject([
    { action: '漏跑', name: '公司行为待核验', at: date + 'T15:00:00+08:00', reason: expect.stringContaining('2 个时点已收到行情') },
    { action: '漏跑', name: '到期时点未执行', at: date + 'T09:40:00+08:00', reason: expect.stringContaining('1 个时点缺少执行记录') },
  ]);
});

test('distinguishes missing observations from zero and excludes dividend receivables from stock exposure', () => {
  expect(monitorSnapshot({ day: '', points: [] })).toMatchObject({ pnl: undefined, fills: undefined, blocked: undefined, missed: undefined });
  expect(stockExposure(undefined)).toBeNull();
  expect(stockExposure({ equity: 1000, cash: 400, fees: 0, fills: 2, realized: 0, dividendReceivable: 100,
    positions: { stock: { price: 10, cost: 500, lots: [['2026-11-27',30],['2026-11-30',20]] } } })).toBe(.5);
});

test('reports budget shortfalls and expired matching windows without counting rejected orders', () => {
  const at = '2026-12-11T14:55:00+08:00';
  const result = monitorSnapshot({ day: at.slice(0,10), points: [{ at, events: [],
    entryCashBlocks: { '600001': { budget: 599.9, minimum: 605 } }, orderWindowBlocks: ['600002'] }],
    daySummary: { at, pnl: -1, fills: 0, blocked: 0, fees: 0 } });
  expect(result).toMatchObject({ skipped: 2, blocked: 0, fees: 0, fills: 0 });
  expect(result.latest).toBeUndefined();
  expect(result.recent[0]).toMatchObject({ action: '未提交', side: 'BUY', reason: expect.stringContaining('还差 ¥5.10') });
  expect(result.recent[1]).toMatchObject({ action: '未提交', side: '', name: '600002' });
});
