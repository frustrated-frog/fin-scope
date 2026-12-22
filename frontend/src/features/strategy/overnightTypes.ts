import type { OpeningReport, SelectionBoard } from './overnightTailSelectionTypes';
import type { PoolAudit, RiskDay } from './overnightPoolTypes';
import type { ShadowStudy, ShadowSummary } from './overnightShadowTypes';
import type { OvernightJointPrediction, OvernightJointState } from './overnightJointTypes';
import type { OvernightCloseDirection, OvernightDirectionOutcome } from './overnightDirectionTypes';

export type OvernightMode = 'TAIL_ENTRY' | 'AFTER_CLOSE_HOLDING';
export type ExitHorizon = 'OPEN' | '10:00' | '14:30' | 'CLOSE';
export type EstimateFamily = 'DAILY_MINUTE' | 'JOINT' | 'LOCAL';
export type HorizonEstimates = Partial<Record<ExitHorizon, Partial<Record<EstimateFamily, number>>>>;
export interface DailyInputs {
  status: string; day?: string; source?: string; origin?: 'REPLAY'; values?: FactorValues;
}
interface RankedName { code: string; name?: string; expected: number; reportId?: string }
export interface SourceStudy {
  poolVersion?: string; universeSize?: number; universeSource?: string; nominatedCount?: number;
  base: string[]; expanded: string[]; poolDay?: string; origin: 'FORWARD' | 'REPLAY' | 'LATE';
  extra: Array<{ instrumentCode: string; instrumentName: string; momentum: number; volatility: number; quoteAt: string; lane?: string; industry?: string }>;
  targets: Record<ExitHorizon, { family?: EstimateFamily; base: RankedName[]; expanded: RankedName[];
    settled?: { base: number; quant: number; changed: boolean } }>;
}
export interface OvernightTarget {
  target: 'OPEN' | '10:00' | '14:30' | 'CLOSE'; status: string; sampleCount: number;
  upProbability?: number; expectedNetReturn?: number; lowerNetReturn?: number | null; upperNetReturn?: number | null;
  probabilitySource?: 'CALIBRATED_MODEL' | 'HISTORICAL_BASELINE' | 'JOINT_MODEL'; selectionReason?: string;
  joint?: OvernightJointPrediction;
  factorForecast?: { status: string; sampleCount: number; minimumDays: number; expectedNetReturn?: number; contributions?: FactorValues };
  modelUpProbability?: number; modelExpectedNetReturn?: number;
  validationCount?: number; brierScore?: number; baselineBrier?: number; directionAccuracy?: number;
  trainingThrough?: string; costBasisReturn?: number;
  minimumSamples?: number; missingSamples?: number; missingValidationSamples?: number;
  rawUpProbability?: number; baselineProbability?: number; trainingCount?: number; calibrationCount?: number;
  calibrationStart?: string; calibrationThrough?: string; calibrationStatus?: string; calibrationReason?: string;
  reliability?: {
    status: string; count: number; from?: string; through?: string;
    brierSkill?: number | null; recentCount?: number; recentBrierSkill?: number | null;
    rawBrier?: number; baselineAccuracy?: number; intervalCoverage?: number; nominalCoverage?: number;
    expectedReturnMae?: number;
  };
}
export interface OvernightReport {
  id?: string; mode: OvernightMode; instrumentCode: string; signalDate: string; cutoff: string;
  status: string; generatedAt: string; dataThrough: string; targetDate?: string;
  referencePrice?: number; costBps: number; costBasis?: number; quantity?: number;
  evidenceKind: 'FORWARD' | 'RETROSPECTIVE'; inputFingerprint: string; modelVersion: string;
  targets: OvernightTarget[]; warnings: string[];
  jointResearch?: { cohort?: string; dailyInputs?: DailyInputs; protocol?: string; status: string; reason: string; symbolCount?: number; trainedAt?: string };
  closeDirection?: OvernightCloseDirection;
  outcome?: { status: string; warnings?: string[]; closeDirection?: OvernightDirectionOutcome;
    targets: Array<{ target: string; actualNetReturn: number; brierScore?: number }> };
}
export interface OvernightPosition {
  instrumentCode: string; instrumentName: string; averageCost: number; quantity: number; openedOn?: string;
}

