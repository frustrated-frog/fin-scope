import type { Month } from './participationReport';

export const omissions = { rolling: '连续 12 个月', calendar: '自然年', single: '单月' };
export type Omission = keyof typeof omissions;
type Returns = Pick<Month, 'start' | 'end' | 'nets'>;

function ranges(months: Returns[], kind: Omission) {
  const result: { start: number; stop: number }[] = [];
  let start = 0;
  while (start < months.length) {
    let stop = start + (kind === 'rolling' ? 12 : 1);
    if (kind === 'calendar') {
      while (stop < months.length && months[start].start.slice(0, 4) === months[stop].start.slice(0, 4)) {
        stop++;
      }
    }
    if (stop <= months.length && stop - start < months.length) {
      result.push({ start, stop });
    }
    start = kind === 'calendar' ? stop : start + 1;
  }
  return result;
}

function compound(rows: Returns[], left: string, right: string) {
  const growth = (key: string) => rows.reduce((v, m) => v * (1 + m.nets[key]), 1) - 1;
  const a = growth(left);
  const b = growth(right);
  const gap = a - b;
  return { left: a, right: b, gap: Math.abs(gap) < 1e-12 ? 0 : gap, count: rows.length };
}

// Omit paired returns on the original paths. Never rebuild orders or bridge the gap with a price return.
export function sensitivity(months: Returns[], kind: Omission, left: string, right: string) {
  const full = compound(months, left, right);
  const cuts = ranges(months, kind).map(({ start, stop }) => {
    const rest = months.slice(0, start).concat(months.slice(stop));
    const first = months[start].start.slice(0, 7);
    const last = months[stop - 1].end.slice(0, 7);
    return {
      first, label: first === last ? first : first + ' 至 ' + last,
      omitted: compound(months.slice(start, stop), left, right),
      retained: compound(rest, left, right),
    };
  });
  if (!cuts.length) {
    return null;
  }
  const wins = cuts.filter(c => c.retained.gap > 0).length;
  const low = cuts.reduce((a, b) => a.retained.gap <= b.retained.gap ? a : b);
  const high = cuts.reduce((a, b) => a.retained.gap >= b.retained.gap ? a : b);
  return { left, right, full, cuts, wins, low, high };
}
