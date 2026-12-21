import type { SelectionSummary } from './overnightTailSelectionTypes';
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
  groups: PairedGroup[];
}

export interface PairedGroup {
  k: number; windows: number; paired: number;
  original?: number; single?: number; shadow?: number; beatOriginal?: number;
  changedDays?: number; betterDays?: number; withoutBestOriginal?: number | null;
}

interface MarketTape {
  regime: string; breadth: number; mean: number; quotes: number; receivedAt: string;
}

interface EnvironmentRow {
  code: string; reportId: string; lane: string | null;
  industry: { tone: string; peers: number; universe: number; industries: string[]; mean: number; breadth: number } | null;
  original: number; marketUp: number; industryUp: number; calibrated: number;
}

interface EnvironmentStudy {
  market: MarketTape; directionFit: ScanFit; rows: EnvironmentRow[];
  ranking?: EnvironmentRow[]; peerRanking?: EnvironmentRow[];
}

interface EnvironmentBucket {
  name: string; count: number; windows: number; actualUp: number | null; actualUpDays: number;
  original: number | null; shadow: number | null; net: number | null; netDays: number;
  relativeNet: number | null; relativeNetDays: number;
}

type EnvironmentMetrics = DirectionMetrics & {
  originalFalsePositive: number | null; shadowFalsePositive: number | null;
  originalFalsePositiveDays: number; shadowFalsePositiveDays: number;
};

export interface EnvironmentSummary {
  start: string; end: string; windows: number; count: number; covered: number; latest: MarketTape;
  directionFit: ScanFit; rankFit: Partial<ScanFit>; groups: PairedGroup[];
  regimes: EnvironmentBucket[]; industries: EnvironmentBucket[]; lanes: EnvironmentBucket[];
  marketUp?: EnvironmentMetrics; industryUp?: EnvironmentMetrics; calibrated?: EnvironmentMetrics;
}

export interface DistributionRow {
  code: string; reportId: string; direction: number | null;
  expected: number; p10: number; median: number; p90: number; profit: number;
  loss: number; downside: number; score: number; actual?: number | null;
}

export interface DistributionStudy {
  version: string; asOf: string; costBps: number;
  targets: Partial<Record<ExitHorizon, Training & { rows?: DistributionRow[] }>>;
}

interface DistributionErrors {
  mae: number; profitBrier: number; lossBrier: number; coverage: number; pinball: number;
}

interface DistributionArm {
  net: number; profit: number; loss: number; wins: number; withoutBest: number | null;
}

export interface ShadowAccount {
  cutoff: string; capital: number; end: string; windows: number; return: number; drawdown: number;
  fees: number; fills: number; unfilled: number; remaining: number; warnings: number;
}

export interface DistributionGroup {
  cutoff: string; costBps: number; target: ExitHorizon;
  windows: number; days: number; samples: number; predictions: number;
  start: string; end: string; latest: DistributionRow[]; model?: DistributionErrors; prior?: DistributionErrors;
  ranks?: Array<{ k: number; windows: number; paired: number;
    direction?: DistributionArm; expected?: DistributionArm; score?: DistributionArm }>;
  accounts?: Array<ShadowAccount & { method: 'direction' | 'expected' | 'score' }>;
}

interface TimingArm {
  early: number; late: number; overlap: number; wins: number; withoutBest: number | null;
  split?: { early: number; delayed: number; late: number; fromBars: number; revised: number };
}

export interface TimingRank {
  k: number; windows: number; paired: number; splitDays: number; start?: string; end?: string;
  direction?: TimingArm; expected?: TimingArm; score?: TimingArm;
}

export type LossMethod = 'direction' | 'score' | 'distributionSwap' | 'directSwap';
type LossLists = Record<LossMethod, string[]>;

interface LossEstimate {
  code: string; reportId: string; direction: number | null; loss: number; direct: number; lane: string | null;
}

export type LossStudy = Training & (
  { status: 'INSUFFICIENT' | 'ONE_CLASS' } |
  { status: 'READY'; prior: number; rows: LossEstimate[]; lists?: LossLists | null }
);

interface LossRecord extends LossEstimate {
  prior: number; actual: number | null;
}

interface LossBucket {
  kind: 'lane' | 'risk'; name: string; total: number; count: number;
  direct?: number; loss?: number; losses?: number; severe?: number; positive?: number; net?: number;
}

interface LossArm {
  net: number; losses: number; severe: number; positive: number; changed: number; wins: number; replaced: number;
  removedLoss: number; addedLoss: number; removedUp: number; addedUp: number;
  withoutBest: number | null; withoutWorst: number | null;
}

export interface LossDay {
  day: string; lists: LossLists; rows: Record<string, LossRecord>; net: Record<LossMethod, number>;
}

