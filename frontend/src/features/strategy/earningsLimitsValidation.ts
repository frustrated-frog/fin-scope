import { annualRows, eras, modeList, peers, scenarios, tests, type EarningsReport, type Era, type Part } from './earningsReport';
import { arms, limits, testPairs, variants, type Board, type Edition, type LimitStudy } from './earningsLimitReport';

const finite = Number.isFinite;
const count = (n: number) => Number.isInteger(n) && n >= 0;
const near = (x: number, y: number) => Math.abs(x - y) < 1e-8;
const digest = (v: string) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const net = (v: number) => finite(v) && v > -1;
const loss = (v: number) => net(v) && v <= 0;

function validPaths(p: Part, board: Board) {
  for (const scenario of scenarios) {
    for (const mode of modeList) {
      const group = board.paths[scenario][mode];
      for (const k of arms) {
        const row = group[k];
        const initial = board.paths[scenario].cash[k];
        if (![row.net, row.drawdown, row.flagged].every(a => a.length === p.windows.length) ||
            !row.net.every(net) || !row.drawdown.every((d, i) => loss(d) && d <= row.net[i] + 1e-8) ||
            !row.flagged.every(n => n === 0 || n === 1) || initial.flagged[0] !== row.flagged[0] ||
            !near(initial.net[0], row.net[0]) || !near(initial.drawdown[0], row.drawdown[0])) {
          return false;
        }
        if (k === 'DUAL' || k === 'BALANCED') {
          const prior = p.paths[scenario][mode][k];
          if (!prior.net.every((v, i) => near(row.net[i], v) && near(row.drawdown[i], prior.drawdown[i]) &&
              prior.flagged[i] === row.flagged[i])) {
            return false;
          }
        }
        if (scenario === 'base') {
          const { summary } = annualRows(p, row, group.BALANCED);
          const stated = board.annual[mode][k];
          if (stated.count !== summary.count || stated.losses !== summary.losses || stated.goals !== summary.goals ||
              stated.flagged !== summary.flagged || !near(stated.low, summary.low) || !near(stated.best, summary.best) ||
              !peers.every(peer => stated.wins[peer] === summary.wins[peer])) {
            return false;
          }
        }
      }
    }
  }
  return true;
}

function validBoard(p: Part, board: Board, edition: Edition) {
  const c = board.checks;
  if (c.accounts !== 40 * (p.windows.length + 1) || !count(c.fills) || c.fills !== c.priceChecks ||
      !Array.isArray(board.details)) {
    return false;
  }
  if (edition === 'raw') {
    if (c.controls !== c.accounts / 4 || board.details.length > 0) {
      return false;
    }
  } else {
    const known = new Set<string>();
    if (c.changed !== 78 || c.unchanged !== c.accounts - c.changed || c.conflicts !== 52 ||
        c.deliveries !== 30 || c.losses !== 20 || board.details.length !== 10) {
      return false;
    }
    for (const item of board.details) {
      const id = item.rule + item.case;
      const size = item.surrendered ?? 0;
      const issued = Math.floor((size * 4376 + (edition === 'extra' ? 9999 : 0)) / 10000);
      if (!['D_RISE', 'D_BOTH'].includes(item.rule) || !scenarios.includes(item.case) || known.has(id) ||
          !count(size) || !size || item.issued !== issued || item.carriedCents !== size * 1306 || !item.writtenDown ||
          (item.cashShares !== undefined && (!count(item.cashShares) ||
            item.creditCents !== Math.round(item.cashShares * 133169 * 4 / 5000))) ||
          !item.sales?.every(s => s.day >= '2026-10-29' && s.day <= p.end &&
            [s.quantity, s.grossCents, s.feeCents].every(count))) {
        return false;
      }
      known.add(id);
    }
  }
  for (const k of arms) {
    const seats = board.seats[k];
    const risk = board.risk[k];
    if (!Object.values(seats).every(count) || seats.months !== p.months.length || seats.size > seats.months * 20 ||
        seats.peak > 20 || seats.largest > seats.months * seats.peak || seats.missing > seats.size ||
        seats.rising > seats.size || (/CAP|BOTH/.test(k) && seats.peak > 3) ||
        (/RISE|BOTH/.test(k) && seats.rising !== seats.size) || !Object.values(risk).every(count) ||
        risk.pending > c.accounts / 8 || (edition !== 'raw' && (risk.conflicts || risk.writeDowns))) {
      return false;
    }
    for (const scenario of scenarios) {
      const row = board.full[k][scenario];
      if (!net(row.net) || !loss(row.drawdown) || row.drawdown > row.net + 1e-8 || !finite(row.costRate) ||
          row.costRate < 0 || !finite(row.exposure) || row.exposure < 0 || row.exposure > 1 ||
          ![row.fills, row.pending, row.basisGaps].every(count)) {
        return false;
      }
      if (k === 'DUAL' || k === 'BALANCED') {
        const original = p.full[k][scenario];
        if (!(Object.keys(original) as (keyof typeof row)[]).every(key => near(row[key], original[key]))) {
          return false;
        }
      }
    }
  }
  return (['base', 'main'] as const).every(side => {
    const [prior, cap, rise, both] = limits.map(item => board.full[item[side]].base.net);
    return near(both - cap - rise + prior, board.interaction[side === 'base' ? 'BALANCED' : 'DUAL']);
  }) && validPaths(p, board);
}

function validPart(era: Era, p: Part, study: LimitStudy) {
  const part = study.parts[era];
  const rows = part.tests;
  return variants(era).length === Object.keys(part.boards).length &&
    variants(era).every(v => validBoard(p, part.boards[v]!, v)) &&
    part.prefixes.length === p.prefixes.length && part.prefixes.every((s, i) => s.through === p.prefixes[i].through &&
      s.signals === p.prefixes[i].signals && s.paths === 40 && digest(s.digest)) &&
    rows.length === testPairs.length && rows[0].p === p.tests.BALANCED.p && near(rows[0].mean, p.tests.BALANCED.mean) &&
    rows.every((row, i) => row.left === testPairs[i][0] && row.right === testPairs[i][1] &&
      row.months === p.windows.length + 11 && row.block === 3 && row.iterations === 10000 && finite(row.mean) &&
      finite(row.lower) && finite(row.upper) && row.lower <= row.upper && (row.p === null ? row.adjusted === null :
        finite(row.p) && row.p > 0 && row.adjusted !== null && row.p <= row.adjusted && row.adjusted <= 1));
}

export function validLimits(data: EarningsReport, study: LimitStudy) {
  try {
    if (study.version !== 'matched-limits-summary-v1' || study.plan !== '9b46e61c' || study.review !== '691166d1' ||
        study.family !== 40 || study.parent !== data.digest || study.advance !== false ||
        ![study.digest, study.parent, study.replay, study.revision].every(digest) ||
        !eras.every(e => validPart(e, data.parts[e], study))) {
      return false;
    }
    const family = eras.flatMap(e => [...study.parts[e].tests, ...tests.filter(k => k !== 'BALANCED')
      .map(k => ({ p: data.parts[e].tests[k].p, adjusted: null }))]).sort((a, b) => (a.p ?? 1) - (b.p ?? 1));
    let high = 0;
    return family.length === 40 && family.every(({ p, adjusted }, i) => {
      high = Math.min(1, Math.max(high, (p ?? 1) * (family.length - i)));
      return adjusted === null || near(high, adjusted);
    });
  } catch {
    return false;
  }
}
