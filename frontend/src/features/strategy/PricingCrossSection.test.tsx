import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PricingCrossSection } from './PricingCrossSection';
import type { CrossSection } from './pricingTypes';

it('keeps the cross-sectional premium and the size-controlled spread independently selectable', () => {
  const values = (mean: number) => Array.from({ length: 3 }, () =>
    Array.from({ length: 4 }, () => ({ mean, n: 7 })));
  const data: CrossSection = {
    window: 20, daily: [{ day: '2026-11-30', n: 81, prices: { value: .002, momentum: .001 } }],
    premia: { value: { mean: .002, se: .003, t: .67, n: 7 }, momentum: { mean: .001, se: null, t: null, n: 2 } },
    sorts: { value: values(.004), momentum: values(-.002) },
  };
  const select = vi.fn();
  render(<PricingCrossSection data={data} factors={[{ key: 'value', name: '价值', rule: '' }, { key: 'momentum', name: '动量', rule: '' }]}
    factor="value" selectFactor={select} day={0} selectDay={vi.fn()} />);
  const matrix = screen.getByRole('table', { name: '市值组' });
  expect(within(matrix).getAllByText('0.40%')).toHaveLength(12);
  fireEvent.change(screen.getByRole('combobox', { name: '组内排序因子' }), { target: { value: 'momentum' } });
  expect(within(matrix).getAllByText('-0.20%')).toHaveLength(12);
  expect(screen.getByRole('heading', { name: '价值风险溢价走势' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '动量' }));
  expect(select).toHaveBeenCalledWith('momentum');
});
