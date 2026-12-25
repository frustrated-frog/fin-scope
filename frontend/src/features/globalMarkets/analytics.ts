import type { CandlePoint, Instrument, Snapshot } from './markets';

export type MaKey = 'ma5' | 'ma20' | 'ma60';

export type MaPoint = { day: string; value: number };

export type HorizonMetric = {
  id: string;
  label: string;
  value: number | null;
  unit: '%' | 'pp';
  note: string;
  tone?: 'up' | 'down' | 'neutral';
};

export type RangePosition = {
  low: number;
  high: number;
  lowDay: string;
  highDay: string;
  percentile: number;
  sampleCount: number;
};

export type MarketRegime = {
  label: '偏风险偏好' | '偏防御避险' | '跨资产分化' | '数据读取中';
  tone: 'risk-on' | 'risk-off' | 'mixed' | 'loading';
  summary: string;
  positiveCount: number;
  totalCount: number;
};

export type LeaderboardRow = {
  asset: Instrument;
  returnPct: number;
  startDay: string;
  endDay: string;
  sampleCount: number;
  latestPrice: number;
};

export type CorrelationCell = {
  rowId: string;
  colId: string;
  r: number | null;
  sampleCount: number;
};

export const MA_CONFIG: Record<MaKey, { period: number; label: string; color: string }> = {
  ma5: { period: 5, label: 'MA5', color: '#f5b84c' },
  ma20: { period: 20, label: 'MA20', color: '#6ec1f8' },
  ma60: { period: 60, label: 'MA60', color: '#c696ea' }
};

function sortedEntries(closes?: Record<string, number>): [string, number][] {
  if (!closes) {
    return [];
  }
  return Object.entries(closes)
    .filter(([, v]) => Number.isFinite(v) && v > 0)
    .sort(([a], [b]) => a.localeCompare(b));
}

function windowEntries(snapshot: Snapshot | undefined, days: number): [string, number][] {
  const entries = sortedEntries(snapshot?.series?.closes);
  if (!entries.length) {
    return [];
  }
  const last = Date.parse(entries[entries.length - 1][0]);
  if (!Number.isFinite(last)) {
    return [];
  }
  const from = new Date(last - (days - 1) * 86400000).toISOString().slice(0, 10);
  return entries.filter(([day]) => day >= from);
}

/**
 * Simple return between the latest close (or live price if present) and N trading observations ago.
 */
function nDayReturn(entries: [string, number][], lookback: number): number | null {
  if (entries.length <= lookback) {
    return null;
  }
  const end = entries[entries.length - 1][1];
  const start = entries[entries.length - 1 - lookback][1];
  if (!Number.isFinite(start) || start <= 0 || !Number.isFinite(end)) {
    return null;
  }
  return ((end / start) - 1) * 100;
}

export function computeRangePosition(snapshot: Snapshot | undefined, lookbackDays = 250): RangePosition | null {
  const entries = windowEntries(snapshot, lookbackDays);
  const current = snapshot?.series?.price;
  if (entries.length < 2 || current === undefined || !Number.isFinite(current)) {
    return null;
  }
  let low = entries[0][1];
  let lowDay = entries[0][0];
  let high = entries[0][1];
  let highDay = entries[0][0];
  for (const [day, val] of entries) {
    if (val < low) {
      low = val;
      lowDay = day;
    }
    if (val > high) {
      high = val;
      highDay = day;
    }
  }
  const span = high - low;
  const percentile = span > 0 ? Math.max(0, Math.min(100, ((current - low) / span) * 100)) : 50;
  return {
    low,
    high,
    lowDay,
    highDay,
    percentile,
    sampleCount: entries.length
  };
}

