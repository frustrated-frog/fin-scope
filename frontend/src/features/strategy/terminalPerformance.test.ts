import { describe, expect, it } from 'vitest';
import { calendarReturns, deepestRange, windowMetrics, type CloseInterval } from './terminalPerformance';

function interval(start: string, end: string, opening: number, closing: number, daily = true): CloseInterval {
  return { start, end, opening, closing, daily, marketOpening: null, marketClosing: null };
}

describe('收盘账本分析', () => {
  const rows = [interval('2026-01-29','2026-01-30',100,110), interval('2026-01-30','2026-02-02',110,99),
    interval('2026-02-02','2026-02-03',99,104)];
  it('用上月最后一个收盘作新月份的起点', () => {
    const february = calendarReturns(rows,7)[1];
    expect(february.start).toBe('2026-01-30');
    expect(february.value).toBeCloseTo(104/110-1);
    expect(calendarReturns([{...rows[1],daily:false}],7)[0].value).toBeNull();
  });
  it('记录同一账本内的峰谷并保留不足样本状态', () => {
    expect(deepestRange(rows)).toMatchObject({start:'2026-01-30',end:'2026-02-02'});
    expect(windowMetrics(rows)).toMatchObject({annual:null,sharpe:null,beta:null,vol:null,ir:null});
    expect(windowMetrics(rows.map(r=>({...r,daily:false}))).n).toBe(0);
  });
});
