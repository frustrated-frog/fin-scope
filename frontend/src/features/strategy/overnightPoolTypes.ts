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

export interface PoolAttribution {
  statusCounts: Record<string, number>;
  limits: Array<{
    k: number; paired: number; wins: number; lift: number | null; withoutBest: number | null;
    stages: Record<'rejected' | 'outside' | 'unscored' | 'lower' | 'top', PoolCount>;
  }>;
}

export interface PoolGroup {
  attribution?: PoolAttribution;
  risk?: RiskSummary;
  origin: 'FORWARD' | 'REPLAY'; cutoff: string; size: number; start: string; end: string;
  selected: PoolCount; outside: PoolCount; qualified: PoolCount; eligible: PoolCount;
  unknownEligibility: number; reasons: Array<PoolCount & { name: string }>; missing: Record<string, number>;
  matched: { days: number; inside?: MatchedArm; outside?: MatchedArm };
  comparison: { days: number; windows: number; changed: number; better?: number; withoutBest?: number | null;
    base?: Arm; alternate?: Arm };
  days: PoolDay[];
}

export interface PoolAudit {
  riskError?: string;
  version: string; through: string; strongThreshold: number; skipped: Record<string, number>; groups: PoolGroup[];
}

interface RiskRow {
  code: string; name: string; up: number; down: number; fixed: boolean;
  base?: number; upOnly?: number; balanced?: number; return: number | null; missing?: string | null;
  signals: { change: number; overheated: boolean; fade: boolean | null; stall: boolean | null;
    drawdown: number | null; volumeRatio: number | null; multiple: number | null; move: number | null };
}

export interface RiskDay {
  adaptive?: AdaptiveDay;
  fusion?: FusionDay;
  day: string; target: string | null; asOf: string; marketAt: string | null;
  trainingDays: number; trainingThrough: string; samples: number; rows: RiskRow[];
}

interface RiskList {
  up: number; down: number; mean: number; changed: number; lostUp: number; addedUp: number;
  avoidedDown: number; addedDown: number;
}

interface FlagRates {
  name: 'overheated' | 'fade' | 'stall'; days: number; positive: number; known: number; unknown: number;
  hit?: { up: number; down: number }; other?: { up: number; down: number };
}

export interface RiskSummary {
  adaptive?: AdaptiveSummary;
  fusion?: FusionSummary;
  version: string; minimumDays: number; minimumNames: number; status: Record<string, number>;
  errors: { days: number; count: number; up: number; down: number; upPrior: number; downPrior: number } | null;
  comparison: { paired: number; windows: number; base?: RiskList; upOnly?: RiskList; balanced?: RiskList;
    withoutBest?: number | null };
  signals: FlagRates[]; days: RiskDay[];
}

export type RiskStage = 'balanced' | 'market' | 'industry' | 'flow';
type Regime = 'BROAD_UP' | 'MIXED' | 'BROAD_DOWN';

interface AdaptiveRow {
  code: string; name: string; fixed: boolean; return: number | null; missing?: string | null;
  peer: { industries: string[]; peers: number; universe: number; mean: number; breadth: number; netInflow?: number } | null;
  estimates: Partial<Record<RiskStage, { rank: number; up: number; down: number }>>;
}

export interface AdaptiveDay {
  regime: Regime; mean: number; breadth: number; quotes: number; marketAt: string;
  previous: string | null; flowAt: string | null; flowReceivedAt: string | null; industries: number;
  stages: RiskStage[]; coverage: Partial<Record<RiskStage, { days: number; count: number }>>;
  rows: AdaptiveRow[];
}

interface AdaptiveGroup {
  regime: Regime | 'ALL'; windows: number; paired: number; importedLater: number; count?: number; evaluated?: number;
  arms: Record<RiskStage, Partial<RiskList> & { upBrier?: number; downBrier?: number; withoutBest?: number | null }>;
}

export interface AdaptiveSummary {
  version: string; incomplete: number; groups: AdaptiveGroup[];
}

export type FusionArm = 'base' | 'equal' | 'weighted' | 'calibrated' | 'guarded';
type FusionEstimate = { up: number; down: number };
interface FusionRow {
  code: string; name: string; fixed: boolean; return: number | null; missing?: string | null;
  base: FusionEstimate; equal: FusionEstimate; weighted: FusionEstimate; calibrated: FusionEstimate;
  ranks: Partial<Record<FusionArm, number>>; models: RiskStage[]; range: number; deviation: number;
  flags: Array<'LIMITED' | 'SPLIT' | 'WIDE' | 'CLOSE'>;
}
export interface FusionDay {
  regime: Regime; weights: Partial<Record<RiskStage, number>>; shifts: FusionEstimate & { middle: number };
  days: number; sameDays: number; samples: number; through: string | null; rows: FusionRow[];
}
interface ConfidenceBucket {
  count: number; up: number; down: number; error: number;
}
export interface FusionGroup {
  scope: Regime | 'ALL' | 'COLD' | 'UPDATED'; windows: number; paired: number; updated: number;
  evaluated: number; count: number; importedLater: number;
  arms: Record<FusionArm, Partial<RiskList> & { upBrier?: number; downBrier?: number;
    upBias?: number; downBias?: number; withoutBest?: number | null }>;
  confidence: { days: number; flagged?: ConfidenceBucket; other?: ConfidenceBucket };
}
export interface FusionSummary {
  version: string; minNames: number; priorDays: number; smallMargin: number; wideRange: number; groups: FusionGroup[];
}
