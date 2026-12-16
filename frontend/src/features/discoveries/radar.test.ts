import { expect, it } from 'vitest';
import { topics } from './findings';
import { radarFindings, indicatorFindings } from './radar';
import type { Indicator } from './model';

it('keeps the sign, the actual prior denominator and the two underlying sectors', () => {
  const [item] = radarFindings({ scannedAt: '2026-12-16T10:00', checked: 24, skipped: 0, unavailable: [], signals: [{
    kind: '板块分化', name: '电池 / 能源金属', sector: '电池', unit: '个百分点', detail: '电池上涨占比 83.81%',
    source: '收盘', start: '2026-09-08', prior: 30, matches: 0, extremeDay: '2026-12-11', extreme: 54.44,
    recent: { '2026-12-15': 60.73, '2026-12-14': -14.56 },
    sectors: ['电池', '能源金属'].map((name, i) => ({ name, day: '2026-12-15', code: String(i), week: 2, month: null,
      move: .1, participation: i ? .2308 : .8381, inflow: i ? null : -1e8 }))
  }] });
  expect(item.metrics.map(m => m[1])).toEqual(['+60.73 pp', '-14.56 pp', '+54.44 pp', '0 / 30']);
  expect(item.note).toContain('强弱发生反转');
  expect(item.table?.rows[1]).toEqual(['能源金属', '23.08%', '+0.10%', '+2.00%', '—']);
});

it('uses only common observations for price versus stock and keeps zero stock', () => {
  const price: Indicator = { name: '沪铜', symbol: 'CU0', feed: 'FUTURES', sector: '工业金属', unit: '元/吨',
    values: { a: 10, b: 8, c: 7, d: 6, e: 4, f: 3, g: 2 } };
  const stock: Indicator = { ...price, symbol: 'CU', feed: 'WARRANT', unit: '原值',
    values: { a: 0, c: 1, d: 2, e: 2, f: 4, g: 6 } };
  const run = () => indicatorFindings({ series: [price, stock], sectors: [], topics: [], unavailable: [] });
  expect(run()[0].note).toContain('期货收盘价 -80.00%，仓单数量 +6，两者反向变化');
  expect(run()[1].metrics[2][1]).toBe('+6');
  delete stock.values.g;
  expect(run()[0].note).toContain('暂不比较');
});

it('keeps archived readings visible with no articles and does not create a headline share', () => {
  const story = { title: '伦铜库存', excerpt: '铜库存增加12吨', published: '2026-01-01T17:00', source: '测试' };
  const rows = topics({ totals: {}, truncated: false, topics: [{ name: '铜库存', sector: '工业金属', unit: '吨',
    stories: [], macro: false, counts: {}, readings: [{ story, value: 12 }] }] }, []);
  expect(rows.map(r => r.group)).toEqual(['产业跟踪']);
  expect(rows[0].metrics[0][1]).toBe('+12 吨');
});