export function computeTelemetry(
  snapshot: Snapshot | undefined,
  asset: Instrument,
  days: number
): HorizonMetric[] {
  const all = sortedEntries(snapshot?.series?.closes);
  const scoped = windowEntries(snapshot, days);

  const r5 = nDayReturn(all, 5);
  const r20 = nDayReturn(all, 20);
  const r60 = nDayReturn(all, 60);

  let amplitude: number | null = null;
  let maxDrawdown: number | null = null;
  if (scoped.length >= 2) {
    let low = scoped[0][1];
    let high = scoped[0][1];
    let peak = scoped[0][1];
    let worst = 0;
    for (const [, val] of scoped) {
      if (val < low) {
        low = val;
      }
      if (val > high) {
        high = val;
      }
      if (val > peak) {
        peak = val;
      }
      const dd = peak > 0 ? ((val / peak) - 1) * 100 : 0;
      if (dd < worst) {
        worst = dd;
      }
    }
    amplitude = low > 0 ? ((high - low) / low) * 100 : null;
    maxDrawdown = worst;
  }

  // Annualized volatility over the most recent 20 daily returns (requires >= 15 return observations)
  const volSample = all.slice(-21);
  const annualFactor = asset.group === '加密货币' ? 365 : 252;
  let volatility: number | null = null;
  if (volSample.length >= 16) {
    const returns: number[] = [];
    for (let i = 1; i < volSample.length; i++) {
      const prev = volSample[i - 1][1];
      const curr = volSample[i][1];
      if (prev > 0 && curr > 0) {
        returns.push(Math.log(curr / prev));
      }
    }
    if (returns.length >= 15) {
      const mean = returns.reduce((sum, r) => sum + r, 0) / returns.length;
      const variance = returns.reduce((sum, r) => sum + (r - mean) ** 2, 0) / (returns.length - 1);
      volatility = Math.sqrt(variance * annualFactor) * 100;
    }
  }

  const toneFor = (v: number | null): 'up' | 'down' | 'neutral' => {
    if (v === null || v === 0) {
      return 'neutral';
    }
    return v > 0 ? 'up' : 'down';
  };

  return [
    { id: 'r5', label: '近 5 期涨跌', value: r5, unit: '%', note: r5 === null ? '样本不足 6 期' : '日收盘序列', tone: toneFor(r5) },
    { id: 'r20', label: '近 20 期涨跌', value: r20, unit: '%', note: r20 === null ? '样本不足 21 期' : '日收盘序列', tone: toneFor(r20) },
    { id: 'r60', label: '近 60 期涨跌', value: r60, unit: '%', note: r60 === null ? '样本不足 61 期' : '日收盘序列', tone: toneFor(r60) },
    { id: 'amp', label: `${days} 天区间振幅`, value: amplitude, unit: '%', note: scoped.length < 2 ? '样本不足 2 期' : `${scoped.length} 期高低差`, tone: 'neutral' },
    { id: 'mdd', label: `${days} 天最大回撤`, value: maxDrawdown, unit: '%', note: scoped.length < 2 ? '样本不足 2 期' : '基于日收盘', tone: maxDrawdown !== null && maxDrawdown < 0 ? 'down' : 'neutral' },
    {
      id: 'vol',
      label: '年化波动率',
      value: volatility,
      unit: '%',
      note: volatility === null ? '需 ≥16 期收盘' : `近 20 日 · √${annualFactor}`,
      tone: 'neutral'
    }
  ];
}

/**
 * Computes simple moving average series over the full closes history, then slices to match visible candle days.
 */
export function computeMovingAverages(
  snapshot: Snapshot | undefined,
  visibleDays: string[],
  active: MaKey[]
): Partial<Record<MaKey, MaPoint[]>> {
  const result: Partial<Record<MaKey, MaPoint[]>> = {};
  if (!snapshot || !visibleDays.length || !active.length) {
    return result;
  }
  const all = sortedEntries(snapshot.series.closes);
  if (!all.length) {
    return result;
  }
  const visibleSet = new Set(visibleDays);
  for (const key of active) {
    const period = MA_CONFIG[key].period;
    const points: MaPoint[] = [];
    let rollingSum = 0;
    for (let i = 0; i < all.length; i++) {
      rollingSum += all[i][1];
      if (i >= period) {
        rollingSum -= all[i - period][1];
      }
      if (i >= period - 1 && visibleSet.has(all[i][0])) {
        points.push({ day: all[i][0], value: rollingSum / period });
      }
    }
    if (points.length) {
      result[key] = points;
    }
  }
  return result;
}

export function computeMarketRegime(quotes: Record<string, Snapshot>): MarketRegime {
  const anchors = ['SPX', 'IXIC', 'HSI', 'HSTECH', 'BTC', 'XAU'];
  const changes: Record<string, number> = {};
  for (const id of anchors) {
    const s = quotes[id]?.series;
    if (s && s.reference > 0 && Number.isFinite(s.price)) {
      changes[id] = ((s.price / s.reference) - 1) * 100;
    }
  }
  const riskIds = ['SPX', 'IXIC', 'HSI', 'HSTECH', 'BTC'].filter((id) => id in changes);
  const totalCount = riskIds.length;
  if (!totalCount) {
    return {
      label: '数据读取中',
      tone: 'loading',
      summary: '等待核心基准报价同步',
      positiveCount: 0,
      totalCount: 0
    };
  }
  const positiveCount = riskIds.filter((id) => changes[id] > 0).length;
  const goldUp = (changes.XAU ?? 0) > 0.25;
  if (positiveCount >= Math.ceil(totalCount * 0.75)) {
    return {
      label: '偏风险偏好',
      tone: 'risk-on',
      summary: `核心风险资产 ${positiveCount}/${totalCount} 上行`,
      positiveCount,
      totalCount
    };
  }
  if (positiveCount <= Math.floor(totalCount * 0.25) && (goldUp || positiveCount === 0)) {
    return {
      label: '偏防御避险',
      tone: 'risk-off',
      summary: goldUp ? `风险资产多数回调，现货黄金走强` : `核心风险资产 ${positiveCount}/${totalCount} 上行`,
      positiveCount,
      totalCount
    };
  }
  return {
    label: '跨资产分化',
    tone: 'mixed',
    summary: `核心风险资产 ${positiveCount}/${totalCount} 上行 · 强弱分化`,
    positiveCount,
    totalCount
  };
}

