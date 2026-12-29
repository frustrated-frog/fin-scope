import type { CarryReport, Reinvested } from './carryReport';

export const groups = {
  RISK_PATH: {
    title: '隔夜强度与波动预算',
    method: '原分红组合占 75%，前 11 个月隔夜强度占 25%。沪深 300 近 20 日年化波动超过 18% 时按比例降低下月目标仓位。',
    rules: ['RISK_PATH', 'BALANCED', 'OVERNIGHT', 'RISK_BASE', 'FIXED', 'LAG_RISK'],
  },
  DURABLE: {
    title: '持续盈利与估值',
    method: '原组合占一半，另两项等权考察低估值和五次财务截面的盈利水平。',
    rules: ['DURABLE', 'BALANCED', 'ELIGIBLE', 'VALUE', 'QUALITY', 'LATE', 'UNBUFFERED', 'NO_BANK', 'BASE_NO_BANK'],
  },
  STEADY_PATH: {
    title: '跑赢频率与隔夜风险',
    method: '跳过信号当月，比较前 11 个月的跑赢天数占比，排除隔夜强度最低的约一成股票。',
    rules: ['STEADY_PATH', 'BALANCED', 'COMMON', 'SMOOTH', 'GUARD', 'TOTAL', 'OVERNIGHT', 'LAG'],
  },
};
export const names: Record<string, string> = {
  RISK_PATH: '隔夜强势降仓', RISK_BASE: '原组合同比降仓', FIXED: '隔夜固定 75% 倍率', LAG_RISK: '隔夜再滞后一月',
  BALANCED: '原分红组合', DURABLE: '持续盈利与估值', ELIGIBLE: '仅限估值有效池', VALUE: '仅加低估值',
  QUALITY: '仅加盈利', LATE: '估值再滞后一月', UNBUFFERED: '取消优先留仓',
  NO_BANK: '主组去银行', BASE_NO_BANK: '原组去银行', STEADY_PATH: '跑赢频率与过滤', COMMON: '仅限行情有效池',
  SMOOTH: '仅加跑赢频率', GUARD: '仅过滤隔夜弱势', TOTAL: '累计涨幅与过滤', OVERNIGHT: '偏好隔夜强势', LAG: '行情再滞后一月',
};
export const eras = { past: '2013–2019', middle: '2019–2021', latest: '2022–2026' };
export const cases = { base: '25 万标准', friction: '摩擦加倍', delay: '多等一个交易日', smaller: '10 万元', larger: '100 万元' };
export const modes = { cash: '空仓重启', carry: '连续持有' };
export const criteria: Record<string, string> = {
  positive: '净收益为正', beatsBase: '跑赢原组合', beatsFunds: '跑赢两只基金', drawdown: '回撤增加不超过 3 点',
  friction: '摩擦加倍仍胜原组', delay: '延迟成交仍胜原组', nonbank: '去银行后仍胜原组', paired: '正月均差且校正 p < 0.05',
  reconciled: '无待核对账本', rolling: '重启和连续均过半胜原组', stressDrawdown: '停牌折价后回撤达标',
  beatsRiskBase: '胜同仓位原组合', beatsFixed: '胜固定倍率隔夜组',
};

export function gateKeys(primary: FactorStudy['primary']) {
  const extra = primary === 'RISK_PATH' ? ['stressDrawdown', 'beatsRiskBase', 'beatsFixed'] :
    [primary === 'DURABLE' ? 'nonbank' : 'rolling'];
  return ['positive', 'beatsBase', 'beatsFunds', 'drawdown', 'friction', 'delay', 'paired', 'reconciled', ...extra];
}

export type Mode = keyof typeof modes;
export type Era = keyof typeof eras;
export type Scenario = keyof typeof cases;
type Net = { net: number; drawdown: number };
type Metric = Net & { costRate: number; fills: number; exposure: number; pending: number; basisGaps: number };
type Range = { start: string; end: string };
type Rolling = Range & Record<Mode, Record<string, Net & { flagged: number }>> & { refs: Record<string, number> };
type Stat = { count: number; positive: number; winBase: number; winIndex: number; goals: number;
  flagged: number; low: number; median: number; high: number; best: number };
type Test = { left: string; right: string; months: number; mean: number | null; lower: number | null;
  upper: number | null; adjusted: number | null };
type Contribution = [string, number][];
export type Part = Range & {
  metrics: Record<string, Record<Scenario, Metric>>; refs: Record<string, number>;
  windows: Rolling[]; annual: Record<string, Record<Mode, Stat>>;
  years: (Range & { complete: boolean; nets: Record<string, number> })[];
  attribution: Record<string, { gains: Contribution; losses: Contribution }>;
  gates: Record<string, boolean>; tests: Test[]; checks: { accounts: number; fills: number; priceChecks: number };
  pending: Record<string, number>; prefixes: number; staleMonths?: number;
  seats?: Record<string, { bank: number; slots: number }>;
  risk?: { months: number; reduced: number; average: number; minimum: number; peak: number; day: string; required: number };
  stress?: Record<string, { days: number; peak: number; drawdown: number }>;
};
export type FactorStudy = {
  primary: keyof typeof groups; base: 'BALANCED'; digest: string; plan: string; family: number;
  passed: boolean; parts: Partial<Record<Era, Part>>; continuous?: CarryReport; reinvested?: Reinvested;
};
export type FactorCatalog = { studies: FactorStudy[]; errors: string[] };
const counts = { past: 63, middle: 22, latest: 48 };
const finite = Number.isFinite;
export const near = (a: number, b: number) => Math.abs(a - b) < 1e-8;

