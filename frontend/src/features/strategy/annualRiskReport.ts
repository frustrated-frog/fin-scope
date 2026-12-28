import type { StartingMode } from './annualWindowReturns';
import { eras, type Era, type IncomeReport } from './incomeReport';
import { rules, scenarios, type Participation } from './participationReport';

export type RiskPath = { net: number[]; drawdown: number[]; flagged: number[] };
export type RiskGroup = Record<string, RiskPath>;
export type AnnualRisk = {
  version: 'participation-risk-v1'; replay: string; digest: string;
  parts: Record<Era, Record<string, Record<StartingMode, RiskGroup>>>;
};

export const riskModes = { carry: '连续持仓', cash: '空仓重启' };
const same = (a: number, b: number) => Number.isFinite(a) && Math.abs(a - b) < 1e-10;
const fields = ['net', 'drawdown', 'flagged'] as const;
const digest = (value: string) => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const date = (value: string) => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value);

export function validAnnualRisk(data: Participation, report: IncomeReport, risk: AnnualRisk) {
  if (risk.version !== 'participation-risk-v1' || !digest(risk.digest) || !digest(risk.replay) ||
      risk.replay !== data.replay || data.study !== report.digest || !Object.keys(scenarios).every(c =>
        Number.isFinite(report.cases[c]?.capital) && report.cases[c].capital > 0)) {
    return false;
  }
  return eras.every(era => {
    const { windows, full } = data.parts[era];
    const { launches } = report.parts[era];
    if (!windows.every(w => date(w.start) && date(w.end))) {
      return false;
    }
    return Object.keys(scenarios).every(c => {
      const item = risk.parts?.[era]?.[c];
      return Object.keys(rules).every(key => {
        const carried = item?.carry?.[key];
        const cash = item?.cash?.[key];
        return carried && cash && fields.every(field => Array.isArray(carried[field]) && Array.isArray(cash[field]) &&
          carried[field].length === windows.length && cash[field].length === windows.length &&
          carried[field][0] === cash[field][0]) && windows.every((w, i) => {
          const original = launches[i + 1].accounts.BALANCED[c];
          if (key === 'BALANCED' && (!same(original.net, cash.net[i]) || !same(original.drawdown, cash.drawdown[i]) ||
              Number(original.pending > 0) !== cash.flagged[i])) {
            return false;
          }
          return carried.drawdown[i] >= full[key][c].drawdown && (['carry', 'cash'] as const).every(mode => {
            const path = item[mode][key];
            const net = path.net[i];
            const dd = path.drawdown[i];
            return Number.isFinite(net) && net > -1 && Number.isFinite(dd) && dd > -1 && dd <= Math.min(0, net) &&
              (path.flagged[i] === 0 || path.flagged[i] === 1) && (c !== 'base' || same(net, w[mode].nets[key]));
          });
        });
      });
    });
  });
}

function median(values: number[]) {
  const sorted = values.slice().sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid] + sorted[mid - 1]) / 2;
}

export function riskGap(group: RiskGroup, key: string, i: number) {
  const base = group.BALANCED;
  const path = group[key];
  const profit = path.net[i] - base.net[i];
  const protection = path.drawdown[i] - base.drawdown[i];
  return {
    profit, protection, improved: profit > 0 && protection > 0,
    pending: Boolean(path.flagged[i] || base.flagged[i]), losing: path.net[i] < 0,
  };
}

export function compareRisk(group: RiskGroup, key: string) {
  const path = group[key];
  const gaps = path.net.map((_, i) => riskGap(group, key, i));
  const protectedCount = gaps.filter(d => d.protection > 0).length;
  const higher = gaps.filter(d => d.profit > 0).length;
  const both = gaps.filter(d => d.improved).length;
  const flagged = gaps.filter(d => d.pending).length;
  return {
    gaps, count: gaps.length, protectedCount, higher, both, flagged,
    medianReturn: median(path.net), medianDrawdown: median(path.drawdown),
    losses: path.net.filter(net => net < 0).length, worst: Math.min(...path.drawdown),
  };
}

export function combinedRisk(risk: AnnualRisk, caseId: string, mode: StartingMode, key: string) {
  const gaps = eras.flatMap(era => compareRisk(risk.parts[era][caseId][mode], key).gaps);
  const clean = gaps.filter(d => !d.pending);
  const summary = (rows: typeof gaps) => ({
    count: rows.length, protectedCount: rows.filter(r => r.protection > 0).length,
    both: rows.filter(r => r.improved).length,
    stillLosing: rows.filter(r => r.improved && r.losing).length,
  });
  return { all: summary(gaps), clean: summary(clean) };
}
