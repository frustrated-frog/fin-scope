import type { EstimateFamily } from './overnightTypes';

export interface OpeningRow {
  code: string;
  name?: string | null;
  reportId: string;
  expected: number;
  status: 'PENDING' | 'SETTLED' | 'NO_QUOTE' | 'MISSING_EXIT' | 'EX_DATE';
  frozenAt?: string;
  first?: number;
  close?: number;
  probability?: number;
  cohortProbability?: number;
  baseRank?: number;
  cohortRank?: number;
  shapeScore?: number;
  shapeRank?: number;
  resolutionProbability?: number;
  flatHistoryProbability?: number;
  flatHistorySamples?: number;
  flatHistoryFlats?: number;
  flatHistoryReason?: 'SHORT_HISTORY' | 'CEILING' | 'OFF_GRID' | 'NO_CALIBRATION';
  strongProbability?: number;
  dropProbability?: number;
  strongPrior?: number;
  strongAlert?: boolean;
  matchedAlert?: boolean;
  directionRank?: number;
  swingRank?: number;
  strongRank?: number;
  p10?: number;
  p90?: number;
  expectedMove?: number;
  actualMove?: number;
  updatedNet?: number;
  actualNet?: number;
  verified?: boolean;
}

interface OpeningMetrics {
  samples: number;
  quotes: number;
  candidates: number;
  unchecked: number;
  correct?: number;
  called?: number;
  up?: number;
  brier?: number;
  coverage?: number;
  flatMae?: number;
  mae?: number;
  tailMae?: number;
  updatedMae?: number;
}

interface OpeningDirectionScore {
  hits: number;
  missed: number;
  falseAlarms: number;
  strongHits: number;
  correct: number;
  verifiedCorrect: number;
  brier: number | null;
  selected: number;
  settled: number;
  winners: number;
  strong: number;
  drops: number;
}

export interface OpeningDirection {
  version: string;
  quotes: number;
  days: number;
  samples: number;
  verified: number;
  up: number;
  strong: number;
  recovered: number;
  lost: number;
  base: OpeningDirectionScore;
  cohort: OpeningDirectionScore;
}

interface OpeningRankCounts {
  selected: number;
  settled: number;
  up: number;
  verified: number;
  verifiedUp: number;
}

export interface OpeningShapeRanking {
  days: number;
  paired: number;
  quotes: number;
  shape: OpeningRankCounts;
  typical: OpeningRankCounts;
  cohort: OpeningRankCounts;
}

export interface OpeningExtremeScore {
  alerts: number;
  settled: number;
  hits: number;
  missed: number;
  falseAlarms: number;
  nonUp: number;
  drops: number;
  verified: number;
  verifiedHits: number;
}

export interface OpeningExtremes {
  version: string;
  days: number;
  quotes: number;
  samples: number;
  strong: number;
  brier: number | null;
  priorBrier: number | null;
  direction: OpeningExtremeScore;
  trial: OpeningExtremeScore;
  quarter: { direction: OpeningExtremeScore; swing: OpeningExtremeScore; trial: OpeningExtremeScore };
}

interface OpeningPriceScore {
  correct: number;
  samples: number;
  up: number;
  hits: number;
  falseAlarms: number;
  brier: number;
}

type OpeningPriceScores = Partial<Record<
  'probability' | 'moveBlendProbability' | 'ceilingBlendProbability' | 'resolutionProbability' | 'flatHistoryProbability',
  OpeningPriceScore
>>;

export interface OpeningPriceCheck {
  quotes: number;
  samples: number;
  verified: number;
  missing: number;
  invalid: number;
  exDates: number;
  onePrice: number;
  withoutTradeLabel: number;
  directionChanges: number;
  scores: OpeningPriceScores;
  verifiedScores: OpeningPriceScores;
  rows: Array<{ code: string } & (
    | { status: 'NO_MARK' | 'INVALID_MARK' | 'EX_DATE' }
    | { status: 'PRICED'; end: number; up: boolean; onePrice: boolean; directionChanged?: boolean;
        verified: boolean; source: 'EASTMONEY_5M_RAW' | 'SINA_5M_RAW'; frozenAt: string }
  )>;
}

export type OpeningFlatHistoryQuota = { status: 'TIED' | 'INCOMPLETE' } | {
  status: 'READY';
  slots: number;
  added: string[];
  removed: string[];
  baseUp: number;
  trialUp: number;
  baseMissing: number;
  trialMissing: number;
  minGain: number;
  maxGain: number;
};

