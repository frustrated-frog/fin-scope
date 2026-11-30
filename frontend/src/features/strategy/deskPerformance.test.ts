import { afterEach, expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { alignedLedgers } from './deskPerformance';

afterEach(() => vi.unstubAllGlobals());

test('reloads each leg at actual shared closes before comparing amounts', async () => {
  const requests: string[] = [];
  const common = ['2026-11-24', '2026-11-26'];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    const main = url.pathname.includes('/9/');
    const dates = main ? ['2026-11-23', ...common] : [...common, '2026-11-27'];
    const start = url.searchParams.get('start') || dates[0];
    const end = url.searchParams.get('end') || dates[dates.length - 1];
    requests.push(url.search);
    return apiResponse({ state: 'READY', dates, start, end, net: main ? 90 : 70 });
  }));
  const result = await alignedLedgers(9, 8, new AbortController().signal);
  expect(requests.filter(q => q.includes('start=2026-11-24&end=2026-11-26'))).toHaveLength(2);
  expect(result.current?.end).toBe(result.base?.end);
  expect(result.base?.start).toBe(result.current?.start);
});

test('keeps primary results available when the reference shares only one close', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const dates = String(input).includes('/9/') ? ['2026-11-23', '2026-11-24'] : ['2026-11-24','2026-11-25'];
    return apiResponse({ state: 'READY', dates, start: dates[0], end: dates[1] });
  }));
  const result = await alignedLedgers(9, 8, new AbortController().signal);
  expect(result.base).toBeUndefined();
  expect(result.current?.start).toBe('2026-11-23');
  expect(result.notice).toContain('共同收盘日');
});