type FactorValues = Record<'relative_momentum_20' | 'volatility_20' | 'amount_ratio_20', number | null>;
export interface OvernightStockFactors {
  industry?: string | null; values: FactorValues; percentiles: FactorValues;
}
export interface OvernightQuantFactors {
  version: string; origin: 'FORWARD' | 'REPLAY' | 'LATE'; poolDay: string | null; poolSize: number;
  expectedPoolDay: string | null; availableAt: string | null; matchedCount?: number; eligibleCount?: number; scoredCount?: number;
  stocks?: Record<string, OvernightStockFactors>;
  rows?: Array<{ code: string; name: string; baseRank: number | null; quantRank: number | null;
    probability: number | null; score: number | null; factorScore: number | null; factors: OvernightStockFactors | null }>;
}
export interface OvernightQuantEvaluation {
  poolAudit?: PoolAudit; poolAuditError?: string; poolAuditDeferred?: boolean;
  shadow?: {
    forward: ShadowSummary; replay?: ShadowSummary;
    opening?: OpeningReport; openingReplay?: OpeningReport; openingError?: string; openingReplayError?: string;
  };
  shadowError?: string;
  sourceHistory?: Array<{ poolVersion?: string; cutoff: string; target: ExitHorizon; windows: number; paired: number; base: number | null; expanded: number | null }>;
  start: string; end: string; groups: Array<{ origin: 'REPLAY' | 'FORWARD'; cutoff: string; target: string;
    windows: number; paired: number; changed: number; base: number | null; quant: number | null; delta: number | null }>;
}

export interface OvernightAutomationJob {
  key: string; signalDate: string; cutoff: string; mode: OvernightMode; phase: 'DISCOVER' | 'PREDICT';
  status: string; reason?: string; startedAt: string; finishedAt?: string; attempts: number;
  instrumentCode?: string; instrumentName?: string; snapshotAt?: string; scope?: string;
  observedCount?: number; freshCount?: number; displayLimit?: number; evaluationLimit?: number;
  candidates?: Array<{ instrumentCode: string; instrumentName: string; changePct?: number; volumeRatio?: number; selectionLane?: string }>;
  poolRisk?: RiskDay;
  sourceStudy?: SourceStudy;
  shadowStudy?: ShadowStudy; shadowError?: string;
  selectionBoard?: SelectionBoard; selectionError?: string;
  windowDiagnostic?: { previousTickAt?: string; detectedAt?: string; gapSeconds?: number; scanStatus?: string };
  quoteCheck?: { verified: Record<string, unknown>; excluded: Record<string, string>; maxAgeSeconds: number };
  extraResults?: OvernightAutomationJob['results'];
  quantFactors?: OvernightQuantFactors;
  ranking?: { status: string; target: string; opportunityStatus: string; evaluatedCount: number;
    candidates: Array<OvernightJointPrediction & { instrumentCode: string; reportId: string }> };
  results?: Array<{ instrumentCode: string; status: string; reportId?: string; reason?: string;
    projections?: HorizonEstimates; dailyInputs?: DailyInputs; evidenceKind?: string; warnings?: string[]; direction?: OvernightCloseDirection }>;
}
export interface OvernightAutomationState {
  enabled: boolean; candidateLimit: number; serverTime: string; calendarAvailable: boolean; tradingDay: boolean;
  nextTailAt?: string; ledgerReceivedAt?: string; ledgerFresh: boolean; positionCount: number;
  holdingStatus: string; heartbeat?: { lastTickAt: string; error?: string };
  jobs: OvernightAutomationJob[];
  joint?: OvernightJointState;
  history?: {
    quantFactorComparison?: OvernightQuantEvaluation;
    archive?: { recordCount: number; firstGeneratedAt?: string; lastGeneratedAt?: string; signalDays: number; directionCount: number };
    desiredDays: number;
    coverage: Array<{ instrumentCode: string; firstDate: string; lastDate: string; completeDays: number; barCount: number }>;
    jobs: Array<{ key: string; instrumentCode: string; status: string; reason?: string; addedDays?: number; finishedAt?: string }>;
  };
}

export interface CapturePlan {
  enabled: boolean; instrumentCodes: string[]; costBps: number; enabledSince?: string; updatedAt?: string;
}
export interface CaptureState {
  plan: CapturePlan; slots: string[]; serverTime: string; calendarAvailable: boolean;
  runs: Array<{ signalDate: string; cutoff: string; status: string; reason?: string;
    instrumentCodes: string[]; costBps: number;
    results: Array<{ instrumentCode: string; status: string; evidenceKind?: string; reason?: string; warnings?: string[] }> }>;
}
export interface OvernightValidation {
  recordCount: number; scope: string; limitations: string[];
  groups: Array<{ mode: OvernightMode; modelVersion: string; cutoff: string; costBps: number;
    evidenceKind: string; recordCount: number; statuses: Record<string, number>; missingReasons: Record<string, number>;
    targets: Array<{ target: string; count: number; days: number; accuracy: number; brier: number;
      baselineCount: number; pairedBrier: number | null; baselineBrier: number | null;
      meanNetReturn: number; selectedCount: number; selectedNetReturn: number;
      bins: Array<{ lower: number; upper: number; count: number; days: number; predicted: number | null; actual: number | null }> }> }>;
}
