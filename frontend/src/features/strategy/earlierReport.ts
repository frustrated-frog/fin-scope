import type { CashStarts, Launch, Ready } from './longHorizonReport';
import { validFollowup, validQuality, type QualityGrowth } from './qualityGrowthReport';

export type Segment = 'value' | 'quality';
type Amounts = Record<string, number>;
type Effect = { net: number; added: number; omitted: number; shared: number };
type Audit = {
  digest: string; prefixes: { through: string; signals: number; paths: number }[];
  outcomes: { changed: number; pendingBefore: number; pendingAfter: number; original: Record<Segment, Amounts> };
  parts: Record<Segment, { changes: Record<string, { targets: number; days: number }>;
    effects: Record<string, { full: Effect }> }>;
};
export type EarlierPart = Pick<QualityGrowth, 'years' | 'comparison' | 'selections'> & {
  dates: string[]; nav: Record<string, number[]>; launches: Launch[]; events: Amounts;
  summary: { rolling: CashStarts['summary']; count: number; pending: Amounts };
  checks: QualityGrowth['checks'] & { priceChecks: number };
};
export type EarlierReport = {
  version: string; digest: string; reviewOf: string; cases: CashStarts['cases']; audit: Audit;
  parts: Record<Segment, EarlierPart>; coverage: QualityGrowth['summary']['coverage'];
  repair: { patch: { codes: number; days: number }; overlap: { sessions: number; minimum: number; shared: number } };
  bounds: { paired: number; changes: number };
};
export const labels: Record<string, string> = {
  EP_ONLY: '原盈价比', L4: '盈价与盈利能力', REPORT: '财报质量成长', LOCK: '保留缺数股名次',
  CASH_VETO: '现金流筛查', '000300': '沪深 300', '510300': '沪深 300 ETF', '510880': '红利 ETF', '512890': '红利低波 ETF',
};
export const segments = {
  value: { rules: ['EP_ONLY', 'L4'], start: '2018-02-01', months: 47, fund: '510880',
    tests: ['EP_ONLY-510880', 'L4-510880', 'EP_ONLY-L4'] },
  quality: { rules: ['EP_ONLY', 'L4', 'REPORT', 'LOCK', 'CASH_VETO'], start: '2019-04-01', months: 33, fund: '512890',
    tests: ['CASH_VETO-EP_ONLY', 'CASH_VETO-512890', 'EP_ONLY-512890', 'REPORT-EP_ONLY', 'LOCK-REPORT', 'LOCK-EP_ONLY'] },
};

function validPart(data: EarlierReport, name: Segment) {
  const part = data.parts?.[name];
  const audit = data.audit.parts?.[name];
  const { months, start, rules, tests, fund } = segments[name];
  const scenarios = ['base', 'delay', 'friction', 'smaller', 'larger'];
  const funds = ['000300', '510300', '510880', ...(fund === '512890' ? [fund] : [])];
  if (!part || !audit || !Array.isArray(part.dates) || !Array.isArray(part.launches) || !part.events ||
      part.comparison?.months !== months || part.summary?.count !== months - 11 ||
      part.launches.length !== months - 10 || part.checks?.accounts !== rules.length * 5 * part.launches.length ||
      part.checks.priceChecks !== part.checks.fills || !Array.isArray(part.years) || !part.years.length) {
    return false;
  }
  const { dates, nav, launches } = part;
  const first = launches[0];
  const keys = [...rules, ...funds];
  if (dates[1] !== start || dates[dates.length - 1] !== '2021-12-31' || first?.kind !== 'full' ||
      first.signal !== dates[0] || first.end !== dates[dates.length - 1] || first.days !== dates.length - 1 ||
      !dates.every((day, i) => typeof day === 'string' && (!i || day > dates[i - 1])) ||
      !part.years.every(y => y?.year && keys.every(k => Number.isFinite(y.nets?.[k]))) ||
      !keys.every(k => Array.isArray(nav?.[k]) && nav[k].length === dates.length &&
        nav[k].every(v => Number.isFinite(v) && v > 0)) ||
      !tests.every(k => {
        const test = part.comparison.tests?.[k];
        return test?.months === months && test.block === 3 && test.iterations === 10000 &&
          (test.adjusted === null || [test.mean, test.lower, test.upper, test.adjusted].every(Number.isFinite));
      })) {
    return false;
  }
  const starts = dates.flatMap((d, i) => dates[i + 1] && d.slice(0, 7) !== dates[i + 1].slice(0, 7) ? [i] : []);
  starts.push(dates.length - 1);
  if (starts.length !== months + 1 || !launches.every((row, i) => {
    const a = starts[i ? i - 1 : 0];
    const b = i ? starts[i + 11] : dates.length - 1;
    return row?.kind === (i ? 'year' : 'full') && row.signal === dates[a] && row.start === dates[a + 1] &&
      row.end === dates[b] && row.days === b - a &&
      funds.every(k => Math.abs(nav[k][b] / nav[k][a] - 1 - row.references?.[k]) < 1e-7) &&
      rules.every(k => scenarios.every(s => {
        const result = row.accounts?.[k]?.[s];
        return result && [result.net, result.drawdown, result.fills, result.pending, result.costRate].every(Number.isFinite);
      }));
  })) {
    return false;
  }
  return rules.every(k => {
    const effect = audit.effects?.[k]?.full;
    const total = first.accounts[k].base.net;
    return Math.abs(nav[k][dates.length - 1] / nav[k][0] - 1 - total) < 1e-7 &&
      Number.isFinite(audit.changes?.[k]?.targets) && Number.isFinite(data.audit.outcomes.original?.[name]?.[k]) &&
      (k === 'EP_ONLY' || (effect && Math.abs(effect.added + effect.omitted + effect.shared -
        total + first.accounts.EP_ONLY.base.net) < 1e-7)) && scenarios.every(s => {
        const stats = part.summary.rolling?.[k]?.[s];
        const windows = launches.slice(1);
        return data.cases?.[s]?.capital > 0 && stats?.count === months - 11 &&
          [stats.median, stats.minimum].every(Number.isFinite) &&
          stats.losses === windows.filter(r => r.accounts[k][s].net < 0).length &&
          stats.pending === windows.filter(r => r.accounts[k][s].pending > 0).length &&
          [...funds, 'EP_ONLY'].every(code => stats.wins?.[code] === windows.filter(r =>
            r.accounts[k][s].net > (code === 'EP_ONLY' ? r.accounts.EP_ONLY[s].net : r.references[code])).length);
      });
  });
}

export function validEarlier(data: EarlierReport) {
  return data.version === 'early-cn-v1' && !!data.digest && !!data.reviewOf && !!data.audit?.digest &&
    Array.isArray(data.audit.prefixes) && data.audit.prefixes.length === 3 &&
    data.audit.prefixes.every(c => c?.through && c.paths > 0 && c.signals > 0) && data.repair?.overlap?.minimum >= .995 &&
    data.repair.patch?.days > 0 && data.bounds?.paired > 0 && data.coverage?.signals === 33 &&
    data.coverage.eligible > 0 && !!data.audit.outcomes && validPart(data, 'value') && validPart(data, 'quality');
}

export function laterLaunch(report: Ready): Launch | undefined {
  const { cashStarts: original, qualityGrowth: main } = report;
  if (!original || !main || !original.launches?.[0]?.accounts?.L4?.base ||
      !validQuality(main, original, report) || !validFollowup(main, original, report)) {
    return undefined;
  }
  const base = original.launches[0];
  return { ...base, accounts: { ...base.accounts, ...main.launches[0].accounts, ...main.followup!.launches[0].accounts } };
}
