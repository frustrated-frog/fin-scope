import { expect, it } from 'vitest';
import { industryComparison, releaseGaps } from './links';
import type { Sector, Topic } from './model';

const story = { title: '加拿大11月CPI环比下降0.6%，预期下降0.4%，前值增长0.2%',
  published: '2026-12-15T21:30', source: '测试', excerpt: '' };
const topic: Topic = { name: '干散货运价', sector: '港口航运', macro: false, unit: '点', counts: {}, stories: [],
  readings: [{ value: 110, story }, { value: 100, story: { ...story, published: '2026-12-11T20:00' } }] };

it('compounds intervening moves and refuses to span missing sector rows', () => {
  const row: Sector = { name: '港口航运', day: '2026-12-11', move: 1, week: null, inflow: null, month: null,
    code: '001', participation: .5 };
  const sectors = [row, { ...row, day: '2026-12-14', move: 10 }, { ...row, day: '2026-12-15', move: -10 }];
  const result = industryComparison(topic, sectors)!;
  expect(result.labels).toEqual(['2026-12-11','2026-12-15']);
  expect(result.series[1].values[1]).toBeCloseTo(-1);
  expect(result.series[0].values[1]).toBeCloseTo(10);
  sectors[1].move = null;
  expect(industryComparison(topic, sectors)).toBeUndefined();
});

it('distinguishes decline from growth and refuses to infer a quantitative forecast', () => {
  const stories = [story, { ...story, title: '加拿大11月CPI环比下降0.6% 预期下降0.4%' },
    { ...story, title: '美国11月CPI同比上涨3.7%，符合预期' }];
  const result = releaseGaps({ topics: [{ ...topic, stories, macro: true }], totals: {}, truncated: false });
  expect(result).toHaveLength(1);
  expect(result[0].metrics.map(row => row[1])).toEqual(['-0.60%', '-0.40%', '-0.20 pp', '+0.20%']);
  expect(result[0].stories).toHaveLength(2);
});
