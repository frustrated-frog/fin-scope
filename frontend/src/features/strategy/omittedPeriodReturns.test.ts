import { expect, test } from 'vitest';
import { sensitivity } from './omittedPeriodReturns';

function sample(n: number) {
  return Array.from({ length: n }, (_, i) => {
    const start = new Date(Date.UTC(2024, 9 + i, 1)).toISOString().slice(0, 10);
    return { start, end: start.slice(0, 7) + '-28', nets: { A: 0, B: 0 } };
  });
}

test('both sides compound separately on the same months and can reverse rank after an omission', () => {
  const rows = sample(3);
  rows[0].nets = { A: .4, B: .1 };
  rows[1].nets = { A: .25, B: .1 };
  rows[2].nets = { A: -.2, B: .1 };
  const result = sensitivity(rows, 'single', 'A', 'B')!;
  expect(result.full.left).toBeCloseTo(.4);
  expect(result.full.right).toBeCloseTo(.331);
  expect(result.low.label).toBe('2024-10');
  expect(result.low.retained.gap).toBeCloseTo(-.21);
  expect(result.high.label).toBe('2024-12');
  expect(result.high.retained.gap).toBeCloseTo(.54);
  expect(result.low.omitted.left).toBeCloseTo(.4);
  expect(result.wins).toEqual(1);
  expect(rows.map(r => r.nets.A)).toEqual([.4, .25, -.2]);
});

test('calendar omissions retain partial boundary years and differ from rolling years', () => {
  const rows = sample(17);
  const years = sensitivity(rows, 'calendar', 'A', 'B')!;
  expect(years.cuts.map(r => r.omitted.count)).toEqual([3, 12, 2]);
  expect(years.cuts.map(r => r.retained.count)).toEqual([14, 5, 15]);
  expect(years.high.label).toBe('2024-10 至 2024-12');
  expect(years.wins).toBe(0);
  const annual = sensitivity(rows, 'rolling', 'A', 'B')!;
  expect(annual.cuts.map(r => r.retained.count)).toEqual([5, 5, 5, 5, 5, 5]);
  expect(annual.cuts[5].label).toBe('2025-03 至 2026-02');
  expect(annual.low.first).toBe('2024-10');
  expect(sensitivity(sample(12), 'rolling', 'A', 'B')).toBeNull();
  expect(sensitivity(sample(3), 'calendar', 'A', 'B')).toBeNull();
  expect(sensitivity([], 'single', 'A', 'B')).toBeNull();
});

test('a difference at floating point precision is treated as a tie', () => {
  const rows = sample(2);
  rows[0].nets.A = Number.EPSILON;
  const result = sensitivity(rows, 'single', 'A', 'B')!;
  expect(result.wins).toBe(0);
  expect(result.cuts[1].retained.gap).toBe(0);
});
