import { eras, scenarios, type EarningsReport, type Era, type Scenario } from './earningsReport';
import { arms, limits, variants, type Arm, type LimitStudy, type Selection } from './earningsLimitReport';

type Contribution = [string, number, number];
type Pair = { count: number; positive: number; negative: number; gains: Contribution[]; losses: Contribution[] };
type YearBook = { cents: Record<Arm, number>; pairs: Record<string, Pair> };
type Year = { start: string; end: string; days: number; cases: Record<Scenario, YearBook> };
export type LimitCalendar = {
  version: string; parent: string; digest: string;
  parts: Record<Era, { raw: Year[]; whole?: Year[]; extra?: Year[] }>;
};

const capital = (c: Scenario) => c === 'smaller' ? 10000000 : c === 'larger' ? 100000000 : 25000000;
const near = (x: number, y: number) => Math.abs(x - y) < 1e-8;

function validPair(pair: Pair, gap: number) {
  if (![pair.count, pair.positive, pair.negative].every(Number.isSafeInteger) ||
      pair.positive + pair.negative !== gap || pair.positive < 0 || pair.negative > 0 ||
      pair.count < pair.gains.length + pair.losses.length) {
    return false;
  }
  const seen = new Set<string>();
  return (['gains', 'losses'] as const).every(key => {
    const side = key === 'gains' ? 1 : -1;
    const total = key === 'gains' ? pair.positive : -pair.negative;
    if (pair[key].length > 3 || Boolean(pair[key].length) !== Boolean(total)) {
      return false;
    }
    let prior = total;
    let sum = 0;
    for (const [code, left, right] of pair[key]) {
      const size = (left - right) * side;
      if (!/^\d{6}$/.test(code) || seen.has(code) || !Number.isSafeInteger(left) || !Number.isSafeInteger(right) ||
          size <= 0 || size > prior) {
        return false;
      }
      seen.add(code);
      sum += size;
      prior = size;
    }
    return sum <= total;
  });
}

export function validCalendar(data: EarningsReport, study: LimitStudy, years: LimitCalendar) {
  try {
    if (years.version !== 'matched-limits-calendar-v1' || years.parent !== study.digest ||
        !/^[0-9a-f]{64}$/.test(years.digest)) {
      return false;
    }
    for (const era of eras) {
      const p = data.parts[era];
      const calendar = Array.from(new Set(p.months.map(m => m.end.slice(0, 4))));
      for (const edition of variants(era)) {
        const board = study.parts[era].boards[edition]!;
        const rows = years.parts[era][edition]!;
        if (rows.length !== calendar.length || rows.reduce((s, row) => s + row.days, 0) !== p.days) {
          return false;
        }
        for (const c of scenarios) {
          const balances = Object.fromEntries(arms.map(k => [k, capital(c)]));
          for (const [i, row] of rows.entries()) {
            const months = p.months.filter(m => m.end.startsWith(calendar[i]));
            const { cents, pairs } = row.cases[c];
            const idx = p.windows.findIndex(w => w.start === row.start && w.end === row.end);
            if (!Number.isInteger(row.days) || row.days <= 0 || row.start !== months[0].start ||
                row.end !== months[months.length - 1].end || !limits.every(({ main, base }) =>
                  [base, 'BALANCED' as const].every(k => validPair(pairs[main + '-' + k], cents[main] - cents[k])))) {
              return false;
            }
            for (const k of arms) {
              if (!Number.isSafeInteger(cents[k]) || balances[k] + cents[k] <= 0 ||
                  (idx >= 0 && !near(cents[k] / balances[k], board.paths[c].carry[k].net[idx]))) {
                return false;
              }
              balances[k] += cents[k];
            }
          }
          if (!arms.every(k => near(balances[k] / capital(c) - 1, board.full[k][c].net))) {
            return false;
          }
        }
      }
    }
    return true;
  } catch {
    return false;
  }
}

export function yearRows({ p, scenario, board, condition, era, edition }: Selection, calendar: LimitCalendar,
  matched: boolean, continuous: boolean) {
  const left = condition.main;
  const right = matched ? condition.base : 'BALANCED';
  const base = capital(scenario);
  let main = base;
  let peer = base;
  const series = board.paths[scenario][continuous ? 'carry' : 'cash'];
  return calendar.parts[era][edition]!.map(row => {
    const { cents, pairs } = row.cases[scenario];
    const year = row.end.slice(0, 4);
    const windows = p.windows.flatMap((w, i) => w.end.startsWith(year) ? [i] : []);
    const change = cents[left] - cents[right];
    const result = { start: row.start, end: row.end, days: row.days, year, windows,
      wins: windows.filter(i => series[left].net[i] > series[right].net[i]).length,
      main: cents[left] / main, peer: cents[right] / peer, difference: change / 100, points: change / base,
      pair: pairs[left + '-' + right] };
    main += cents[left];
    peer += cents[right];
    return result;
  });
}