export interface LossComparison {
  windows: number; paired: number; daily: LossDay[]; arms?: Record<LossMethod, LossArm>;
}

export interface LossGroup {
  cutoff: string; start: string; end: string; costBps: number; windows: number; days: number;
  samples: number; predictions: number; actual?: number; brier?: { prior: number; loss: number; direct: number };
  buckets: LossBucket[]; comparison?: LossComparison; latest?: LossRecord[];
  sourcePairs?: Array<{ name: string; baseline: string; windows: number; paired: number;
    net?: number; base?: number; wins?: number; severeGap?: number; withoutBest?: number | null }>;
  accounts?: Array<ShadowAccount & { method: LossMethod }>;
}

export type PoolRegime = 'BROAD_UP' | 'MIXED' | 'BROAD_DOWN';
export type RegimeTarget = 'up' | 'loss';
type RegimeArm = 'long' | 'recent' | 'state';
type RegimeValues = Record<RegimeArm | 'adaptive', number>;

export interface RegimeAudit {
  days: number; samples: number; start: string; end: string; through: string;
  choices: Record<PoolRegime, { days: number; trainingDays: number; selected: RegimeArm;
    weight: number; scores: Record<RegimeArm, number>; fallback?: boolean }>;
  folds: Array<{ start: string; end: string; trainingThrough: string; labelsThrough: string }>;
  holdout: { start: string; end: string; days: number; samples: number; brier: RegimeValues };
}

export interface RegimeStudy {
  createdAt: string; asOf: string; audit: Partial<Record<RegimeTarget, RegimeAudit>>;
  market: { date: string; count: number; regime: PoolRegime; breadth: number } | null;
  rows: Array<{ code: string; reportId: string; missing?: 'FEATURES' | 'CONTEXT';
    up?: RegimeValues; loss?: RegimeValues }>;
}

interface RegimeMetric {
  days: number; samples: number; switched: number; actual?: number; adaptive?: number;
  brier?: RegimeValues & { original: number };
}

export interface RegimeProfile {
  cutoff: string; costBps: number; start: string; end: string; createdAt: string;
  total: number; available: number; verified: number; covered: number; windows: number;
  groups: Array<{ regime: PoolRegime | 'ALL'; up: RegimeMetric; loss: RegimeMetric }>;
  audit: RegimeStudy['audit'];
  top?: { windows: number; days: number; direction?: number; long?: number; adaptive?: number;
    betterDays?: number; withoutBest?: number | null };
}

export interface ShadowStudy {
  selectionError?: string;
  regime?: RegimeStudy; regimeError?: string;
  lossGuard?: LossStudy; lossGuardError?: string;
  distribution?: DistributionStudy; distributionError?: string;
  environment?: EnvironmentStudy; environmentError?: string;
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
  recentHoldings?: Array<{
    day: string; target: string; pending: number; baseline: number; exDate: number; unchecked: number;
    observations: Array<{ probability: number; actualUp: boolean }>;
  }>;
  selection?: SelectionSummary; selectionError?: string;
  regime?: { version: string; profiles: RegimeProfile[] }; regimeError?: string;
  lossGuard?: { version: string; target: '10:00'; groups: LossGroup[] }; lossGuardError?: string;
  distribution?: {
    version: string; groups: DistributionGroup[];
    timing?: Array<{ costBps: number; target: ExitHorizon; ranks: TimingRank[] }>;
  };
  distributionError?: string;
  environmentVersion?: string; environments?: Record<string, EnvironmentSummary>;
  scanPath?: ScanSummary;
  origin: 'FORWARD' | 'REPLAY'; start: string | null; end: string | null; through: string;
  continuationVersion?: string; continuationDirections?: ContinuationMetrics[];
  continuationAudits?: Record<string, ContinuationAudit & { start: string; end: string }>;
  directions: DirectionMetrics[]; stagedDirections?: DirectionMetrics[]; stagedVersion?: string;
  groups: Array<{ cutoff: string; target: ExitHorizon; k: number; method: 'selected' | 'risk' | 'staged' | 'gap' | 'continuation';
    betterDays?: number; worstLeaveOneOut?: number | null;
    windows: number; paired: number; original: number | null; shadow: number | null;
    winRate: number | null; originalWinRate: number | null }>;
  accounts: Array<ShadowAccount & { method: 'base' | 'selected' | 'risk' | 'riskBase' | 'staged' | 'stagedBase' | 'gap' | 'gapBase' | 'continuation' | 'continuationBase'
      | 'scanBase' | 'scanControl' | 'scanPath' | 'envBase' | 'envIndustry' | 'envPool' }>;
}