export interface OpeningGroup extends OpeningMetrics {
  cutoff: string;
  costBps: number;
  days: number;
  gainWithoutBest?: number;
  direction?: OpeningDirection;
  shapeRanking?: OpeningShapeRanking;
  extremes?: OpeningExtremes;
  windows: Array<OpeningMetrics & {
    day: string; signalDate: string; trainingThrough: string; family: EstimateFamily; rows: OpeningRow[];
    rankingClosed?: boolean;
    levelOnly?: boolean;
    priceCheck?: OpeningPriceCheck;
    flatHistoryQuota?: OpeningFlatHistoryQuota;
    directionSelection?: {
      field: 'baseProbability' | 'cohortProbability' | 'activityProbability' | 'typicalProbability'
        | 'balancedProbability' | 'confirmedProbability' | 'fusedProbability' | 'reboundProbability'
        | 'persistenceProbability' | 'gapProbability' | 'flatAdjustedProbability' | 'moveBlendProbability'
        | 'ceilingBlendProbability';
      days: number; samples: number; through: string | null;
    } | null;
  }>;
}

type OpeningCallCount = { correct: number; hits: number; falseAlarms: number; missing: number };

interface OpeningRotationScore {
  version: string;
  days: number;
  quotes: number;
  samples: number;
  slots: number;
  allUp: number;
  allNonUp: number;
  primary: OpeningCallCount & { slots: number };
  activity: OpeningCallCount;
  trial: OpeningCallCount;
  vsActivity: { replaced: number; minCorrectGain: number; maxCorrectGain: number };
  unanimousLists: number;
  tied: number;
}

export interface OpeningRotationRow {
  code: string;
  name?: string | null;
  cutoffs: string[];
  probability: number;
  activityShiftProbability: number;
  rotationSelected: boolean;
  status: Exclude<OpeningRow['status'], 'NO_QUOTE'> | 'CONFLICT';
  verified?: boolean;
  actualMove?: number;
}

export interface OpeningRotation {
  costBps: number;
  comparison: OpeningRotationScore;
  days?: Array<{ day: string; comparison: OpeningRotationScore; rows: OpeningRotationRow[] }>;
}

type LocationCount = OpeningCallCount & { calls: number };

interface OpeningLocationScore {
  version: string;
  days: number;
  samples: number;
  allUp: LocationCount;
  allNonUp: LocationCount;
  primary: LocationCount;
  withoutLocation: LocationCount;
  location: LocationCount & {
    vsPrimary: { minCorrectGain: number; maxCorrectGain: number; directionInterval95?: [number, number] };
  };
}

type OpeningLocationRow = Pick<OpeningRotationRow, 'code' | 'cutoffs' | 'name' | 'status' | 'verified'> & {
  primary: number;
  withoutLocationRise: boolean;
  locationRise: boolean;
  actualMove: number | null;
};

export interface OpeningLocation {
  version: string;
  costBps: number;
  comparison: OpeningLocationScore;
  verified: OpeningLocationScore | null;
  days: Array<{
    day: string;
    frozenAt: string;
    location: { version: string; training: number };
    rows: OpeningLocationRow[];
  }>;
}

export interface OpeningReport {
  origin: 'FORWARD' | 'REPLAY';
  through: string;
  groups: OpeningGroup[];
  activityQuotaByStock?: OpeningRotation[];
  openingLocationByStock?: OpeningLocation[];
  skipped: Array<{ day: string; reason: 'NOT_FROZEN' | 'UNVERIFIED' | 'SHORT' | 'NO_TAIL' }>;
}

export interface SelectionRow {
  code: string;
  reportId: string;
  priorOnly: boolean;
  rank: number;
  returnSignal: number;
  profitSignal: number;
  returnRank: number;
  profitRank: number;
  expected: number;
  profit: number;
  loss: number;
}

export interface SelectionBoard {
  origin: 'FORWARD' | 'REPLAY';
  computedAt: string;
  morningPool?: {
    version: string;
    asOf: string;
    morningId: string;
    rows: Array<{ code: string; reportId: string; probability: number }>;
  };
  morning?: {
    fingerprint?: string;
    trainingDays: number;
    calibrationDays: number;
    trainingThrough?: string;
    calibrationThrough?: string;
    labelsThrough?: string;
    rows: Array<{ code: string; reportId: string; probability: number; p10: number; median: number; p90: number }>;
  };
  calibration?: {
    days: number;
    sourceDays: { JOINT: number; DAILY_MINUTE: number };
    rows: Array<{ code: string; reportId: string; opening: number; increment: number; expected: number }>;
  };
  forecast: {
    version: string;
    asOf: string;
    target: '10:00';
    costBps: number;
    lossThreshold: number;
    returnWeight: number;
    days: number;
    samples: number;
    through: string;
    rows: SelectionRow[];
  };
}

