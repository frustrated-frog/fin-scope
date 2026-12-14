export type Profile = {
  capital: number; gem: boolean; star: boolean; maxWeight: number; automatic: boolean;
};
export type Phase = 'development' | 'holdout';
type Leg = { net: number | null; maximumDrawdown: number | null; fees: number; fills: number; meanExposure: number | null };
export type Sample = {
  start: string; end: string; days: number; strategy: Leg; control: Leg; benchmark: number;
  series: [string, number | null, number | null, number][];
  audit: { observed: number; permitted: number; eligible: number };
  reference?: { capital: number; net: number; buys: number; blocked: number; excluded: Record<string, number> } | null;
};
export type Job = {
  id: number; revision: number; kind: 'ADAPT' | 'INDEPENDENT' | 'ASTRA'; name?: string; day: string;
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
  settings?: Profile; preview?: Preview | null;
  id: number; profileRevision: number; control: boolean; job?: number; status: string; members?: number[];
  lifecycle: string; positions: Record<string, number>; capital: number; equity: number; cash: number;
  last?: string; fills: number; fees: number; stale?: string[]; crossBenchmark?: number;
  crossTargets?: Weights; crossPlan?: { day: string; asOf: string; frozen: string; consumed?: boolean;
    members?: {id: number; weights: Weights}[] }; points?: Point[];
};
export type Snapshot = {
  revision: number; profile: Profile; study?: Study; selected?: number;
  costs: {commission: number; minimum: number; sellTax: number; slippage: number};
  available: {id: number; name: string; end: string}[]; accounts: Account[]; jobs: Job[]; stockNames: Record<string, string>;
};
export type Action = (operation: Job['kind'] | 'SAVE' | 'BLEND' | 'RETRY',
  arg?: {researchJob?: number; settings?: Profile; accountIds?: number[]}) => void;
export const cash = (value: number) => value.toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
export const rate = (value: number | null) => value == null ? '缺估值' : (value * 100).toFixed(2) + '%';
export const signed = (value: number | null) => (value != null && value > 0 ? '+' : '') + rate(value);
export const boards = (p: Profile) => ['沪深主板', p.gem && '创业板', p.star && '科创板'].filter(Boolean).join('、');
