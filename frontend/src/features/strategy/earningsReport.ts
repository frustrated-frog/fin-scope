export const eras = ['middle', 'latest'] as const;
export const names = {
  DUAL: '盈利加速＋同行', BALANCED: '原三项等权', ACCEL: '只加个股加速', PEERS: '只加同行改善',
  CHANGE: '改用盈利变化', LAG: '资料再延一月', FRESH: '停用过旧名单', PURE: '仅用盈利与同行',
  VOLUME: '只加上涨成交', PLUS: '主组再加成交',
};
export const formulas: Record<Rule, string> = {
  DUAL: '原组分数权重一半，盈利加速和同行改善面各占四分之一。',
  BALANCED: '持续分红、防御排名和扣除市场后的价格强度各占三分之一。',
  ACCEL: '原组与个股盈利加速按 2 比 1 排名，移除同行项。',
  PEERS: '原组与同行改善面按 2 比 1 排名，移除个股加速项。',
  CHANGE: '保留同行项，将盈利加速换成最近三个月的盈利变化。',
  LAG: '估值和行业名单的可用日再前移一月，股票池保持原样。',
  FRESH: '行业名单超过 18 个月时停用同行项，个股加速仍参与选股。',
  PURE: '仅按个股盈利加速和同行改善面等权排名。',
  VOLUME: '原组与上涨成交持续性按 2 比 1 排名，成交额方向仅作量价代理。',
  PLUS: '原组、加速、同行与上涨成交持续性的排名权重为 2、1、1、1。',
};
export const cases = {
  base: '25 万 · 标准', friction: '25 万 · 双倍摩擦', delay: '25 万 · 晚一日',
  smaller: '10 万 · 标准', larger: '100 万 · 标准',
};
export const references = { '000300': '沪深 300', '510300': '510300', '512890': '512890' };
export const comparisons = { BALANCED: '原三项等权', ...references };
export const modes = { cash: '现金重启', carry: '连续持有' };
export const labels = {
  base: '标准收益胜原组和两只基金', friction: '佣金与滑点翻倍后仍胜三项', delay: '晚一日开盘后仍胜三项',
  drawdown: '最大回撤不深于原组', cash: '现金重启分别胜三项过半', carry: '连续持有分别胜三项过半',
  both: '同时胜过两种单项组合', lag: '资料再延一月仍胜原组', fresh: '停用旧行业名单仍胜原组',
  coverage: '每月共同覆盖满百且过半或持平', clear: '所有主组账本均无待核项', significant: '月差为正且校正后 p < 0.05',
};
export type Era = typeof eras[number];
export type Rule = keyof typeof names;
export type Scenario = keyof typeof cases;
export type Ref = keyof typeof references;
export type Peer = keyof typeof comparisons;
export type Mode = keyof typeof modes;
export type TestKey = Exclude<Rule, 'DUAL'> | '510300' | '512890';
export const rules = Object.keys(names) as Rule[];
export const scenarios = Object.keys(cases) as Scenario[];
export const refs: Ref[] = ['000300', '510300', '512890'];
export const peers: Peer[] = ['BALANCED', ...refs];
export const tests = [...rules.slice(1), '510300', '512890'] as TestKey[];
export const modeList = Object.keys(modes) as Mode[];
export const gateList = Object.keys(labels) as (keyof typeof labels)[];

type Return = { net: number; drawdown: number };
export type Metric = Return & { fills: number; costRate: number; pending: number; basisGaps: number; exposure: number };
export type WindowSeries = { net: number[]; drawdown: number[]; flagged: number[] };
export type Seats = {
  size: number; common: number; valued: number; rising: number; fast: number; fallingFast: number;
  losses: number; peers: number; meanPeer: number | null; industries: number; largest: number;
};
export type Month = {
  day: string; start: string; end: string; complete: boolean; nets: Record<Rule | Ref, number>;
  dates: string[]; vintage: string; count: number; matched: number; valued: number; peers: number; common: number;
  stale: boolean; flat: number; DUAL: Seats; BALANCED: Seats; overlap: number;
};
type Mark = {
  case: Scenario; trial: number; day: string; code: string; shares: number; mark: number; quoted: boolean;
  last: string; lastClose: number; nextDay: string | null; nextClose: number | null;
};
type Risk = { pending: number; basisGaps: number; rights: Record<string, number>; endStale: number; marks: Mark[] };
type Difference = { code: string; cents: number };
type Pair = {
  left: Rule; right: Rule; count: number; cents: number; gain: Difference[]; loss: Difference[];
};
export type Test = {
  months: number; block: number; iterations: number; mean: number; lower: number; upper: number;
  p: number | null; adjusted: number | null;
};
export type Annual = {
  count: number; losses: number; wins: Record<Peer, number>; flagged: number; goals: number; low: number; best: number;
};
export type Part = {
  signal: string; start: string; end: string; days: number;
  checks: { accounts: number; fills: number; controls: number; priceChecks: number; accountDays: number };
  prefixes: { through: string; paths: number; signals: number; digest: string }[];
  full: Record<Rule, Record<Scenario, Metric>>; references: Record<Ref, Return>;
  months: Month[]; windows: { start: string; end: string; references: Record<Ref, number> }[];
  paths: Record<Scenario, Record<Mode, Record<Rule, WindowSeries>>>;
  annual: Record<Mode, Annual>; tests: Record<TestKey, Test>; gates: Record<keyof typeof labels, boolean>;
  risk: Record<Rule, Risk>; relative: Pair[];
};
export type EarningsReport = {
  version: string; plan: string; parent: string; study: string; digest: string; ledger: string; seats: string;
  family: number; primary: string; advance: boolean; createdAt: string; parts: Record<Era, Part>;
  limitsStudy?: import('./earningsLimitReport').LimitStudy;
  limitsError?: string;
};

export function yearly(part: Part, rule: Rule, scenario: Scenario, mode: Mode) {
  const series = part.paths[scenario][mode];
  return annualRows(part, series[rule], series.BALANCED);
}

export function annualRows(part: Part, row: WindowSeries, original: WindowSeries) {
  const nets = row.net;
  const spreads = (key: Peer) => nets.map((n, i) =>
    n - (key === 'BALANCED' ? original.net[i] : part.windows[i].references[key]));
  const differences = spreads('000300');
  const wins = Object.fromEntries(peers.map(k => [k, spreads(k).filter(n => n > 0).length])) as Record<Peer, number>;
  const summary: Annual = {
    count: nets.length, losses: nets.filter(n => n < 0).length, wins, flagged: row.flagged.filter(Boolean).length,
    goals: differences.filter(n => n >= .5).length, low: Math.min(...nets), best: Math.max(...differences),
  };
  return { row, summary, spreads };
}
