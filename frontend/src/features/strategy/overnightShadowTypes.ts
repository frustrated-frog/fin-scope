import type { EstimateFamily, ExitHorizon } from './overnightTypes';

interface Training {
  days: number; samples: number; minimumDays: number; through: string | null;
}

interface ShadowRank {
  code: string; reportId: string; score: number; expected: number;
  lossProbability: number | null; riskScore?: number; referenceEstimate?: number | null;
}

interface StagedStudy {
  version: string; marketCount: number; marketThrough?: string | null;
  direction: Training & { rows?: Array<{ code: string; reportId: string; calibrated: number; fallback?: boolean; sources: string[] }> };
  targets: Partial<Record<ExitHorizon, Training & {
    rows?: Array<{ code: string; reportId: string; opening: number; increment: number; expected: number }>;
  }>>;
}

interface ContinuationRow {
  code: string; reportId: string; calibrated: number; watch: boolean; supplement?: boolean;
  fallback: boolean; drawdown?: number; last15?: number; relativeAmount?: number;
}

interface ContinuationAudit {
  trainingDays: number; samples: number; calibrationDays: number; threshold: number; rankSamples: number;
  labelsThrough: string; createdAt: string;
  holdout: {
    start: string; end: string; days: number; samples: number; threshold: number; brier: number;
    upRate: number; precision: number | null; recall: number | null; falsePositive: number | null;
    rankDays?: number; topExcess?: number;
  };
}

interface ContinuationStudy extends ContinuationAudit {
  direction: { rows: ContinuationRow[] }; ranking?: ContinuationRow[];
}

interface DirectionMetrics {
  cutoff: string; days: number; count: number; original: number; shadow: number;
  originalHit: number; shadowHit: number; actualUp: number; fallback?: number;
  originalRecall?: number | null; shadowRecall?: number | null; recallDays?: number;
  originalTop?: number | null; shadowTop?: number | null; topDays?: number; topWindows?: number;
}

type ContinuationMetrics = DirectionMetrics & {
  added: number; addedUp: number;
} & Record<`${'original' | 'fixed' | 'shadow'}${'Precision' | 'Recall' | 'FalsePositive' | 'CallRate'}`, number | null>
  & Record<`${'original' | 'fixed' | 'shadow'}PrecisionDays`, number>;

interface ScanRow {
  code: string; reportId: string; original: number; calibrated: number; fallback: boolean; reason?: string;
  sameSource?: { move: number; turnoverShare: number; start: string; end: string };
  path?: { move: number; lastMove: number; turnoverRatio: number; vsEarlierHigh: number;
    sources: string[]; observed: string[] };
}

interface ScanFit {
  days: number; samples: number; through: string;
}

interface ScanStudy {
  scanPath: { direction: { rows: ScanRow[] }; ranking: ScanRow[] };
  scanControl: { direction: { rows: ScanRow[] }; ranking: ScanRow[] };
  directionFit: ScanFit; rankFit: ScanFit;
}

export interface ScanSummary {
  version: string; windows: number; start?: string; end?: string;
  count?: number; verified?: number; mixedSources?: number; sameSourceCount?: number; reasons?: Record<string, number>;
  directionFit?: ScanFit; rankFit?: ScanFit; dropped?: number; droppedUp?: number;
  scanPath?: ContinuationMetrics; scanControl?: ContinuationMetrics;
  groups: Array<{ k: number; windows: number; paired: number;
    original?: number; single?: number; shadow?: number; beatOriginal?: number;
    changedDays?: number; betterDays?: number; withoutBestOriginal?: number | null }>;
}

export interface ShadowStudy {
  scanPath?: ScanStudy; scanPathError?: string;
  continuation?: ContinuationStudy; continuationError?: string;
  staged?: StagedStudy; stagedError?: string;
  origin: 'FORWARD' | 'LATE'; computedAt: string; costBps: number; count: number;
  direction?: Training & { rows?: Array<{ code: string; original: number; calibrated: number }> };
  targets: Partial<Record<ExitHorizon, Training & {
    preferred?: EstimateFamily; pairedDays: number; rows?: ShadowRank[];
  }>>;
}

export interface ShadowSummary {
  scanPath?: ScanSummary;
  origin: 'FORWARD' | 'REPLAY'; start: string | null; end: string | null; through: string;
  continuationVersion?: string; continuationDirections?: ContinuationMetrics[];
  continuationAudits?: Record<string, ContinuationAudit & { start: string; end: string }>;
  directions: DirectionMetrics[]; stagedDirections?: DirectionMetrics[]; stagedVersion?: string;
  groups: Array<{ cutoff: string; target: ExitHorizon; k: number; method: 'selected' | 'risk' | 'staged' | 'gap' | 'continuation';
    betterDays?: number; worstLeaveOneOut?: number | null;
    windows: number; paired: number; original: number | null; shadow: number | null;
    winRate: number | null; originalWinRate: number | null }>;
  accounts: Array<{ cutoff: string; capital: number; end: string; method: 'base' | 'selected' | 'risk' | 'riskBase' | 'staged' | 'stagedBase' | 'gap' | 'gapBase' | 'continuation' | 'continuationBase'
      | 'scanBase' | 'scanControl' | 'scanPath';
    windows: number; return: number; drawdown: number; fees: number; fills: number;
    unfilled: number; remaining: number; warnings: number }>;
}