function validAnnual(p: Part, rule: string, mode: Mode) {
  const a = p.annual[rule][mode];
  const rows = p.windows;
  return rows.every(r => {
    const item = r[mode][rule];
    return r.start >= p.start && r.end <= p.end && r.start < r.end && finite(r.refs['000300']) &&
      finite(item.net) && finite(item.drawdown) && item.drawdown <= 0 && [0, 1].includes(item.flagged);
  }) && a.count === rows.length && a.positive === rows.filter(r => r[mode][rule].net > 0).length &&
    a.winBase === rows.filter(r => r[mode][rule].net > r[mode].BALANCED.net).length &&
    a.winIndex === rows.filter(r => r[mode][rule].net > r.refs['000300']).length &&
    a.goals === rows.filter(r => r[mode][rule].net - r.refs['000300'] >= 0.5).length &&
    a.flagged === rows.filter(r => r[mode][rule].flagged).length && [a.low, a.median, a.high, a.best].every(finite);
}

function validRisk(p: Part, era: Era) {
  const { risk, stress, gates, metrics } = p;
  if (!risk || !stress || risk.required !== (era === 'past' ? .05 : -.03)) {
    return false;
  }
  const enough = (a: number, b: number) => a >= b + risk.required - 1e-12;
  const net = metrics.RISK_PATH.base.net;
  return risk.months === counts[era] + (era === 'latest' ? 12 : 11) &&
    Number.isInteger(risk.reduced) && risk.reduced >= 0 && risk.reduced <= risk.months &&
    risk.minimum > 0 && risk.average >= risk.minimum && risk.average <= 1 &&
    finite(risk.peak) && risk.peak >= 0 && near(risk.minimum, .18 / Math.max(.18, risk.peak)) &&
    /^\d{4}-\d{2}-\d{2}$/.test(risk.day) && risk.day < p.end &&
    gates.drawdown === enough(metrics.RISK_PATH.base.drawdown, metrics.OVERNIGHT.base.drawdown) &&
    gates.stressDrawdown === enough(stress.RISK_PATH.drawdown, stress.OVERNIGHT.drawdown) &&
    gates.beatsFixed === (net > metrics.FIXED.base.net) && gates.beatsRiskBase === (net > metrics.RISK_BASE.base.net) &&
    groups.RISK_PATH.rules.every(k => {
      const s = stress[k];
      return Number.isInteger(s.days) && s.days >= 0 && s.peak >= 0 && s.peak <= 1 &&
        s.drawdown >= -1 && s.drawdown <= 0 && (s.days > 0 || (s.peak === 0 && near(s.drawdown, metrics[k].base.drawdown)));
    });
}

export function validMetrics(p: Pick<Part, 'metrics' | 'years' | 'attribution'>, rule: string) {
  const variants = p.metrics[rule];
  const attr = p.attribution[rule];
  const total = p.years.reduce((v, y) => v * (1 + y.nets[rule]), 1) - 1;
  return near(total, variants.base.net) &&
    [attr.gains, attr.losses].every(rows => rows.every(([code, value]) => /^\d{6}$/.test(code) && finite(value))) &&
    (Object.keys(cases) as Scenario[]).every(k => {
      const m = variants[k];
      return [m.net, m.drawdown, m.costRate, m.fills, m.exposure, m.pending, m.basisGaps].every(finite) &&
        m.drawdown <= 0 && m.costRate >= 0 && m.fills >= 0 && m.exposure >= 0 && m.exposure <= 1;
    });
}

function validPart(p: Part, era: Era, data: FactorStudy) {
  const gates = gateKeys(data.primary);
  const budget = data.primary === 'RISK_PATH';
  const rules = groups[data.primary].rules;
  const refs = ['000300', '510300', era === 'past' ? '510880' : '512890'];
  const t = p.tests[0];
  const total = (key: string) => p.years.reduce((v, y) => v * (1 + y.nets[key]), 1) - 1;
  return p.windows.length === counts[era] && p.checks.accounts === (counts[era] + 1) * 5 * rules.length &&
    p.checks.fills === p.checks.priceChecks && p.years[0].start === p.start && p.years[p.years.length - 1].end === p.end &&
    refs.every(k => near(total(k), p.refs[k])) && t.left === data.primary && t.right === data.base &&
    t.months === counts[era] + 11 && p.tests.length === (budget ? 7 : 9) &&
    [t.mean, t.lower, t.upper, t.adjusted].every(v => v === null || finite(v)) &&
    Object.keys(p.gates).length === gates.length && gates.every(k => typeof p.gates[k] === 'boolean') &&
    (budget ? validRisk(p, era) : !p.risk && !p.stress) &&
    rules.every(rule => validMetrics(p, rule) && validAnnual(p, rule, 'cash') && validAnnual(p, rule, 'carry'));
}

export function validStudy(data: FactorStudy, through: string) {
  try {
    const keys: Era[] = data.primary === 'DURABLE' ? ['middle', 'latest'] : ['past', 'middle', 'latest'];
    return data.base === 'BALANCED' && data.parts.latest?.end === through && Object.keys(data.parts).length === keys.length &&
      /^[a-f0-9]{64}$/.test(data.digest) && data.family === (data.primary === 'RISK_PATH' ? 21 : 9 * keys.length) &&
      keys.every(k => validPart(data.parts[k]!, k, data)) &&
      data.passed === keys.every(k => Object.values(data.parts[k]!.gates).every(Boolean));
  } catch {
    return false;
  }
}