export function computeLeaderboard(
  assets: Instrument[],
  quotes: Record<string, Snapshot>,
  days: number
): LeaderboardRow[] {
  const rows: LeaderboardRow[] = [];
  for (const asset of assets) {
    const q = quotes[asset.id];
    if (!q) {
      continue;
    }
    const scoped = windowEntries(q, days);
    if (scoped.length < 2) {
      continue;
    }
    const [startDay, startVal] = scoped[0];
    const [endDay, endVal] = scoped[scoped.length - 1];
    if (startVal <= 0) {
      continue;
    }
    rows.push({
      asset,
      returnPct: ((endVal / startVal) - 1) * 100,
      startDay,
      endDay,
      sampleCount: scoped.length,
      latestPrice: q.series.price
    });
  }
  return rows.sort((a, b) => b.returnPct - a.returnPct);
}

export function computeCorrelationMatrix(
  assets: Instrument[],
  quotes: Record<string, Snapshot>,
  days: number
): { assets: Instrument[]; matrix: Record<string, Record<string, CorrelationCell>> } {
  const available = assets.filter((a) => quotes[a.id] && windowEntries(quotes[a.id], days).length >= 3);
  const returnsById: Record<string, Map<string, number>> = {};

  for (const asset of available) {
    const scoped = windowEntries(quotes[asset.id], days);
    const map = new Map<string, number>();
    for (let i = 1; i < scoped.length; i++) {
      const prev = scoped[i - 1][1];
      const curr = scoped[i][1];
      if (prev > 0 && curr > 0) {
        map.set(scoped[i][0], (curr / prev) - 1);
      }
    }
    returnsById[asset.id] = map;
  }

  const matrix: Record<string, Record<string, CorrelationCell>> = {};
  for (const row of available) {
    matrix[row.id] = {};
    const rowMap = returnsById[row.id];
    for (const col of available) {
      if (row.id === col.id) {
        matrix[row.id][col.id] = { rowId: row.id, colId: col.id, r: 1, sampleCount: rowMap.size };
        continue;
      }
      const colMap = returnsById[col.id];
      const xs: number[] = [];
      const ys: number[] = [];
      for (const [day, x] of rowMap.entries()) {
        const y = colMap.get(day);
        if (y !== undefined) {
          xs.push(x);
          ys.push(y);
        }
      }
      const n = xs.length;
      if (n < 10) {
        matrix[row.id][col.id] = { rowId: row.id, colId: col.id, r: null, sampleCount: n };
        continue;
      }
      const meanX = xs.reduce((s, v) => s + v, 0) / n;
      const meanY = ys.reduce((s, v) => s + v, 0) / n;
      let cov = 0;
      let varX = 0;
      let varY = 0;
      for (let i = 0; i < n; i++) {
        const dx = xs[i] - meanX;
        const dy = ys[i] - meanY;
        cov += dx * dy;
        varX += dx * dx;
        varY += dy * dy;
      }
      const denom = Math.sqrt(varX * varY);
      matrix[row.id][col.id] = {
        rowId: row.id,
        colId: col.id,
        r: denom > 0 ? Math.max(-1, Math.min(1, cov / denom)) : null,
        sampleCount: n
      };
    }
  }

  return { assets: available, matrix };
}

export function recentLedgerRows(candles: CandlePoint[], count = 10) {
  const recent = candles.slice(-(count + 1));
  const out: {
    candle: CandlePoint;
    changePct: number | null;
    amplitudePct: number | null;
  }[] = [];
  for (let i = recent.length - 1; i >= 0 && out.length < count; i--) {
    const c = recent[i];
    const prev = i > 0 ? recent[i - 1] : undefined;
    const changePct = prev && prev.close > 0 ? ((c.close / prev.close) - 1) * 100 : null;
    const amplitudePct = prev && prev.close > 0
      ? ((c.high - c.low) / prev.close) * 100
      : c.open > 0 ? ((c.high - c.low) / c.open) * 100 : null;
    out.push({ candle: c, changePct, amplitudePct });
  }
  return out;
}
