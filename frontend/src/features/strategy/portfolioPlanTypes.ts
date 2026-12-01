export const methods = {
  STRATEGY: '沿用策略权重',
  EQUAL: '等权',
  MIN_VARIANCE: '最小方差',
  RISK_PARITY: '风险平价',
};
export type Method = keyof typeof methods;
export const views = { build: '组合构建', capital: '策略资本', risk: '风险预算', attribution: '行业归因', manage: '组合运行' };
export type View = keyof typeof views;
export const fmt = (v: number | null, digits = 2) =>
  v == null
    ? '—'
    : v.toLocaleString('zh-CN', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
export const pct = (v: number | null) => (v == null ? '—' : fmt(v * 100) + '%');
export const yuan = (v: number) => '¥ ' + fmt(v);
export const signed = (v: number | null) => (v == null ? '—' : (v > 0 ? '+' : '') + fmt(v, 0));
export type MethodResult = {
  equity: number;
  method: Method;
  weight: number;
  cash: number;
  cost: number;
  vol: number | null;
  momentum: number | null;
  blocked: string | null;
  breaches: string[];
  turnover: number;
};
export interface Stock {
  code: string;
  sector: string;
  price: number;
  shares: number;
  sellable: number;
  current: number;
  raw: number;
  desired: number | null;
  target: number;
  weight: number;
  delta: number;
  cost: number;
  reasons: string[];
  risk: number | null;
  priorRisk: number | null;
  offset: number;
  netIntent: number | null;
  legs: { version: number; held: number; target: number | null; delta: number | null }[];
}
export interface Attribution {
  available: boolean;
  reason?: string;
  end: string | null;
  active: number;
  gross: number;
  benchmark: number;
  cost: number;
  allocation: number;
  selection: number;
  interaction: number;
  rows: {
    sector: string;
    weight: number;
    benchmark: number;
    allocation: number;
    selection: number;
    interaction: number;
  }[];
}
export const riskModels = {
  SAMPLE: '样本协方差', EWMA: '指数加权 EWMA', LEDOIT_WOLF: 'Ledoit–Wolf 收缩',
  STYLE6_V1: '六因子风险模型', FACTOR_V1: '多因子风险模型 v1', SHRINK_V1: '收缩协方差 v1',
};
export const styleFactors = { market: '市场', size: '规模', value: '价值', profit: '盈利', momentum: '动量', lowVol: '低波' };
export type StyleFactor = keyof typeof styleFactors;
export type RiskModel = keyof typeof riskModels;
export type RiskSource = StyleFactor | 'industry' | 'style' | 'specific';
export type ForecastRisk = { vol: number | null; momentum: number | null; exposure?: Partial<Record<StyleFactor, number>>; sources?: Partial<Record<RiskSource, number>> };
export type RiskComparison = {
  model: { requested: RiskModel; used: RiskModel; window: number; day: string; members?: number; reason?: string; components: RiskSource[];
    observations?: number; first?: string; decay?: number; shrinkage?: number; factorVersion?: string;
    factorCov?: number[][]; stockCov?: { codes: string[]; values: number[][] } };
  actual: ForecastRisk;
  desired: ForecastRisk | null;
  target: ForecastRisk | null;
};
export interface Plan {
  comparison?: RiskComparison;
  day: string;
  at: string;
  dates: string[];
  pool: string[];
  classified: number;
  equity: number;
  cash: number;
  receivable: number;
  selected: MethodResult;
  methods: MethodResult[];
  before: { vol: number | null; momentum: number | null };
  offset: number;
  overlap: number;
  stocks: Stock[];
  sectors: { name: string; current: number; weight: number; contribution: number | null }[];
  capital: {
    version: number;
    name: string;
    capital: number;
    equity: number;
    cash: number;
    receivable: number;
    fees: number;
    weight: number;
    completion: number | null;
    buyValue: number;
    sellValue: number;
    liquidityDays: number | null;
  }[];
  attribution: { current: Attribution; proposed: Attribution };
}
