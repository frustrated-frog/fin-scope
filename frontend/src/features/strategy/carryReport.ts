import { cases, groups, near, validMetrics, type Part, type Scenario } from './factorReport';

type Profile = {
  net: number; annualized: number; drawdown: number; high: string; low: string; recovery: string | null;
};
type Account = Profile & Part['metrics'][string]['base'] & {
  capital: number; equity: number; cash: number; receivable: number; withoutReceivable: number;
  longGaps: number; staleDays: number;
};
type WindowStats = {
  months: number; count: number; positive: number; beats: number; median: number; worst: number;
  start: string; end: string; goals: number | null;
};
type MarkRisk = {
  staleDays: number; longGaps: number; peak: number; peakDay: string | null;
  drawdown: number; haircutDrawdown: number; zeroDrawdown: number;
};
type AnnualReview = MarkRisk & Part['attribution'][string] & {
  start: string; end: string; opening: number; closing: number; exposure: number; costs: number;
};
export type RuleReview = MarkRisk & { years: AnnualReview[] };

export type CarryReport = Pick<Part, 'years' | 'attribution' | 'start' | 'end'> & {
  digest: string; plan: string; days: number; primary: string; tested: string; family: number;
  dates: string[]; nav: Record<string, number[]>; funds: Record<string, Profile>;
  metrics: Record<string, Record<Scenario, Account>>; windows: Record<string, WindowStats[]>;
  checks: Part['checks'] & { accountDays: number };
  review?: { digest: string; rules: Record<string, RuleReview> };
  tests: Record<string, { months: number; mean: number; lower: number; upper: number; adjusted: number }>;
};

type Receipt = { settled: number; credits: number; confirmed: number; changed: number; newEvents: number };
export type Reinvested = CarryReport & {
  payments: { events: number; confirmed: number; later: number; reasons: Record<string, number> };
  metrics: Record<string, Record<Scenario, Account & Receipt>>;
  checks: { payments: number; settledCents: number };
};

function validWindows(r: CarryReport, key: string) {
  const values = r.nav[key];
  const index = r.nav['000300'];
  const rows = r.windows[key];
  return rows.length === 3 && rows.every((row, i) => {
    const months = [12, 36, 60][i];
    // Exclude the last, incomplete December. The first point is the pre-trade close.
    const n = values.length - 1 - months;
    let positive = 0, beats = 0, goals = 0;
    const nets = [];
    for (let j = 0; j < n; j++) {
      const net = values[j + months] / values[j] - 1;
      const excess = net - (index[j + months] / index[j] - 1);
      positive += Number(net > 0);
      beats += Number(excess > 0);
      goals += Number(excess >= .5);
      nets.push(net);
    }
    const end = r.dates.indexOf(row.end);
    nets.sort((a, b) => a - b);
    return row.months === months && row.count === n && row.positive === positive && row.beats === beats &&
      row.goals === (i === 0 ? goals : null) && near(row.median, nets[Math.floor(n / 2)]) && near(row.worst, nets[0]) &&
      end >= months && end < values.length - 1 && near(row.worst, values[end] / values[end - months] - 1) &&
      row.start > r.dates[end - months] && row.start <= r.dates[end - months + 1];
  });
}

export function validCarry(r: CarryReport, through: string) {
  try {
    const { dates, checks, years } = r;
    const duration = (Date.parse(r.end) - Date.parse(dates[0])) / 86400000;
    const validProfile = (m: Profile) => near(m.annualized, (1 + m.net) ** (365.2425 / duration) - 1) &&
      m.drawdown >= -1 && m.drawdown <= 0 && dates[0] <= m.high && m.high <= m.low && m.low <= r.end &&
      (m.recovery === null || (m.low <= m.recovery && m.recovery <= r.end));
    const rules = groups.RISK_PATH.rules;
    const keys = [...rules, '000300', '510300', '510880'];
    return r.primary === 'RISK_PATH' && r.tested === 'OVERNIGHT' && r.family === 3 &&
      /^[a-f0-9]{64}$/.test(r.digest) && dates[0] === '2013-01-31' && r.start === '2013-02-01' &&
      dates.length === 168 && dates[167] === r.end && r.end === through && r.days === 3375 &&
      dates.every((day, i) => day.slice(0, 7) === new Date(Date.UTC(2013, i)).toISOString().slice(0, 7)) &&
      years.length === 14 && years[0].start === r.start && years[13].end === r.end &&
      checks.accounts === rules.length * Object.keys(cases).length && checks.accountDays === r.days * checks.accounts &&
      checks.fills === checks.priceChecks && checks.fills > 0 && keys.every(k => {
        const nav = r.nav[k];
        const m = rules.includes(k) ? r.metrics[k].base : r.funds[k];
        return nav.length === dates.length && nav[0] === 1 && nav.every(v => Number.isFinite(v) && v > 0) &&
          near(nav[167], 1 + m.net) && validProfile(m) && validWindows(r, k) && years.every((year, i) => {
            const end = i === 13 ? 167 : 11 + i * 12;
            return year.end === dates[end] && near(year.nets[k], nav[end] / nav[i ? end - 12 : 0] - 1);
          });
      }) && rules.every(k => validMetrics(r, k) && (Object.keys(cases) as Scenario[]).every(c => {
        const m = r.metrics[k][c];
        return m.capital === (c === 'smaller' ? 100000 : c === 'larger' ? 1000000 : 250000) && validProfile(m) &&
          m.cash >= 0 && m.receivable >= 0 && m.cash + m.receivable <= m.equity && near(m.equity / m.capital, 1 + m.net) &&
          near((m.equity - m.receivable) / m.capital, 1 + m.withoutReceivable) &&
          m.longGaps >= 0 && m.staleDays >= 0 && m.staleDays <= r.days;
      })) && ['BALANCED', '510300', '510880'].every(k => {
        const t = r.tests[k];
        return t.months === 166 && [t.mean, t.lower, t.upper, t.adjusted].every(Number.isFinite) &&
          t.adjusted >= 0 && t.adjusted <= 1 && t.lower <= t.upper;
      });
  } catch {
    return false;
  }
}

