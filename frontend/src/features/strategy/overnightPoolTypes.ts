interface PoolCount {
  count: number; settled: number; up: number; strong: number; weak: number; mean: number | null;
}

interface PoolExample {
  code: string; name: string; reasons: string[]; qualified: boolean; eligible: boolean | null;
  changePct: number; close: number; nextClose: number; return: number; alternate: boolean;
}

interface PoolDay {
  day: string; target: string | null; snapshotAt: string; source: string;
  outside: PoolCount; qualified: PoolCount; selected: PoolCount;
  examples: PoolExample[]; qualifiedExamples: PoolExample[]; missing: Record<string, number>;
}

interface Arm {
  mean: number; upRate: number; strong: number; weak: number;
}

interface MatchedArm {
  mean: number; upRate: number; strongRate: number; weakRate: number;
}

export interface PoolGroup {
  origin: 'FORWARD' | 'REPLAY'; cutoff: string; size: number; start: string; end: string;
  selected: PoolCount; outside: PoolCount; qualified: PoolCount; eligible: PoolCount;
  unknownEligibility: number; reasons: Array<PoolCount & { name: string }>; missing: Record<string, number>;
  matched: { days: number; inside?: MatchedArm; outside?: MatchedArm };
  comparison: { days: number; windows: number; changed: number; better?: number; withoutBest?: number | null;
    base?: Arm; alternate?: Arm };
  days: PoolDay[];
}

export interface PoolAudit {
  version: string; through: string; strongThreshold: number; skipped: Record<string, number>; groups: PoolGroup[];
}