type Arm = 'original' | 'selected';
interface PickStats {
  profit: number;
  net: number;
  loss: number;
}
interface Differences {
  wins: number;
  ties: number;
  withoutBest: number | null;
}
interface Comparison {
  paired: number;
  original?: PickStats;
  selected?: PickStats;
  profit?: Differences;
  net?: Differences;
}
interface SelectionPairs extends Comparison {
  windows: number;
  short: number;
  unverified?: number;
  tied: number;
  pending: number;
  includingTies: Comparison;
}
interface SelectionErrors {
  predicted: number;
  predictedLoss: number;
  profitBrier: number;
  lossBrier: number;
  mae: number;
}
interface MorningReview {
  errors: number;
  windows: number;
  covered: number;
  candidates: number;
  forecasts: number;
  missing: number;
  unchecked: number;
  days: number;
  samples: number;
  correct?: number;
  oldCorrect?: number;
  called?: number;
  up?: number;
  brier?: number;
  baseBrier?: number;
  mae?: number;
  oldMae?: number;
  flatMae?: number;
  totalMae?: number;
  oldTotalMae?: number;
  gainWithoutBest?: number;
  coverage?: number;
  width?: number;
  intervalScore?: number;
  controlScore?: number;
}
export interface SelectionDay {
  calibration?: {
    morning?: MorningReview;
    status: SelectionDay['status'];
    metrics?: Record<Arm, PickStats> | null;
    miss?: { code: string; name: string | null; originalRank: number; original: number; expected: number;
      actual: number; inCalibrated: boolean };
  };
  day: string;
  family?: EstimateFamily;
  shared: number;
  size: number;
  status: 'PAIRED' | 'TIED' | 'OPEN' | 'SHORT' | 'UNVERIFIED';
  lists?: Record<Arm, Record<string, number>>;
  missing?: string[];
  issues?: Record<string, string>;
  uncheckedActions?: string[];
  revisions?: Record<string, { first: number; firstAt: string; latest: number | null; latestAt: string }>;
  picks?: Array<{ code: string; name: string | null; net: number | null; difference: number | null }>;
  metrics?: Record<Arm, PickStats>;
}
export interface RankBenchmark {
  dates: string[];
  windows: number;
  samples: number;
  random?: { low: number; high: number };
  bestOfMany?: {
    observed: number; methods: number; distinct: number;
    exact: boolean; draws: number; atLeast: number; seed: number | null;
  };
  methods: Array<PickStats & { method: string; ic: number | null; icDays: number; tied: number }>;
  unavailable: Array<{ method: string; available: number }>;
}
export interface SelectionGroup {
  calibration?: {
    morning?: MorningReview;
    errors: number;
    days: number;
    samples: number;
    legSamples: number;
    original?: number;
    joint?: number;
    control?: number;
    expected?: number;
    opening?: number;
    increment?: number;
    top: SelectionPairs;
  };
  benchmark?: RankBenchmark;
  commonSources?: RankBenchmark;
  cutoff: string;
  costBps: number;
  segment: 'DEVELOPMENT' | 'HOLDOUT' | 'LATER_REPLAY' | 'FORWARD';
  settledThrough?: string;
  start: string;
  end: string;
  scores: {
    days: number;
    samples: number;
    predictions: number;
    missing?: Record<string, number>;
    actual?: number;
    actualLoss?: number;
    control?: SelectionErrors;
    distribution?: SelectionErrors;
    selected?: SelectionErrors;
  };
  actionReview?: { dates: string[]; top: Comparison; scores: SelectionGroup['scores'] };
  revisionReview?: {
    changed: number;
    changedPicks: number;
    unavailable: number;
    profitFlips: number;
    lossFlips: number;
    maxChange: number;
    first: Comparison;
    latest: Comparison;
  };
  top: SelectionPairs;
  displayed: SelectionPairs;
  other: Array<SelectionPairs & { k: number }>;
  history: SelectionDay[];
  accounts: Array<{ arm: Arm; capital: number; end: string; return: number; drawdown: number; fees: number;
    fills: number; unfilled: number; remaining: number; warnings: number }>;
}
interface MorningCounts {
  called: number;
  correct: number;
  hits: number;
  falseCalls: number;
  brier?: number | null;
}

export interface MorningPoolDay {
  day: string;
  samples: number;
  base: MorningCounts;
  trial: MorningCounts;
  changes: Array<{
    code: string;
    cutoff: string;
    base: number;
    trial: number;
    status: 'PAIRED' | 'MISSING' | 'UNCHECKED' | 'OUTSIDE_ORIGINAL';
    up?: boolean;
  }>;
}

