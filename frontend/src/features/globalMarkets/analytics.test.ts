import { describe, expect, test } from 'vitest';
import {
  computeCorrelationMatrix,
  computeLeaderboard,
  computeMarketRegime,
  computeMovingAverages,
  computeRangePosition,
  computeTelemetry,
  recentLedgerRows
} from './analytics';
import { core, type Snapshot } from './markets';

function makeSnapshot(closes: Record<string, number>, price = 110, reference = 100): Snapshot {
  return {
    series: {
      symbol: 'TEST',
      source: '测试源',
      asOf: '2026-12-20T21:00:00Z',
      price,
      reference,
      closes
    },
    fallback: false,
    retrievedAt: '2026-12-20T21:01:00Z'
  };
}

function sequentialCloses(values: number[], start = '2026-11-01'): Record<string, number> {
  const startMs = Date.parse(start + 'T00:00:00Z');
  const out: Record<string, number> = {};
  values.forEach((v, i) => {
    const day = new Date(startMs + i * 86400000).toISOString().slice(0, 10);
    out[day] = v;
  });
  return out;
}

describe('globalMarkets analytics', () => {
  test('computes telemetry metrics and respects sample thresholds', () => {
    const shortSnap = makeSnapshot(sequentialCloses([100, 105, 102, 110]));
    const shortMetrics = computeTelemetry(shortSnap, core[0], 30);
    expect(shortMetrics.find((m) => m.id === 'r5')?.value).toBeNull();
    expect(shortMetrics.find((m) => m.id === 'vol')?.value).toBeNull();
    expect(shortMetrics.find((m) => m.id === 'amp')?.value).toBeCloseTo(10, 4);
    expect(shortMetrics.find((m) => m.id === 'mdd')?.value).toBeCloseTo(-2.857, 2);

    const vals = Array.from({ length: 25 }, (_, i) => 100 + i * 1.5 + (i % 2 === 0 ? 1 : -1));
    const longSnap = makeSnapshot(sequentialCloses(vals), vals[vals.length - 1], 100);
    const longMetrics = computeTelemetry(longSnap, core[0], 30);
    expect(longMetrics.find((m) => m.id === 'r5')?.value).not.toBeNull();
    expect(longMetrics.find((m) => m.id === 'r20')?.value).not.toBeNull();
    expect(longMetrics.find((m) => m.id === 'r60')?.value).toBeNull();
    expect(longMetrics.find((m) => m.id === 'vol')?.value).toBeGreaterThan(0);
  });

  test('computes range position percentile accurately', () => {
    const snap = makeSnapshot(sequentialCloses([100, 120, 140]), 130, 120);
    const pos = computeRangePosition(snap, 30);
    expect(pos?.low).toBe(100);
    expect(pos?.high).toBe(140);
    expect(pos?.percentile).toBeCloseTo(75, 4);
  });

  test('computes moving averages only on visible days after warmup', () => {
    const closes = sequentialCloses([10, 20, 30, 40, 50, 60]);
    const days = Object.keys(closes).sort().slice(-3);
    const ma = computeMovingAverages(makeSnapshot(closes), days, ['ma5']);
    expect(ma.ma5).toHaveLength(2);
    expect(ma.ma5?.[0].value).toBeCloseTo(30, 4);
    expect(ma.ma5?.[1].value).toBeCloseTo(40, 4);
  });

  test('computes market regime, leaderboard order, and correlation matrix', () => {
    const base = Array.from({ length: 16 }, (_, i) => 100 + i * 2 + (i % 3 === 0 ? 2 : -1));
    const inv = base.map((v, i) => 200 - v + (i % 2 === 0 ? 0.5 : -0.5));
    const quotes: Record<string, Snapshot> = {
      SPX: makeSnapshot(sequentialCloses(base), 130, 125),
      IXIC: makeSnapshot(sequentialCloses(base), 130, 124),
      HSI: makeSnapshot(sequentialCloses(base), 130, 128),
      HSTECH: makeSnapshot(sequentialCloses(base), 130, 129),
      BTC: makeSnapshot(sequentialCloses(base), 130, 120),
      XAU: makeSnapshot(sequentialCloses(inv), 80, 82)
    };
    expect(computeMarketRegime(quotes).tone).toBe('risk-on');
    const board = computeLeaderboard([core[0], core[6]], quotes, 30);
    expect(board[0].asset.id).toBe('SPX');
    const corr = computeCorrelationMatrix([core[0], core[6]], quotes, 30);
    expect(corr.matrix.SPX.XAU.r).toBeLessThan(-0.9);
  });

  test('computes recent ledger rows in reverse chronological order', () => {
    const rows = recentLedgerRows([
      { day: '2026-12-01', open: 100, high: 105, low: 98, close: 102 },
      { day: '2026-12-02', open: 102, high: 108, low: 101, close: 107.1 }
    ], 10);
    expect(rows[0].candle.day).toBe('2026-12-02');
    expect(rows[0].changePct).toBeCloseTo(5, 3);
  });
});
