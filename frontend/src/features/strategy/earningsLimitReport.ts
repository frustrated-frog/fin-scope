import type { Annual, Era, Metric, Mode, Part, Scenario, Test, WindowSeries } from './earningsReport';

export const limits = [
  { name: '不加限制', base: 'BALANCED', main: 'DUAL' },
  { name: '行业上限', base: 'B_CAP', main: 'D_CAP' },
  { name: '盈利改善', base: 'B_RISE', main: 'D_RISE' },
  { name: '两项同时', base: 'B_BOTH', main: 'D_BOTH' },
] as const;
export const editions = { raw: '原始账本', whole: '公告修订 · 取整', extra: '公告修订 · 余数进一' };
export const comparators = { matched: '同条件原组', original: '未限制原组', index: '沪深 300' };
export type Comparator = keyof typeof comparators;
export type Condition = typeof limits[number];
export type Arm = Condition['base' | 'main'];
export type Edition = keyof typeof editions;
export const arms = limits.flatMap(row => [row.base, row.main]);
export const revisions: Edition[] = ['raw', 'whole', 'extra'];
export const variants = (era: Era): Edition[] => era === 'middle' ? ['raw'] : revisions;
export const testPairs = [['DUAL', 'BALANCED'], ...limits.slice(1).flatMap(({ main, base }) =>
  [[main, base], [main, 'DUAL'], [base, 'BALANCED']])];

type Review = {
  rule: Arm; case: Scenario; cashShares?: number; creditCents?: number; surrendered?: number;
  issued?: number; writtenDown?: boolean; carriedCents?: number;
  sales?: { day: string; quantity: number; grossCents: number; feeCents: number }[];
};
type Seats = { months: number; peak: number; size: number; rising: number; largest: number; missing: number };
type Risk = {
  rights: number; conflicts: number; writeDowns: number; exchanges: number; longGaps: number;
  basisGaps: number; endStale: number; pending: number;
};
export type Board = {
  full: Record<Arm, Record<Scenario, Metric>>;
  paths: Record<Scenario, Record<Mode, Record<Arm, WindowSeries>>>;
  annual: Record<Mode, Record<Arm, Annual>>;
  checks: { accounts: number; fills: number; priceChecks: number; controls?: number; changed?: number;
    unchanged?: number; deliveries?: number; conflicts?: number; losses?: number };
  seats: Record<Arm, Seats>; interaction: Record<'BALANCED' | 'DUAL', number>;
  risk: Record<Arm, Risk>; details: Review[];
};
export type LimitPart = {
  boards: { raw: Board; whole?: Board; extra?: Board };
  tests: (Test & { left: Arm; right: Arm })[];
  prefixes: Part['prefixes'];
};
export type LimitStudy = {
  version: string; plan: string; review: string; parent: string; digest: string; replay: string; revision: string;
  family: number; advance: boolean; parts: Record<Era, LimitPart>;
  calendar?: import('./earningsLimitCalendar').LimitCalendar;
  calendarError?: string;
};
export type Selection = {
  p: Part; era: Era; series: LimitPart; condition: Condition; scenario: Scenario; board: Board; edition: Edition;
};

export function yearlyPairs({ p, condition, board, scenario }: Selection, mode: Mode) {
  const series = board.paths[scenario][mode];
  const main = series[condition.main];
  const base = series[condition.base];
  const original = series.BALANCED;
  const gaps = {
    matched: main.net.map((v, j) => v - base.net[j]),
    original: main.net.map((v, j) => v - original.net[j]),
    index: main.net.map((v, j) => v - p.windows[j].references['000300']),
  };
  return { main, base, original, gaps };
}
