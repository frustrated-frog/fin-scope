import { useEffect, useState } from 'react';
import { readAlphaReport } from './alphaReportRead';
import type { DayCheck, SharedFull } from './MinuteAcceptance';
import type { DeadlineAudit } from './MinuteDeadlines';
import type { Signal } from './MinuteLedger';
import type { OrderReport } from './minuteOrderTrace';
import type { SourceAudit } from './MinuteSources';

type Result = DayCheck['result'];
type Session = Result | 'HISTORY' | 'RUNNING' | 'CHECK_GAP' | 'COVERAGE_GAP';
type Origin = 'HISTORY' | 'CATCH_UP' | 'ON_TIME';
type ClosingClock = { lastPollAt: string; capturedAt: string; suspendedMs: number };
type Check = {
  closingClock?: ClosingClock;
  day: string; through: string; checkedAt: string; firstCheckedAt: string; origin: Origin; result: Result;
  accounts: number; due: number; missing: number; points: number; cached: number; partial: number; archived: number;
  late: number; expired: number; polls: number; reconciled: number; firstIssue: string | null;
};
export type AuditDay = Check & { checks: number; expected: number; onTime: number; session?: Session };
export type CheckTiming = Origin | 'MISSED';
export type ExecutionWindow = {
  at: string; due: number[]; points: number[]; archived: number[]; polls: number; tracked: number; reconciled: number;
  sharedFull: SharedFull | null; best: { current: number; requested: number } | null; blocked: number | null;
  gap?: { previous?: string; next?: string; suspendedMs?: number };
};
export type Finding = {
  at: string | null; code: string; ids: number[]; incomplete: boolean;
  checkGap?: string;
  reason?: string | null; count?: number; symbols?: string[]; firstFullAt?: string | null;
  finishedAt?: string | null; recovered?: boolean; early?: boolean;
};
type Period = {
  period: 'AM' | 'PM'; slots: number; polled: number; full: number; verifiedFull: number;
  polls: number; measured: number; requested: number; received: number; current: number;
};
type Summary = Omit<DayCheck['accounts'][number], 'id' | 'pending'> & { expected: number; standby: number };
type Recovery = {
  nextAt?: string | null; unreadablePoints?: number;
  priorOrders?: (Omit<Signal, 'action'> & { code: string })[];
};
export type ExecutionReport = {
  closingClock?: ClosingClock;
  day: string; through: string; closed: boolean; result: Result; session?: Session; totals: Summary;
  orders?: OrderReport; reconstructed?: boolean;
  accounts: (Summary & { python: boolean; id: number })[];
  polls: { runs: number; complete: number; failed: number; unfinished: number; tracked: number;
    reconciled: number; outsideWindow: number; orphaned: number };
  feed: SourceAudit['feed']; windows: ExecutionWindow[]; coverage: Period[]; findings: Finding[];
  deadlines: Omit<DeadlineAudit, 'rows'> & { lateSignals: number; errors: number; unverifiedSignalRows: number;
    rows: (DeadlineAudit['rows'][number] & Recovery)[] };
};
export type ExecutionStatus = {
  asOf: string; activatedAt: string | null;
  status: 'NOT_STARTED' | 'CURRENT' | 'DUE' | 'OVERDUE' | 'NO_CALENDAR' | 'FAILED' | 'UNREADABLE';
  failure: { day: string; through: string; at: string; type: string } | null;
  expected: { day: string; through: string; dueAt: string } | null; nextAt: string | null;
  recent: AuditDay[]; pastDays?: string[]; checks: Check[]; report: ExecutionReport | null;
};

export const verdict = {
  REVIEW: '需复核', INCOMPLETE: '证据不全', VERIFIED: '执行通过', PENDING: '截至当前正常', NO_SAMPLE: '无到期样本',
};
const sessions = {
  ...verdict, HISTORY: '仅历史复核', RUNNING: '盘中未结束', VERIFIED: '全天通过',
  CHECK_GAP: '缺按时检查', COVERAGE_GAP: '未覆盖全天',
};
export function sessionText(result?: Session) {
  return result ? sessions[result] : '待核对';
}
export const origins = { ON_TIME: '按时验收', CATCH_UP: '补验', HISTORY: '历史复核' };
export const timingText = { ...origins, MISSED: '缺单独检查记录' };
export const count = (n: number) => n.toLocaleString('zh-CN');
export const time = (iso: string) => iso.slice(11, 19);
export const stamp = (iso: string) => iso.slice(5, 19).replace('T', ' ');
export const ratio = (a: number, b: number) => count(a) + ' / ' + count(b);

export const tradingPeriods = [9 * 60 + 35, 13 * 60 + 5].map(start =>
  Array.from({ length: 24 }, (_, i) => {
    const minutes = start + i * 5;
    return String(Math.floor(minutes / 60)).padStart(2, '0') + ':' + String(minutes % 60).padStart(2, '0');
  }));

