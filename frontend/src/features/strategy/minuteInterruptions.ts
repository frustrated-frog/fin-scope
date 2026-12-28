import {
  time, tradingPeriods, type CheckTiming, type ExecutionReport, type ExecutionStatus, type ExecutionWindow,
} from './minuteExecutionReport';

export function windowCounts(slot: ExecutionWindow, book: number) {
  const due = book ? slot.due.filter(id => id === book) : slot.due;
  const points = book ? slot.points.filter(id => id === book) : slot.points;
  const recorded = due.filter(id => points.includes(id)).length;
  const archived = book ? Number(slot.archived.includes(book)) : slot.archived.length;
  return { due: due.length, points: points.length, recorded, archived };
}

type Range = {
  kind: 'NO_POLL' | 'MISSED' | 'CATCH_UP'; first: string; last: string; slots: number; missing: number;
};

/** A later cumulative checkpoint can include executed windows that lack a separate check. */
export function interruptionRanges(windows: ExecutionWindow[], book: number, timing: Map<string, CheckTiming>) {
  const byTime = new Map(windows.map(slot => [slot.at, slot]));
  const ranges: Range[] = [];
  for (const kind of ['NO_POLL', 'MISSED', 'CATCH_UP'] as const) {
    for (const period of tradingPeriods) {
      let current: Range | undefined;
      for (const at of period) {
        const slot = byTime.get(at);
        if (!slot || (kind === 'NO_POLL' ? slot.polls !== 0 : timing.get(at) !== kind)) {
          current = undefined;
          continue;
        }
        const qty = kind === 'NO_POLL' ? windowCounts(slot, book) : undefined;
        if (qty?.due === 0) {
          current = undefined;
          continue;
        }
        if (!current) {
          current = { kind, first: at, last: at, slots: 0, missing: 0 };
          ranges.push(current);
        }
        current.last = at;
        current.slots++;
        current.missing += qty ? qty.due - qty.recorded : 0;
      }
    }
  }
  return ranges;
}

function localStamp(day: string, value: string) {
  if (typeof value !== 'string' || !value.startsWith(day + 'T')
    || !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?\+08:00$/.test(value)) {
    return NaN;
  }
  return Date.parse(value);
}

function credibleDuration(ms: number, start: number, end: number) {
  // The server allows one second of clock skew. ISO parsing can truncate sub-millisecond precision.
  return Number.isSafeInteger(ms) && ms >= 0 && end > start && ms <= end - start + 1001;
}

function seconds(ms: number) {
  return (ms / 1000).toLocaleString('zh-CN', { useGrouping: false, maximumFractionDigits: 3 }) + ' 秒';
}

export function gapClockNote(state: ExecutionStatus, report: ExecutionReport, slot: ExecutionWindow) {
  const unknown = '缺休眠计时，停顿原因未确认';
  const gap = slot.gap;
  if (!gap?.previous || slot.polls !== 0) {
    return unknown;
  }
  const start = localStamp(report.day, gap.previous);
  if (gap.next) {
    return gap.suspendedMs != null && credibleDuration(gap.suspendedMs, start, localStamp(report.day, gap.next))
      ? '两轮之间实测休眠 ' + seconds(gap.suspendedMs) : unknown;
  }
  const morning = slot.at < '12:00';
  const close = morning ? '11:30' : '15:00';
  const check = state.checks.find(c => c.day === report.day && c.through === close);
  const boundary = report.windows.find(w => w.at === close);
  const clock = check?.closingClock;
  if (!clock || !check || check.origin === 'HISTORY' || report.reconstructed || report.through < close
    || boundary?.polls !== 0 || boundary.gap?.previous !== gap.previous || boundary.gap.next
    || clock.lastPollAt !== gap.previous || (time(gap.previous) < '12:00') !== morning) {
    return unknown;
  }
  const saved = report.through === close && report.closingClock;
  if (saved && (saved.lastPollAt !== clock.lastPollAt || saved.capturedAt !== clock.capturedAt
    || saved.suspendedMs !== clock.suspendedMs)) {
    return unknown;
  }
  const end = localStamp(report.day, clock.capturedAt);
  const deadline = Date.parse(report.day + 'T' + close + ':00+08:00') + 300_000;
  if (!credibleDuration(clock.suspendedMs, start, end) || (time(clock.capturedAt) < '12:00') !== morning
    || !(end >= deadline && end <= Date.parse(check.checkedAt))) {
    return unknown;
  }
  return '从前一轮至 ' + time(clock.capturedAt) + ' 验收采样，实测休眠共 ' + seconds(clock.suspendedMs)
    + '（含休市时段，无法按收线拆分）';
}