interface MorningPoolStats {
  days: number;
  forecasts: number;
  missing: number;
  unchecked: number;
  outsideOriginal: number;
  samples: number;
  up: number;
  fixed: number;
  broken: number;
  unscoredChanges: number;
  gainWithoutBest?: number;
  base: MorningCounts;
  trial: MorningCounts;
  history: MorningPoolDay[];
}

type MorningPriceScores = Partial<Record<'base' | 'trial', OpeningPriceScore>>;

export type MorningPriceStatus = OpeningPriceCheck['rows'][number]['status']
  | 'NOT_DUE' | 'COLLECTING' | 'NOT_TRACKED' | 'UNKNOWN_SESSION';

export interface MorningPriceCheck extends Omit<OpeningPriceCheck, 'quotes' | 'scores' | 'verifiedScores' | 'rows'> {
  version: string;
  target: '10:00';
  days: number;
  forecasts: number;
  scores: MorningPriceScores;
  verifiedScores: MorningPriceScores;
  collecting?: number;
  rows: Array<OpeningPriceCheck['rows'][number] & {
    day: string;
    targetDay: string;
    cutoff: string;
    base: number;
    trial: number;
    tradeLabel: boolean;
    open?: number;
    collecting?: boolean;
  }>;
}

interface MorningRankScore {
  correct: number;
  hits: number;
  errors: number;
}

interface MorningRankStats {
  days: number;
  samples: number;
  up: number;
  base: MorningRankScore;
  pooled: MorningRankScore;
  ranked: MorningRankScore;
  removedMissing: number;
  addedMissing: number;
  hitLower: number;
  hitUpper: number;
  gainBlockInterval95?: [number, number];
}

export interface MorningRankReview {
  version: string;
  eligible: boolean;
  invalid: number;
  forecasts: number;
  slots: number;
  replaced: number;
  summary: Record<'trade' | 'price' | 'verifiedPrice', MorningRankStats>;
  history: Array<{
    day: string;
    sealedAt: string;
    status: 'SHORT' | 'UNTRAINED' | 'TIED' | 'RANKED';
    modelId: string;
    trainedThrough: string;
    trainingDays: number;
    forecasts: number;
    slots: number;
    changes: Array<{
      code: string;
      cutoff: string;
      base: boolean;
      pooled: boolean;
      ranked: boolean;
      trade: boolean | null;
      price: boolean | null;
      priceStatus?: MorningPriceStatus;
      verifiedPrice: boolean | null;
    }>;
  }>;
}

export interface MorningMarketCounts {
  samples: number;
  baseCorrect: number;
  trialCorrect: number;
  gain: number;
}

interface MorningMarketScore extends MorningMarketCounts {
  days: number;
  up: number;
  hitGain: number;
  falseCallGain: number;
  worst: number;
  brierChange: number;
  gainWithoutBest: number | null;
  gainBlockInterval95: [number, number] | null;
}

interface MorningSourceGroup extends MorningMarketCounts {
  days: number;
  pricedDays: number;
  changedDays: number;
  changedCalls: number;
  unpricedChanges: number;
  pendingChanges?: number;
  hitGain: number;
  falseCallGain: number;
}

export interface MorningMarketReview {
  version: string;
  eligible: boolean;
  invalid: number;
  forecasts: number;
  applied: number;
  missingContext: number;
  limited: number;
  sourceGroups?: Partial<Record<'consistent' | 'mixed', MorningSourceGroup>>;
  summary: Record<'price' | 'vsPool' | 'verifiedPrice' | 'trade', MorningMarketScore | null>;
  history: Array<{
    day: string;
    sealedAt: string;
    status: 'APPLIED' | 'MISSING_CONTEXT' | 'COUNT_LIMIT';
    difference: number;
    breadth: number | null;
    activity: Record<'14:30' | '14:45', number | null>;
    scanSources?: Record<'14:30' | '14:45', string | null>;
    mixedCutoffs?: string[];
    gaps: string[];
    forecasts: number;
    price: MorningMarketCounts;
    changes: Array<{
      code: string;
      cutoff: string;
      base: number;
      market: number;
      price: boolean | null;
      priceStatus?: MorningPriceStatus;
    }>;
  }>;
}

export interface MorningPoolReview extends MorningPoolStats {
  version: string;
  costBps: number;
  errors: number;
  cutoffs: Record<string, MorningPoolStats>;
  priceCheck?: MorningPriceCheck;
  pairwise?: MorningRankReview;
  marketShift?: MorningMarketReview;
}

export interface SelectionSummary {
  morningPoolByStock?: MorningPoolReview[];
  version: string;
  target: '10:00';
  groups: SelectionGroup[];
  holdoutStart: string;
  holdoutEnd: string;
  refreshError?: string;
}
