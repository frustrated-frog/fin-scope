import type { ReadyLedger } from './PerformanceLedger';

export interface CloseInterval {
  start: string;
  end: string;
  opening: number;
  closing: number;
  daily: boolean;
  marketOpening: number | null;
  marketClosing: number | null;
}

export function closeIntervals(r: ReadyLedger): CloseInterval[] {
  return r.rows.map((row, i) => ({
    ...row,
    marketOpening: i ? r.rows[i - 1].marketClosing : r.marketOpening,
  }));
}

const average = (v: number[]) => v.reduce((a, b) => a + b, 0) / v.length;
function deviation(v: number[]) {
  const mean = average(v);
  return Math.sqrt(v.reduce((s, x) => s + (x - mean) ** 2, 0) / (v.length - 1));
}

export function windowMetrics(rows: CloseInterval[]) {
  const values = rows
    .filter((r) => r.daily && r.opening > 0 && r.closing > 0)
    .map((r) => r.closing / r.opening - 1);
  const relative = rows
    .filter(
      (r) =>
        r.daily &&
        r.opening > 0 &&
        r.closing > 0 &&
        r.marketOpening != null &&
        r.marketOpening > 0 &&
        r.marketClosing != null &&
        r.marketClosing > 0
    )
    .map((r) => ({ stock: r.closing / r.opening - 1, index: r.marketClosing! / r.marketOpening! - 1 }));
  const n = values.length;
  const vol = n >= 20 ? deviation(values) : null;
  const excess = relative.map((v) => v.stock - v.index);
  const te = excess.length >= 20 ? deviation(excess) : null;
  const indexMean = average(relative.map((v) => v.index));
  const indexSS = relative.reduce((s, v) => s + (v.index - indexMean) ** 2, 0);
  const beta =
    relative.length >= 20 && indexSS > 1e-15
      ? relative.reduce((s, v) => s + v.stock * (v.index - indexMean), 0) / indexSS
      : null;
  const sorted = values.slice().sort((a, b) => a - b);
  const tail = sorted.slice(0, Math.ceil(n * 0.05));
  return {
    n,
    annual: n >= 60 && n === rows.length ? (rows[n - 1].closing / rows[0].opening) ** (252 / n) - 1 : null,
    vol: vol == null ? null : vol * Math.sqrt(252),
    sharpe: n >= 60 && vol != null && vol > 1e-12 ? (average(values) / vol) * Math.sqrt(252) : null,
    beta,
    ir: te != null && te > 1e-12 ? (average(excess) / te) * Math.sqrt(252) : null,
    downside: n >= 20 ? Math.sqrt(252 * average(values.map((v) => Math.min(0, v) ** 2))) : null,
    tailMean: n >= 20 ? average(tail) : null,
  };
}

export function calendarReturns(rows: CloseInterval[], precision: 4 | 7) {
  const buckets = new Map<
    string,
    { start: string; end: string; opening: number; closing: number; valid: boolean; count: number }
  >();
  for (const row of rows) {
    const key = row.end.slice(0, precision);
    const bucket = buckets.get(key) ?? {
      start: row.start,
      end: row.end,
      opening: row.opening,
      closing: row.closing,
      valid: true,
      count: 0,
    };
    bucket.closing = row.closing;
    bucket.end = row.end;
    bucket.count++;
    if (!row.daily && row.start.slice(0, precision) !== key) {
      bucket.valid = false;
    }
    buckets.set(key, bucket);
  }
  return [...buckets].map(([key, b]) => ({
    ...b,
    key,
    value: b.valid && b.opening > 0 ? b.closing / b.opening - 1 : null,
  }));
}

export function deepestRange(rows: CloseInterval[]) {
  let high = rows[0]?.opening ?? 0,
    peak = rows[0]?.start ?? '';
  let depth = 0,
    start = '',
    end = '';
  for (const row of rows) {
    if (row.closing >= high) {
      high = row.closing;
      peak = row.end;
    } else if (high > 0 && 1 - row.closing / high > depth) {
      depth = 1 - row.closing / high;
      start = peak;
      end = row.end;
    }
  }
  return { start, end, depth };
}

/** Share-weighted age of sales whose acquisition lots can be traced in the archive. */
export function realizedHoldingDays(
  trades: import('./ClassicStrategies').ClassicTrade[],
  start: string,
  end: string
) {
  const lots = new Map<string, { day: number; quantity: number }[]>();
  let shareDays = 0,
    shares = 0,
    traced = 0,
    sales = 0;
  for (const trade of [...trades].sort((a, b) => a.at.localeCompare(b.at))) {
    if (trade.action !== '成交' || trade.at.slice(0, 19) > end + 'T15:00:00') {
      continue;
    }
    const quantity = trade.quantity,
      date = Date.parse(trade.at.slice(0, 10) + 'T00:00:00Z') / 86400000;
    const queue = lots.get(trade.code) ?? [];
    const inRange = trade.at.slice(0, 19) > start + 'T15:00:00';
    if (trade.side === 'SELL' && inRange) {
      sales++;
    }
    if (!(quantity && quantity > 0) || !Number.isFinite(date)) {
      // Unknown quantities invalidate reconstruction for the stock.
      lots.set(trade.code, [{ day: NaN, quantity: Infinity }]);
      continue;
    }
    if (trade.side === 'BUY') {
      queue.push({ day: date, quantity });
      lots.set(trade.code, queue);
    } else if (trade.side === 'SELL') {
      let left = quantity,
        days = 0;
      while (left > 0 && queue.length) {
        const lot = queue[0],
          used = Math.min(left, lot.quantity);
        left -= used;
        lot.quantity -= used;
        days += used * (date - lot.day);
        if (!lot.quantity) {
          queue.shift();
        }
      }
      if (inRange && left === 0 && Number.isFinite(days)) {
        shares += quantity;
        shareDays += days;
        traced++;
      }
    }
  }
  return { average: shares ? shareDays / shares : null, traced, sales };
}
