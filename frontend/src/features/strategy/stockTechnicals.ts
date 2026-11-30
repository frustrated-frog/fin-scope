function exponential(values: (number | null)[], period: number) {
  let sum = 0,
    count = 0,
    mean: number | null = null;
  return values.map((value) => {
    if (value === null) {
      return null;
    }
    sum += value;
    count++;
    if (count < period) {
      return null;
    }
    mean = mean === null ? sum / period : mean + ((value - mean) * 2) / (period + 1);
    return mean;
  });
}

export function stockTechnicals(closes: number[]) {
  const fast = exponential(closes, 12),
    slow = exponential(closes, 26);
  const dif = closes.map((_, i) => (fast[i] == null || slow[i] == null ? null : fast[i]! - slow[i]!));
  const dea = exponential(dif, 9);
  let gain = 0,
    loss = 0;
  const rsi = closes.map((v, i) => {
    if (i === 0) {
      return null;
    }
    const d = v - closes[i - 1],
      g = Math.max(d, 0),
      l = Math.max(-d, 0);
    gain = i <= 14 ? gain + g / 14 : (gain * 13 + g) / 14;
    loss = i <= 14 ? loss + l / 14 : (loss * 13 + l) / 14;
    return i < 14 || gain + loss === 0 ? null : (100 * gain) / (gain + loss);
  });
  const band = closes.map((_, i) => {
    if (i < 19) {
      return null;
    }
    const window = closes.slice(i - 19, i + 1),
      mid = window.reduce((a, b) => a + b, 0) / 20;
    const width = 2 * Math.sqrt(window.reduce((s, v) => s + (v - mid) ** 2, 0) / 20);
    return { low: mid - width, high: mid + width };
  });
  const returns = closes.map((price, i) => (i ? price / closes[i - 1] - 1 : 0));
  const volatility = returns.map((_, i) => {
    if (i < 20) {
      return null;
    }
    const window = returns.slice(i - 19, i + 1),
      mean = window.reduce((s, v) => s + v, 0) / 20;
    return Math.sqrt((252 * window.reduce((s, v) => s + (v - mean) ** 2, 0)) / 19);
  });
  const momentum = closes.map((v, i) => (i >= 20 ? v / closes[i - 20] - 1 : null));
  return { dif, dea, rsi, band, volatility, momentum };
}