/** Use the cumulative windows as the denominator, including missed checks but excluding future closes. */
export function checkTimeline(state: ExecutionStatus, report: ExecutionReport) {
  const byClose = new Map(state.checks.map(c => [c.through, c]));
  const history = state.checks.find(c => c.origin === 'HISTORY')?.through ?? '';
  const activated = state.activatedAt ? Date.parse(state.activatedAt) : Number.NEGATIVE_INFINITY;
  const timing = new Map<string, CheckTiming>();
  const gaps: Finding[] = [];
  for (const { at } of report.windows) {
    const check = byClose.get(at);
    const due = Date.parse(report.day + 'T' + at + ':00+08:00') + 300_000;
    const beforeStart = report.reconstructed || at <= history || due <= activated;
    const origin = check?.origin ?? (beforeStart ? 'HISTORY' : 'MISSED');
    timing.set(at, origin);
    if (origin === 'MISSED' || origin === 'CATCH_UP') {
      gaps.push({ at, ids: [], incomplete: false, code: origin,
        checkGap: check ? '首次补验 ' + stamp(check.firstCheckedAt) : '已纳入后续累计报告' });
    }
  }
  return { timing, gaps };
}

export function dayLabel(day: AuditDay) {
  return day.result === 'VERIFIED' && day.session ? sessionText(day.session) : verdict[day.result];
}

export function sourceLink(day: string, at?: string) {
  const params = new URLSearchParams({ agentView: 'strategy', quantTab: 'alphaResearch', minuteDay: day });
  if (at) {
    params.set('minuteAt', at);
  }
  return '?' + params.toString() + '#minute-sources';
}

function delay(report: ExecutionStatus) {
  if (report.status !== 'CURRENT' || (report.report?.polls.unfinished && report.report.day === report.expected?.day)) {
    return 15_000;
  }
  if (!report.nextAt) {
    return 300_000;
  }
  const wait = Date.parse(report.nextAt) - Date.parse(report.asOf);
  return Math.min(300_000, Math.max(5000, wait + 4000));
}

function validReport(state: ExecutionStatus, day: string, through: string): boolean {
  if (!Array.isArray(state?.recent) || !Array.isArray(state.checks)
    || (state.pastDays !== undefined && !Array.isArray(state.pastDays))) {
    return false;
  }
  const data = state.report;
  if (!data) {
    return true;
  }
  if (!data.windows?.length || (day && data.day !== day)) {
    return false;
  }
  if (through) {
    const last = state.checks[state.checks.length - 1];
    const closes = tradingPeriods.flat();
    return !!day && !data.reconstructed && data.through === through && last?.through === through
      && last.day === day && data.windows.length === closes.indexOf(through) + 1
      && data.windows.every((w, i) => w.at === closes[i])
      && state.checks.every(c => c.day === day && c.through <= through);
  }
  if (data.reconstructed) {
    const closes = tradingPeriods.flat();
    return !!day && !!state.pastDays?.includes(day) && data.closed && data.through === '15:00'
      && data.windows.length === closes.length && closes.every((at, index) => data.windows[index]?.at === at)
      && data.session === 'HISTORY' && !state.checks.length && !state.recent.some(d => d.day === day)
      && !!state.activatedAt && Date.parse(day + 'T15:05:00+08:00') < Date.parse(state.activatedAt);
  }
  return state.checks.length > 0;
}

export function useMinuteExecution(day: string, through = '') {
  const key = day + '@' + through;
  const [state, setState] = useState<{ key: string; report?: ExecutionStatus; failed?: boolean }>();
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let timer: number | undefined;
    let active: AbortController | undefined;
    function failure() {
      setState(previous => ({ key, report: previous?.key === key ? previous.report : undefined, failed: true }));
      timer = window.setTimeout(update, 30_000);
    }
    function update() {
      window.clearTimeout(timer);
      active?.abort();
      if (document.hidden) {
        return;
      }
      const ctrl = new AbortController();
      active = ctrl;
      timer = window.setTimeout(() => {
        ctrl.abort();
        failure();
      }, 20_000);
      const query = { mode: 'minuteExecution', date: day || undefined, checkThrough: through || undefined } as const;
      readAlphaReport<ExecutionStatus>(query, ctrl.signal).then(report => {
        if (ctrl.signal.aborted) {
          return;
        }
        if (!validReport(report, day, through)) {
          throw new Error('验收报告不完整');
        }
        window.clearTimeout(timer);
        setState({ key, report });
        timer = window.setTimeout(update, delay(report));
      }).catch(() => {
        if (!ctrl.signal.aborted) {
          window.clearTimeout(timer);
          failure();
        }
      });
    }
    update();
    document.addEventListener('visibilitychange', update);
    return () => {
      active?.abort();
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', update);
    };
  }, [day, through, key, tick]);
  return { ...(state?.key === key ? state : {}), refresh: () => setTick(current => current + 1) };
}
