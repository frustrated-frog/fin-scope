import type { EstimateFamily, ExitHorizon } from './overnightTypes';

interface Training {
  days: number; samples: number; minimumDays: number; through: string | null;
}

interface ShadowRank {
  code: string; reportId: string; score: number; expected: number;
  lossProbability: number | null; riskScore?: number; referenceEstimate?: number | null;
}

export interface ShadowStudy {
  origin: 'FORWARD' | 'LATE'; computedAt: string; costBps: number; count: number;
  direction?: Training & { rows?: Array<{ code: string; original: number; calibrated: number }> };
  targets: Partial<Record<ExitHorizon, Training & {
    preferred?: EstimateFamily; pairedDays: number; rows?: ShadowRank[];
  }>>;
}

export interface ShadowSummary {
  origin: 'FORWARD' | 'REPLAY'; start: string | null; end: string | null; through: string;
  directions: Array<{ cutoff: string; days: number; count: number; original: number; shadow: number;
    originalHit: number; shadowHit: number; actualUp: number }>;
  groups: Array<{ cutoff: string; target: ExitHorizon; k: number; method: 'selected' | 'risk';
    windows: number; paired: number; original: number | null; shadow: number | null;
    winRate: number | null; originalWinRate: number | null }>;
  accounts: Array<{ cutoff: string; capital: number; end: string; method: 'base' | 'selected' | 'risk' | 'riskBase';
    windows: number; return: number; drawdown: number; fees: number; fills: number;
    unfilled: number; remaining: number; warnings: number }>;
}
