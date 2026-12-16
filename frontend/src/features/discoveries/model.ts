export type Value = number | null | undefined;
export type Day = { day: string; rising: number; total: number; median: Value; source: string; closes: Record<string, number> };
export type Sector = { day: string; name: string; code: string; move: Value; week: Value; month: Value; inflow: Value; participation: Value };
export type Series = { key: string; source: string; closes: Record<string, number> };
export type Seat = { day: string; name: string; code: string; seat: string; direction: string; rank: number; reason: string; net: string | null; change: string | null };
export type Tape = { breadth: Day[]; markets: Series[]; sectors: Sector[]; seats: Seat[] };
export type Story = { published: string; title: string; excerpt: string; source: string; url?: string };
export type Topic = { name: string; sector: string | null; unit: string | null; macro: boolean;
  stories: Story[]; readings: { value: number; story: Story }[]; counts: Record<string, number> };
export type Digest = { topics: Topic[]; totals: Record<string, number>; truncated: boolean };
export type Company = { code: string; name: string; sector: string; pe: Value; pb: Value; revenue: Value; profit: Value;
  priorProfit: Value; roe: Value; capChange: Value; peChange: Value; earningsChange: Value; announced?: string; effective?: string };
export type Industries = { day: string; base?: string; interval?: number; membership: string; quarter?: string; prior?: string; companies: Company[]; reason?: string };
export type Indicator = { symbol: string; name: string; unit: string; sector: string;
  feed: 'FUTURES' | 'WARRANT' | 'FREIGHT'; values: Record<string, number> };
export type History = { series: Indicator[]; unavailable: string[]; sectors: Sector[]; topics: Topic[] };
export type Radar = { scannedAt: string; checked: number; skipped: number; unavailable: string[];
  signals: { kind: string; name: string; sector?: string; unit: string; detail: string; source: string;
    start: string; prior: number; matches: number; extremeDay: string; extreme: number; recent: Record<string, number>; sectors: Sector[] }[] };
export const groups = ['市场异象', '产业跟踪', '跨市联动', '历史规律', '行业财报', '定价变化', '资金分歧', '宏观数据', '主题演化'] as const;
export type Group = typeof groups[number];
export type Metric = [string, string];
export type Plot = { labels: string[]; series: { name: string; values: number[] }[]; unit: string; bars?: boolean };
export type Finding = {
  id: string; group: Group; name: string; day: string; title: string; note: string; rank: number;
  badge?: string; drill?: string;
  metrics: Metric[]; source: string; sector?: string; chart?: Plot; stories?: Story[];
  table?: { title: string; columns: string[]; rows: string[][] }; companies?: Company[];
};
export function valid(n: Value): n is number {
  return typeof n === 'number' && Number.isFinite(n);
}
export function signed(n: Value, unit = '%', digits = 2) {
  return valid(n) ? (n > 0 ? '+' : '') + n.toFixed(digits) + unit : '—';
}
export function num(n: Value, unit = '', digits = 2) {
  return valid(n) ? n.toFixed(digits) + unit : '—';
}
export function median(values: Value[]) {
  const v = values.filter(valid).sort((a, b) => a - b);
  const m = Math.floor(v.length / 2);
  return v.length ? (v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2) : null;
}
export function byName<T>(rows: T[], key: (row: T) => string) {
  const map = new Map<string, T[]>();
  for (const row of rows) {
    const name = key(row);
    if (!map.has(name)) {
      map.set(name, []);
    }
    map.get(name)!.push(row);
  }
  return map;
}
export const change = (start: number, end: number) => (end / start - 1) * 100;
export const last = <T,>(rows: T[]) => rows[rows.length - 1];
