import {
  eras, gateList, modeList, peers, refs, rules, scenarios, tests, yearly,
  type EarningsReport, type Era, type Month, type Part, type Seats,
} from './earningsReport';

const finite = Number.isFinite;
const close = (x: number, y: number) => Math.abs(x - y) < 1e-8;
const integer = (x: number) => Number.isInteger(x) && x >= 0;
const digest = (v: string) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const date = (day: string) => /^\d{4}-\d\d-\d\d$/.test(day) && new Date(day).toISOString().slice(0, 10) === day;
const delta = (a: string, b: string) =>
  12 * (Number(a.slice(0, 4)) - Number(b.slice(0, 4))) + Number(a.slice(5, 7)) - Number(b.slice(5, 7));
const validNet = (v: number) => finite(v) && v > -1;
const validLoss = (v: number) => validNet(v) && v <= 0;

function seats(row: Seats) {
  return [row.size, row.common, row.valued, row.rising, row.fast, row.fallingFast,
    row.losses, row.peers, row.industries, row.largest].every(integer) && row.size > 0 && row.size <= 20 &&
    row.valued <= row.size && row.peers <= row.size && row.common <= Math.min(row.valued, row.peers) &&
    row.common >= row.valued + row.peers - row.size && Math.max(row.rising, row.fast, row.losses) <= row.valued &&
    row.fallingFast <= row.fast && row.rising + row.fallingFast <= row.valued &&
    row.industries <= row.size && row.largest <= row.size &&
    (row.peers ? row.meanPeer !== null && finite(row.meanPeer) && row.meanPeer >= 0 && row.meanPeer <= 1
      : row.meanPeer === null);
}

function validMonth(m: Month, prior: string, complete: boolean) {
  const age = delta(m.day, m.vintage);
  return m.day === prior && date(m.start) && date(m.end) && m.day < m.start && m.start <= m.end &&
    delta(m.end, m.day) === 1 && m.start.slice(0, 7) === m.end.slice(0, 7) && m.complete === complete &&
    [...rules, ...refs].every(k => validNet(m.nets[k])) && date(m.vintage) && m.vintage < m.day &&
    m.stale === (age > 18 || (age === 18 && m.day.slice(-2) > m.vintage.slice(-2))) &&
    m.dates.length === 3 && m.dates.every((d, i) => date(d) && delta(m.day, d) === 1 + i * 3) &&
    [m.count, m.common, m.valued, m.matched, m.flat, m.peers, m.overlap].every(integer) &&
    m.count > 0 && m.matched <= m.count && m.peers <= m.matched && m.flat <= m.valued && m.valued <= m.count &&
    m.common <= Math.min(m.peers, m.valued) && m.common >= m.peers + m.valued - m.count &&
    seats(m.DUAL) && seats(m.BALANCED) && m.overlap <= Math.min(m.DUAL.size, m.BALANCED.size);
}

function validWindows(p: Part) {
  if (!p.windows.every((w, i) => {
    const block = p.months.slice(i, i + 12);
    return w.start === block[0].start && w.end === block[11].end && block[11].complete &&
      [...rules, ...refs].every(k => {
        const net = k in p.references ? w.references[k as keyof typeof w.references] :
          p.paths.base.carry[k as keyof typeof p.full].net[i];
        return close(net, block.reduce((x, m) => x * (1 + m.nets[k]), 1) - 1);
      });
  })) {
    return false;
  }
  for (const mode of modeList) {
    const expected = yearly(p, 'DUAL', 'base', mode).summary;
    const given = p.annual[mode];
    if (!peers.every(k => expected.wins[k] === given.wins[k]) || expected.count !== given.count ||
        expected.losses !== given.losses || expected.flagged !== given.flagged || expected.goals !== given.goals ||
        !close(expected.low, given.low) || !close(expected.best, given.best)) {
      return false;
    }
    for (const c of scenarios) {
      for (const k of rules) {
        const row = p.paths[c][mode][k];
        const first = p.paths[c].cash[k];
        if (![row.net, row.drawdown, row.flagged].every(values => values.length === p.windows.length) ||
            !row.net.every(validNet) || !row.drawdown.every((v, i) => validLoss(v) && v <= row.net[i] + 1e-8) ||
            !row.flagged.every(v => v === 0 || v === 1) || !close(first.net[0], row.net[0]) ||
            !close(first.drawdown[0], row.drawdown[0]) || first.flagged[0] !== row.flagged[0]) {
          return false;
        }
      }
    }
  }
  return true;
}

