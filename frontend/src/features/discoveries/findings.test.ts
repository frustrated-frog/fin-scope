import { expect, it } from 'vitest';
import { compare, history } from './comparisons';
import { discover, industryFindings, selectFindings, topics } from './findings';
import type { Company, Day, Industries, Sector, Series, Topic } from './model';

const series = (key: string, n: number, slope: number): Series => ({
  key, source: 'test', closes: Object.fromEntries(Array.from({ length: n }, (_, i) => [String(i + 100), 100 + i * slope]))
});

it('uses shared dates and keeps the current spread out of its comparison population', () => {
  const a = series('left', 27, 1);
  const b = series('right', 28, 0);
  delete b.closes['121'];
  const item = compare(a, b, 5)!;
  expect(item.day).toBe('126');
  expect(item.metrics[0][1]).toBe('+5.00%');
  expect(item.metrics[3][1]).toBe('—');
  expect(item.note).toContain('此前 20 个');
  expect(item.chart?.labels).not.toContain('121');
  expect(item.chart?.series[0].values[0]).toBe(0);
  expect(compare(a, b, 6)).toBeUndefined();
});

it('keeps open cases separate from settled negative cases and rejects invalid denominators', () => {
  const days: Day[] = [100, 99, 95, 96].map((v, i) => ({
    day: String(i), rising: 8, total: 10, median: 1, closes: { 沪深300: v }, source: 'test'
  }));
  const item = history(days, 1).find(row => row.name.includes('七成'))!;
  expect(item.metrics[0][1]).toBe('2 / 3');
  expect(item.table?.rows[0][4]).toBe('待验证');
  expect(item.table?.rows[2][4]).toBe('-4.04%');
  expect(history([{ ...days[0], total: 0 }], 1)).toEqual([]);
  expect(history(days, 5)[0].chart).toBeUndefined();
});

it('uses paired companies, ignores missing profits and allows real zeroes', () => {
  const company: Company = { name: '测试', sector: '机械', pe: 2, pb: 1, code: '000001', revenue: 2,
    profit: 0, priorProfit: -1, roe: 0, capChange: -3, peChange: -4, earningsChange: 1 };
  const input: Industries = { quarter: 'Q3', prior: 'Q2', membership: 'x', day: 'end', base: 'start',
    companies: [...Array(5).fill(company), { ...company, priorProfit: null, peChange: null, profit: 500 }] };
  const results = industryFindings(input, []);
  expect(results).toHaveLength(2);
  expect(results[0].title).toContain('提高 1.00');
  expect(results[0].companies).toHaveLength(5);
  expect(results[1].metrics[3][1]).toBe('5 / 5');
  expect(selectFindings(results, '精选', '000001')).toHaveLength(2);
  expect(industryFindings({ ...input, companies: input.companies.slice(0, 4) }, [])).toEqual([]);
});

it('normalizes topic share by coverage, preserves missing observations and original release time', () => {
  const story = { published: '2026-02-02T17:55', title: '伦铜库存', excerpt: '原文', source: '测试' };
  const topic: Topic = { name: '铜库存', sector: '工业金属', unit: '吨', macro: false,
    stories: [story], readings: [{ story, value: -300 }], counts: { a: 1, f: 2 } };
  const rows = topics({ topics: [topic], totals: { a: 2, b: 2, c: 1, d: 4, e: 4, f: 2 }, truncated: false }, []);
  expect(rows[0].metrics[2][1]).toBe('0.00 pp');
  expect(rows[1].chart?.series[0].values).toEqual([-300]);
  expect(rows[1].metrics[2][1]).toBe('—');
  expect(rows[1].stories?.[0].published).toBe(story.published);
});

it('does not promote stale sectors or label same-direction flows as divergences', () => {
  const s: Sector = { name: 'A', code: '123', day: '2026-12-15', move: 1, inflow: -1e8, participation: 0, week: 1, month: 1 };
  const sectors = [s, { ...s, name: 'B', day: '2026-12-14' }, { ...s, name: 'C', inflow: 1 }];
  const items = discover({ sectors, markets: [], seats: [], breadth: [] }, undefined, undefined, 5);
  expect(items.map(i => i.name)).toEqual(['A']);
  expect(items[0].metrics[2][1]).toBe('0.0%');
});
