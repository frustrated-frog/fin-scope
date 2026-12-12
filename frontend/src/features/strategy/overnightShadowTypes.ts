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

interface DirectionMetrics {
  cutoff: string; days: number; count: number; original: number; shadow: number;
  originalHit: number; shadowHit: number; actualUp: number; fallback?: number;
  originalRecall?: number | null; shadowRecall?: number | null; recallDays?: number;
  originalTop?: number | null; shadowTop?: number | null; topDays?: number; topWindows?: number;
}

export interface ShadowStudy {
  staged?: StagedStudy; stagedError?: string;
  origin: 'FORWARD' | 'LATE'; computedAt: string; costBps: number; count: number;
  direction?: Training & { rows?: Array<{ code: string; original: number; calibrated: number }> };
  targets: Partial<Record<ExitHorizon, Training & {
    preferred?: EstimateFamily; pairedDays: number; rows?: ShadowRank[];
  }>>;
}

export interface ShadowSummary {
  origin: 'FORWARD' | 'REPLAY'; start: string | null; end: string | null; through: string;
  directions: DirectionMetrics[]; stagedDirections?: DirectionMetrics[]; stagedVersion?: string;
  groups: Array<{ cutoff: string; target: ExitHorizon; k: number; method: 'selected' | 'risk' | 'staged' | 'gap';
    betterDays?: number; worstLeaveOneOut?: number | null;
    windows: number; paired: number; original: number | null; shadow: number | null;
    winRate: number | null; originalWinRate: number | null }>;
  accounts: Array<{ cutoff: string; capital: number; end: string; method: 'base' | 'selected' | 'risk' | 'riskBase' | 'staged' | 'stagedBase' | 'gap' | 'gapBase';
    windows: number; return: number; drawdown: number; fees: number; fills: number;
    unfilled: number; remaining: number; warnings: number }>;
}
