export type Factor = { key: string; name: string; rule: string };
export type Values = Record<string, number | null>;
type Leg = { assigned: number; n: number; mean: number | null; examples: string[] };
export type FactorDay = {
  day: string;
  prior: string | null;
  formed: string | null;
  membership: string | null;
  universeSize?: number;
  momentumCoverage?: number;
  values: Values;
  legs: Record<string, { high: Leg; low: Leg }>;
};
type Model = {
  n: number;
  minimum: number;
  state: string;
  beta: Values | null;
  alpha: number | null;
  r2: number | null;
};
type PricingPoint = {
  day: string;
  prior: string | null;
  actual: number | null;
  fitted: number | null;
  rolling: Values | null;
  holdingBeta?: Values;
  coverage: number | null;
};
type Period = {
  start: string;
  end: string;
  n: number;
  actual: number;
  fitted: number;
  contributions: Record<string, number>;
  minHoldingCoverage: number | null;
};
export type PricingStudy = {
  market: Model;
  multi: Model;
  method: 'REGRESSION' | 'HOLDINGS';
  series: PricingPoint[];
  periods: { latest: Period | null; drawdown: Period | null };
};
type SortCell = { mean: number | null; n: number };
export type CrossSection = {
  window: number;
  premia: Record<string, SortCell & { se: number | null; t: number | null }>;
  daily: { day: string; n: number; prices: Values | null }[];
  sorts: Record<string, SortCell[][]>;
};
export type PricingReport = {
  factorVersion?: string;
  crossSection?: CrossSection | null;
  start: string;
  end: string;
  name: string | null;
  explanationId?: string;
  factors: Factor[];
  rows: FactorDay[];
  study: PricingStudy | null;
};
export const factorColor: Record<string, string> = {
  market: '#69d0e3',
  size: '#ba9bfc',
  value: '#e5b86e',
  profit: '#79d9ad',
  momentum: '#739ef2',
  lowVol: '#ee94a9',
};
export const percent = (v: number | null | undefined) => (v == null ? '—' : (v * 100).toFixed(2) + '%');
export const number = (v: number | null | undefined) => (v == null ? '—' : v.toFixed(2));

export function compounded(values: (number | null)[]) {
  let wealth = 1;
  return values.map((v) => {
    if (v == null) {
      wealth = 1;
      return null;
    }
    wealth *= 1 + v;
    return wealth - 1;
  });
}
