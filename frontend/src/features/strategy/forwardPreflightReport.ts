import type { ForwardStatus } from './longHorizonReport';

export const states = {
  WAIT_CLOSE: '等待收盘', WAIT_INPUT: '等待入库', ON_TIME: '按时入库', LATE: '超过期限',
  MISSING: '缺少记录', INVALID: '时间或行数异常',
};
type ValueRow = {
  day: string; cutoff: string; state: keyof typeof states; rows: number; fetched: string | null;
};
export type Preflight = {
  version: 'forward-preflight-v1'; registration: string; day: string; checkedAt: string; first: string;
  quotes: { archived: number; cached: string[]; missing: string[]; invalid: string[]; waiting: string[] };
  valuation: ValueRow & { source: 'archive' | 'cache' | null };
  recent: ValueRow[];
};

const close = (day: string) => Date.parse(day + 'T15:00:00+08:00');
const count = (v: number) => Number.isInteger(v) && v >= 0;
const stamp = (s: string) => typeof s === 'string' && s.endsWith('+08:00') && Number.isFinite(Date.parse(s));

function validValue(v: ValueRow, at: number) {
  if (!v || !count(v.rows) || !Number.isFinite(close(v.day)) || !stamp(v.cutoff) ||
      !v.cutoff.endsWith('T09:15:00+08:00') || Date.parse(v.cutoff) <= close(v.day) ||
      (v.fetched !== null && !stamp(v.fetched))) {
    return false;
  }
  if (v.state === 'INVALID') {
    return at >= close(v.day);
  }
  const limit = Date.parse(v.cutoff);
  if (v.fetched === null) {
    const absent = at < close(v.day) ? 'WAIT_CLOSE' : at < limit ? 'WAIT_INPUT' : 'MISSING';
    return v.rows === 0 && v.state === absent;
  }
  const seen = Date.parse(v.fetched);
  return v.rows >= 3500 && seen >= close(v.day) && seen <= at && v.state === (seen < limit ? 'ON_TIME' : 'LATE');
}

export function validPreflight(status: ForwardStatus, p: Preflight) {
  const { upcoming } = status;
  if (!upcoming || p.version !== 'forward-preflight-v1' || p.registration !== status.digest ||
      p.day !== upcoming.day || !stamp(p.checkedAt) || p.first >= p.day || !Number.isFinite(close(p.first)) ||
      p.valuation?.day !== p.day || p.valuation.cutoff !== upcoming.cutoff || !p.quotes ||
      !count(p.quotes.archived) || !Array.isArray(p.recent)) {
    return false;
  }
  const at = Date.parse(p.checkedAt);
  const present = ['ON_TIME', 'LATE', 'INVALID'].includes(p.valuation.state);
  if (at >= Date.parse(upcoming.cutoff) || at < Date.parse(status.registered) || !validValue(p.valuation, at) ||
      (present ? !['archive', 'cache'].includes(p.valuation.source ?? '') : p.valuation.source !== null)) {
    return false;
  }
  const { archived, cached, missing, invalid, waiting } = p.quotes;
  const groups = [cached, missing, invalid, waiting];
  if (!groups.every(Array.isArray)) {
    return false;
  }
  const dates = groups.flat();
  return dates.length + archived === 61 && dates.length === new Set(dates).size &&
    dates.every(d => d >= p.first && d <= p.day && Number.isFinite(close(d)) && (close(d) > at) === waiting.includes(d)) &&
    waiting.includes(p.day) === (at < close(p.day)) && p.recent.length === Math.min(61 - waiting.length, 20) &&
    p.recent.every((v, i) => validValue(v, at) && v.day >= p.first && v.day <= p.day && close(v.day) <= at &&
      (!i || v.day > p.recent[i - 1].day));
}
