import type { IncomePart } from './incomeReport';

export const targetExcess = .5;
export type StartingMode = 'carry' | 'cash';
export type WindowReturn = { net: number; excess: number; style: number; drawdown: number };
export type AnnualWindow = {
  start: string; end: string; index: number; fund: number; broad: number;
  carry: WindowReturn; cash: WindowReturn; cashPending: boolean;
};

function drawdown(path: number[], from: number, to: number) {
  let high = path[from];
  let worst = 0;
  for (let i = from + 1; i <= to; i++) {
    high = Math.max(high, path[i]);
    worst = Math.min(worst, path[i] / high - 1);
  }
  return worst;
}

// validIncome verifies the month boundaries, reference paths and account alignment before this view is mounted.
export function annualWindows(part: IncomePart, rule: string, fund: string): AnnualWindow[] {
  const positions = new Map(part.dates.map((d, i) => [d, i]));
  const path = part.nav[rule];
  return part.launches.filter(v => v.kind === 'year').map(row => {
    const index = row.references['000300'];
    const ref = row.references[fund];
    const from = positions.get(row.signal)!;
    const to = positions.get(row.end)!;
    const account = row.accounts[rule].base;
    const point = (net: number, drop: number) => ({ net, excess: net - index, style: net - ref, drawdown: drop });
    return {
      start: row.start, end: row.end, index, fund: ref, broad: row.references['510300'],
      carry: point(path[to] / path[from] - 1, drawdown(path, from, to)),
      cash: point(account.net, account.drawdown), cashPending: account.pending > 0,
    };
  });
}

export function annualSummary(rows: AnnualWindow[], mode: StartingMode) {
  const values = rows.map(r => r[mode]);
  const sorted = values.map(v => v.excess).sort((a, b) => a - b);
  const n = rows.length;
  const minimum = sorted[0];
  const maximum = sorted[n - 1];
  return {
    n, minimum, maximum, mid: (sorted[Math.floor(n / 2)] + sorted[Math.floor((n - 1) / 2)]) / 2,
    low: values.findIndex(v => v.excess === minimum), high: values.findIndex(v => v.excess === maximum),
    wins: values.filter(v => v.excess > 0).length, style: values.filter(v => v.style > 0).length,
    goals: values.filter(v => v.excess >= targetExcess).length,
    losses: values.filter(v => v.net < 0).length, relativeOnly: values.filter(v => v.net < 0 && v.excess > 0).length,
  };
}