function validGates(p: Part) {
  const full = p.full;
  const hurdle = Math.max(p.references['510300'].net, p.references['512890'].net);
  const win = (c: 'base' | 'friction' | 'delay') => full.DUAL[c].net > Math.max(full.BALANCED[c].net, hurdle);
  const majority = (mode: 'cash' | 'carry') => {
    const { count, wins } = p.annual[mode];
    return 2 * Math.min(wins.BALANCED, wins['510300'], wins['512890']) > count;
  };
  const test = p.tests.BALANCED;
  const expected = {
    base: win('base'), friction: win('friction'), delay: win('delay'),
    drawdown: full.DUAL.base.drawdown >= full.BALANCED.base.drawdown,
    cash: majority('cash'), carry: majority('carry'),
    both: full.DUAL.base.net > Math.max(full.ACCEL.base.net, full.PEERS.base.net),
    lag: full.LAG.base.net > full.BALANCED.base.net, fresh: full.FRESH.base.net > full.BALANCED.base.net,
    coverage: p.months.every(m => m.common >= 100 && m.common * 2 >= m.count), clear: p.risk.DUAL.pending === 0,
    significant: test.mean > 0 && test.adjusted !== null && test.adjusted < .05,
  };
  return gateList.every(k => p.gates[k] === expected[k]);
}

function validPart(p: Part, era: Era) {
  const latest = era === 'latest';
  const n = latest ? 59 : 33;
  const checks = p.checks;
  if (p.signal !== (latest ? '2021-12-31' : '2019-03-29') || p.start !== p.months[0].start ||
      p.end !== (latest ? '2026-12-25' : '2021-12-31') || p.end !== p.months[p.months.length - 1].end ||
      p.months.length !== n + Number(latest) || p.windows.length !== n - 11 ||
      checks.accounts !== 50 * (n - 10) || checks.controls !== checks.accounts / 10 ||
      !integer(checks.fills) || checks.priceChecks !== checks.fills || !integer(checks.accountDays) ||
      p.prefixes.length !== (latest ? 4 : 2) || !p.prefixes.every(c => c.paths === 50 && digest(c.digest) &&
        date(c.through) && c.signals === p.months.filter(m => m.day < c.through).length) ||
      !p.months.every((m, i) => validMonth(m, i ? p.months[i - 1].end : p.signal, i < n))) {
    return false;
  }
  for (const key of rules) {
    const risk = p.risk[key];
    if (!integer(risk.pending) || !integer(risk.basisGaps) || !integer(risk.endStale) ||
        !Object.values(risk.rights).every(integer) || !risk.marks.every(m => integer(m.trial) &&
          m.trial <= p.windows.length && scenarios.includes(m.case) && /^\d{6}$/.test(m.code) && integer(m.shares) &&
          m.shares > 0 && finite(m.mark) && m.mark > 0 && date(m.day) && m.last < m.day &&
          (!m.nextDay || m.nextDay > m.day))) {
      return false;
    }
    for (const c of scenarios) {
      const metric = p.full[key][c];
      if (!validNet(metric.net) || !validLoss(metric.drawdown) || !integer(metric.fills) ||
          !integer(metric.basisGaps) || !integer(metric.pending) || !finite(metric.exposure) ||
          metric.exposure < 0 || metric.exposure > 1 || !finite(metric.costRate) || metric.costRate < 0) {
        return false;
      }
    }
  }
  return refs.every(k => validLoss(p.references[k].drawdown)) &&
    [...rules, ...refs].every(k => close(p.months.reduce((v, m) => v * (1 + m.nets[k]), 1) - 1,
      k in p.references ? p.references[k as keyof typeof p.references].net : p.full[k as keyof typeof p.full].base.net)) &&
    p.relative.length === 2 && p.relative.every(r =>
      close(r.cents / 25000000, p.full[r.left].base.net - p.full[r.right].base.net) &&
      [...r.gain, ...r.loss].every(v => /^\d{6}$/.test(v.code) && Number.isInteger(v.cents))) &&
    tests.every(k => {
      const test = p.tests[k];
      const mean = p.months.slice(0, n).reduce((v, m) => v + m.nets.DUAL - m.nets[k], 0) / n;
      return test.months === n && test.iterations === 10000 && test.block === 3 && close(mean, test.mean) &&
        finite(test.lower) && finite(test.upper) && test.lower <= test.upper &&
        (test.p === null ? test.adjusted === null : test.p > 0 && test.adjusted !== null &&
          test.p <= test.adjusted && test.adjusted <= 1);
    }) && validWindows(p) && validGates(p);
}

export function validEarnings(value: EarningsReport, through: string) {
  try {
    if (value.version !== 'earnings-summary-v1' || value.primary !== 'DUAL' || value.plan !== '11f33574' ||
        ![value.study, value.ledger, value.parent, value.seats, value.digest].every(digest) ||
        !value.parent.startsWith('d68009da5d15') || value.family !== 22 || value.parts.latest.end !== through ||
        !eras.every(e => validPart(value.parts[e], e))) {
      return false;
    }
    const family = eras.flatMap(e => tests.map(k => value.parts[e].tests[k]))
      .sort((a, b) => (a.p ?? 1) - (b.p ?? 1));
    let adjusted = 0;
    for (const [i, test] of family.entries()) {
      adjusted = Math.min(1, Math.max(adjusted, (test.p ?? 1) * (family.length - i)));
      if (test.adjusted !== null && !close(adjusted, test.adjusted)) {
        return false;
      }
    }
    return value.advance === eras.every(e => gateList.every(k => value.parts[e].gates[k]));
  } catch {
    return false;
  }
}
