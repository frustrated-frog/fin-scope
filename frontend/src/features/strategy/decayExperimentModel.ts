import type { Blocked, Phase, Stage } from './decayModel';

interface LegReplay {
  original: number;
  revised: number;
  delta: number;
  income: Array<{ day: string; code: string; amount: number }>;
  other: number;
  fills: [number, number];
  fees: [number, number];
  orderDays: string[];
  fillDays: string[];
}

export interface CashReplay {
  createdAt: string;
  base: string;
  end: string;
  capital: number;
  benchmark: number;
  strategy: LegReplay;
  control: LegReplay;
}

type Half = { base: string; end: string; days: number; perUnit: number; mean: number };

export interface Lead {
  stage: Stage;
  before: Half;
  after: Half;
  contributionChange: number;
  unitChange: number;
  excessChange: number;
  hypothesis: string;
  change: string;
  counterexample: string;
  metric: 'NET';
  falsifier: string;
}

type Result = Blocked | { netGap: number; met: boolean };
type Leg = { fees: number; fills: number; drawdown: number };
type Historical = Leg & { net: number };
type Simulated = Leg & { pnl: number };

export interface TrialInterval {
  start: string;
  end: string;
  benchmark: number;
  strategy: Historical;
  control: Historical;
  hits: number;
  hitDays: number;
  checked: number;
  missing: number;
  targetDays: number;
  fillDays: number;
  test: Result;
}

type Gap = { openings: number; unresolved: number; examples: Array<{ day: string; code: string }> };

interface Window {
  started: string;
  base: string;
  end?: string;
  days: number;
  window: number;
  test?: Result;
  checks?: Pick<TrialInterval, 'hits' | 'hitDays' | 'checked' | 'missing' | 'targetDays'>;
  total?: { strategy: Simulated; control: Simulated; fillDays: number; benchmark: number };
}

export interface Experiment {
  parent: number;
  candidate: string;
  frozenAt: string;
  fingerprint: string;
  through: string;
  capital: number;
  window: number;
  criterion: string;
  metric: 'NET';
  diagnosis: Lead;
  reason?: string;
  verifiedAt?: string;
  attempts?: number;
  phases?: Partial<Record<Phase, TrialInterval | Blocked>>;
  gaps?: Partial<Record<Phase, Gap>>;
  reranked?: number;
  eligible?: boolean;
  reasons?: string[];
  job?: number;
  versions?: [number, number];
  forward?: Window | Blocked;
}

function matchesResult(test: Result, gap: number, hits: number, fillDays: number) {
  if ('reason' in test) {
    return Boolean(test.reason);
  }
  return hits > 0 && fillDays > 0 && Math.abs(gap - test.netGap) < .005 && test.met === (test.netGap > 0);
}

function validWindow(live: Window, trial: Experiment, asOf: string) {
  const { started, base, days, end, total, checks, test } = live;
  if (!(started >= trial.frozenAt && started <= asOf && base > trial.through && base >= started.slice(0, 10)) ||
      live.window !== trial.window || !Number.isInteger(days) || days < 0 || days > trial.window) {
    return false;
  }
  if (days === 0) {
    return !test && !total && !checks && (!end || (end === base && end <= asOf.slice(0, 10)));
  }
  if (!end || end <= base || end > asOf.slice(0, 10) || !total?.strategy || !total.control || !checks ||
      !Number.isFinite(total.strategy.pnl) || !Number.isFinite(total.control.pnl) ||
      checks.hitDays > days || checks.hits > checks.checked || total.fillDays > days || checks.targetDays > days) {
    return false;
  }
  if (days < trial.window) {
    return !test;
  }
  return !!test && ('reason' in test || (total.strategy.fills > 0 && total.control.fills > 0 && checks.hitDays > 0 &&
    checks.targetDays > 0)) && matchesResult(test, total.strategy.pnl - total.control.pnl, checks.hits, total.fillDays);
}

export function validTrial(trial: Experiment, job: number, asOf: string) {
  if ((trial.parent !== job && trial.job !== job) || trial.metric !== 'NET' || !trial.diagnosis ||
      !(trial.capital > 0 && trial.window === 20 && trial.frozenAt <= asOf && trial.through < trial.frozenAt.slice(0, 10))) {
    return false;
  }
  const { versions, forward, phases } = trial;
  if (trial.job && (!trial.eligible || trial.job === trial.parent || !versions || versions.length !== 2 ||
      versions[0] === versions[1] || !forward || !phases?.development || !phases.holdout ||
      'reason' in phases.development || 'reason' in phases.holdout)) {
    return false;
  }
  if ((!trial.job && (versions || forward)) || (forward && !('reason' in forward) && !validWindow(forward, trial, asOf))) {
    return false;
  }
  return Object.values(phases ?? {}).every(item => item && ('reason' in item || (
    item.start < item.end && item.end <= trial.through && item.strategy && item.control && item.test &&
    matchesResult(item.test, item.strategy.net - item.control.net, item.hits, item.fillDays)
  )));
}
