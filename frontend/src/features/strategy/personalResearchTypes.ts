export type Profile = {
  capital: number; gem: boolean; star: boolean; maxWeight: number; automatic: boolean;
};
export type Phase = 'development' | 'holdout';
type Leg = { meanDeviation?: number | null; net: number | null; maximumDrawdown: number | null; fees: number; fills: number; meanExposure: number | null };
export type CostRow = {
  fills: number; minimum: number; amount: number; commission: number; tax: number; fees: number;
  rate: number | null; premium: number; slippage: number; micro: number;
};
export type Costs = {reason: string} | {
  total: CostRow; groups: Record<'ENTRY' | 'ADD' | 'TRIM' | 'EXIT', CostRow>; microRate: number;
  concentration?: {peak: number; day: string | null; code: string | null; mean: number} | null;
};
export type CostExperiment = {
  retained: number; reviewed: number; fills: number; turnover: number; exposure: number; drawdown: number;
  net: number; saved: number; other: number;
  decisions: {day: string; code: string; side: 'ADD' | 'TRIM'; before: number; planned: number;
    opening: number; amount: number; retained: boolean; reason: string;
    repeated?: boolean; filled?: number; controlFilled?: number}[];
};
export type ForwardExperiment = CostExperiment & {
  series: [string, number, number, number][];
  openingGap: number; endingGap: number; different: number; repeated: number;
  stocks: { code: string; amount: number }[]; receivable: number; residual: number;
};
export type Sample = {
  costs?: {strategy: Costs; control: Costs}; experiment?: CostExperiment;
  start: string; end: string; days: number; strategy: Leg; control: Leg; benchmark: number;
  series: [string, number | null, number | null, number][];
  audit: { observed: number; permitted: number; eligible: number };
  reference?: { capital: number; net: number; buys: number; blocked: number; excluded: Record<string, number> } | null;
};
export type Job = {
  id: number; revision: number; kind: 'ADAPT' | 'INDEPENDENT' | 'ASTRA' | 'LOTS' | 'COST'; costParent?: number; feedback?: Brief | null; name?: string; day: string;
  state: string; message?: string; parent?: number; profile: Profile;
};
export type Study = Record<Phase, Sample> & {
  name: string; hypothesis: string; adaptation: string; controlDescription: string; falsifier: string;
  tierReasons: string[]; paperTier: 'CORE' | 'EXPLORATORY' | null;
};
type Weights = Record<string, number>;
type Point = {
  at: string; equity: number; cash: number; benchmark: number; stale: string[]; unresolvedActions?: string[];
  events: {code: string; side?: string; action: string; quantity?: number; price?: number; fee?: number; reason?: string}[];
};
type LotEstimate = {price: number; oneLot: number; budget: number; shares: number; reason: string | null};
type Preview = {reason: string} | {covered: number; fees: number; cash: number; rows: Record<string, LotEstimate>};
export type Account = {
  started?: string; costTrial?: {parent: number; firstDay: string; threshold: number};
  settings?: Profile; preview?: Preview | null;
  id: number; profileRevision: number; control: boolean; job?: number; status: string; members?: number[];
  lifecycle: string; positions: Record<string, number>; capital: number; equity: number; cash: number;
  last?: string; fills: number; fees: number; stale?: string[]; crossBenchmark?: number;
  crossTargets?: Weights; crossPlan?: { day: string; asOf: string; frozen: string; consumed?: boolean;
    members?: {id: number; weights: Weights}[] }; points?: Point[];
};
type Verdict = 'COST' | 'WATCH' | 'LEADING' | 'EXCLUDED' | 'PORTFOLIO' | 'INCOMPLETE';
type Metrics = {
  exposure?: number; deviation?: number | null; confirmedEmpty?: Record<string, string>;
  costs?: Costs;
  equity: number; net: number; pnl: number; drawdown: number; fees: number; fills: number; amount: number;
  turnover: number; switchDays: number; minimumFees: number; unfilled: number; targets: number; missed: number;
  zeroLots: number | null; lossCount: number; losers: {code: string; net: number; fees: number}[];
  receivable: number; residual: number;
};
export type Assessment = {
  costParent?: number | null; firstDay?: string; experiment?: ForwardExperiment;
  id: number; name: string | null; job: number | null; peer: number | null;
  start?: string; end?: string; days: number; verdict: Verdict; reason: string; excluded: boolean;
  decisionDate?: string | null; main?: Metrics; control?: Metrics; benchmark?: number;
  blocks?: {start: string; end: string; days: number; net: number; control: number | null;
    different: number | null; benchmark: number}[];
};
export type Brief = {
  topic: 'LOTS' | 'COST' | 'TURNOVER' | 'LOSS' | 'DISCOVER'; idea: string; through: string | null;
  samples: {id: number; days: number; missed: number; fees: number; switchDays: number; lossCount: number}[];
};
export type Snapshot = {
  validation?: {through: string | null; window: number; block: number; reports: Assessment[]; next: Brief};
  revision: number; profile: Profile; study?: Study; selected?: number;
  costs: {commission: number; minimum: number; sellTax: number; slippage: number};
  available: {id: number; name: string; end: string}[]; accounts: Account[]; jobs: Job[]; stockNames: Record<string, string>;
};
export type Action = (operation: Job['kind'] | 'SAVE' | 'BLEND' | 'RETRY' | 'START_COST',
  arg?: {researchJob?: number; settings?: Profile; accountIds?: number[]}) => void;
export const cash = (value: number) => value.toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
export const rate = (value: number | null) => value == null ? '缺估值' : (value * 100).toFixed(2) + '%';
export const signed = (value: number | null) => (value != null && value > 0 ? '+' : '') + rate(value);
export const boards = (p: Profile) => ['沪深主板', p.gem && '创业板', p.star && '科创板'].filter(Boolean).join('、');