export function validReinvestment(base: CarryReport, r: Reinvested) {
  if (!validCarry(r, base.end)) {
    return false;
  }
  try {
    const scope = r.payments;
    const counts = Object.values(scope.reasons);
    if (scope.events !== 510 || scope.confirmed !== scope.reasons.confirmed || !Number.isInteger(scope.later) ||
        scope.later < 0 || scope.later > scope.confirmed || scope.confirmed <= 0 ||
        counts.some(n => !Number.isInteger(n) || n < 0) || counts.reduce((a, b) => a + b) !== scope.events ||
        r.dates.some((d, i) => d !== base.dates[i]) || r.digest === base.digest ||
        ['000300', '510300', '510880'].some(k => r.nav[k].some((x, i) => !near(x, base.nav[k][i])))) {
      return false;
    }
    let cents = 0, n = 0;
    for (const rule of groups.RISK_PATH.rules) {
      for (const scenario of Object.keys(cases) as Scenario[]) {
        const m = r.metrics[rule][scenario];
        if (![m.credits, m.confirmed, m.changed, m.newEvents].every(x => Number.isInteger(x) && x >= 0) ||
            m.confirmed + m.newEvents > m.credits || m.confirmed > scope.confirmed || m.changed > 167 ||
            !Number.isFinite(m.settled) || m.settled < 0 || (m.settled > 0) !== (m.confirmed > 0)) {
          return false;
        }
        cents += Math.round(m.settled * 100);
        n += m.confirmed;
      }
    }
    return n === r.checks.payments && cents === r.checks.settledCents;
  } catch {
    return false;
  }
}

function validMarks(m: MarkRisk, start: string, end: string) {
  return [m.staleDays, m.longGaps].every(n => Number.isInteger(n) && n >= 0) &&
    [m.drawdown, m.haircutDrawdown, m.zeroDrawdown].every(v => Number.isFinite(v) && v >= -1 && v <= 0) &&
    Number.isFinite(m.peak) && m.peak >= 0 && m.peak <= 1 &&
    (m.peak > 0 ? m.staleDays > 0 && !!m.peakDay && m.peakDay >= start && m.peakDay <= end : m.peakDay === null);
}

export function annualReview(data: CarryReport, rule: string) {
  try {
    const m = data.metrics[rule].base;
    const review = data.review?.rules[rule];
    if (!data.review || !review || !/^[a-f0-9]{64}$/.test(data.review.digest) || !validMarks(review, data.start, data.end) ||
        review.staleDays !== m.staleDays || review.longGaps !== m.longGaps || !near(m.drawdown, review.drawdown) ||
        review.years.length !== data.years.length) {
      return;
    }
    let equity = m.capital, stale = 0, long = 0;
    for (const [i, year] of review.years.entries()) {
      const source = data.years[i];
      if (source.start !== year.start || source.end !== year.end || !validMarks(year, source.start, source.end) ||
          year.opening !== equity || year.closing <= 0 || !near(year.closing / equity - 1, source.nets[rule]) ||
          !Number.isFinite(year.costs) || year.costs < 0 || !(year.exposure >= 0 && year.exposure <= 1) ||
          ![year.gains, year.losses].every((rows, side) => rows.length <= 5 && rows.every(([code, v]) =>
            /^\d{6}$/.test(code) && Number.isFinite(v) && (side ? v < 0 : v > 0)))) {
        return;
      }
      equity = year.closing;
      stale += year.staleDays;
      long += year.longGaps;
    }
    if (equity === m.equity && stale === m.staleDays && long === m.longGaps &&
        near(review.peak, Math.max(...review.years.map(y => y.peak)))) {
      return review;
    }
  } catch {
    return;
  }
}
