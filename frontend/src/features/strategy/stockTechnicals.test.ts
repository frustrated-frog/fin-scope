import { expect, it } from 'vitest';
import { stockTechnicals } from './stockTechnicals';

it('保留完整预热期并按均线周期计算指标', () => {
  const stats = stockTechnicals(Array.from({ length: 70 }, (_, i) => 10 + i));
  expect(stats.dif[24]).toBeNull();
  expect(stats.dif[25]).toBeCloseTo(7);
  expect(stats.dea[32]).toBeNull();
  expect(stats.dea[33]).toBeCloseTo(7);
  expect(stats.rsi[13]).toBeNull();
  expect(stats.rsi[14]).toBe(100);
  expect(stats.band[19]?.high).toBeCloseTo(19.5 + 2 * Math.sqrt(33.25));
  expect(stockTechnicals(Array(30).fill(1)).rsi[20]).toBeNull();
});
