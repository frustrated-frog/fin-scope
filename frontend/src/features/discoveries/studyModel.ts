import type { Value } from './model';

export type Trigger = {
  id: number; name: string; kind: string; sector?: string; day: string; seen: string;
  value: number; prior: number; matches: number;
};
export type Archive = { events: Trigger[]; completed: number[]; scannedAt: string | null; asOf: string | null; warnings: string[] };
type Outcome = {
  left: number; right: Value; benchmark: Value; leftFlow: Value; rightFlow: Value; material: Value; stock: Value;
};
export type Comparison = { count: number; median: Value; positive: number };
export type FollowUp = {
  span: number; end: string | null; outcome: Outcome | null; similar: Comparison; ordinary: Comparison;
};
export type Review = {
  event: Trigger; left: string; right?: string; crossMarket: boolean;
  indicator?: string; warrant?: string; windows: FollowUp[];
};
export type Leg = {
  name: string; source: string; unit: string; values: Value[];
  earnings?: { count: number; revenue: Value; profit: Value; previous: Value; implied: Value; pe: Value };
};
export type Period = { span: number; start: string; changes: Value[]; flows: Value[] };
export type Route = {
  name: string; question: string; caveat: string; stages: Leg[]; periods: Period[]; dates: string[];
};
export type Transmission = {
  day: string | null; quarter?: string; priorQuarter?: string; valuation?: string; base?: string;
  warnings: string[]; routes: Route[];
};
