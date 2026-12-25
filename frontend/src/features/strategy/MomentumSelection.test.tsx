import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MomentumTrial, type MomentumReport } from './MomentumTrial';
import type { SelectionPeriod } from './MomentumSelection';

function sample(): MomentumReport<SelectionPeriod> {
  const stats = {
    top: .012, bottom: -.007, pool: .002, gap: .01, spread: .019, signalGap: .009, ic: .05,
    buyGap: -.001, matchedGap: .007, momentum: 0, volumeSurprise: -.0005, closeLocation: .0001, volatility: 0,
  };
  const match = {
    at: '2026-12-21T09:35:00+08:00', ready: '2026-12-21T09:35:04+08:00',
    openAt: '2026-12-21T09:40:00+08:00', end: '2026-12-23 15:00', pool: .002,
    members: [
      { code: '600001', score: 3.7, open: 26, close: 27, status: '委托预算不足一手', quantity: 0 },
      { code: '600002', score: 1.8, open: 10, close: 10.01, status: '买入成交', quantity: 200 },
    ],
  };
  const horizon = {
    frames: 7, positiveDays: 2, buyDays: 1, buyFrames: 2, icDays: 2, average: stats, missing: 2, outside: 3,
    matches: [match, { ...match, at: '2026-12-21T09:45:00+08:00', members: [match.members[1]] }],
    days: [{ date: '2026-12-21', frames: 5, buyFrames: 2, ...stats },
      { date: '2026-12-22', frames: 2, ...stats, buyFrames: 0, buyGap: null, matchedGap: null }],
  };
  const base = {
    net: -.05, pnl: -500, fees: 10, beforeFees: -490, fills: 4, drawdown: .07,
    changedRanks: 0, changedBuys: 0, buyCount: 2, bought: ['600002'], exposure: .8, stocks: { '600002': -500 },
  };
  const volume = {
    ...base, net: -.04, pnl: -400, beforeFees: -392, fees: 8, changedRanks: 3, changedBuys: 2,
    stocks: { '600002': -290, '600003': -110 },
  };
  return {
    version: 37, symbols: 18, capital: 10000, createdAt: '2026-12-25T23:10:09+08:00', fingerprint: 'abcdefghijklmno',
    schedule: ['2026-12-28'], observation: { elapsed: 0, periods: [], reason: '等待登记后的首个收盘' },
    history: [{
      first: '2026-12-07', end: '2026-12-25', observed: 14, expected: 720, entry: .8, slots: 4,
      terms: [{ feature: 'momentum', weight: 10, window: 12 }, { feature: 'volumeSurprise', weight: 2, window: 12 }],
      coverage: { partial: 2, eligible: 12 },
      horizons: {
        bars6: { ...horizon, average: { ...stats, volumeSurprise: .0003, ic: null }, matches: [match] },
        bars12: { ...horizon, average: null, frames: 0, matches: [], days: [] },
        nextClose: { ...horizon, matches: [] }, secondClose: horizon,
      },
      accounts: { original: base, momentum: base, volumeSurprise: volume, closeLocation: base, volatility: base },
    }],
  };
}

const props = { version: 37, day: '', tick: 0, linked: false };
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

it('选股独立按需加载，切换信号时点与观察终点联动刷新买入对照，空样本不借用其他结果', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValue(sample());
  render(<MomentumTrial {...props} />);
  expect(api).not.toHaveBeenCalled();
  click('选股质量');
  expect(await screen.findByText('委托预算不足一手')).toBeVisible();
  expect(JSON.parse(api.mock.calls[0][1]?.body as string)).toEqual({ mode: 'momentumSelection', version: 37 });
  expect(screen.getByText(/同批买入 ·/)).toHaveTextContent('2 个时点 / 1 天');
  expect(screen.getByText(/买入股 − 原池/)).toHaveTextContent('-10.00');
  fireEvent.change(screen.getByLabelText('买入信号时点'), { target: { value: '1' } });
  expect(screen.queryByText('委托预算不足一手')).toBeNull();
  click('第 6 根');
  expect(screen.getByText('委托预算不足一手')).toBeVisible();
  click('次日收盘');
  expect(screen.getByRole('status')).toHaveTextContent('没有同时满足');
  click('第 12 根');
  expect(screen.getByRole('status')).toHaveTextContent('缺失时点不顺延');
  expect(screen.queryByLabelText('买入信号时点')).toBeNull();
});

it('深链打开选股实验，排序拆解区分价格变化和连续账户，未到观察期不显示历史值', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(sample()).mockResolvedValueOnce({ reason: '暂无退出档案' });
  render(<MomentumTrial {...props} selectionLinked />);
  await screen.findByText('委托预算不足一手');
  click('分日结果');
  const days = screen.getByRole('table', { name: '选股分日结果' });
  expect(within(days).getAllByText('—')).toHaveLength(2);
  click('排序拆解');
  expect(screen.getByText(/^净损益差/)).toHaveTextContent('+100.00 元');
  expect(screen.getByText(/600003/)).toHaveTextContent('-110.00');
  expect(screen.getByText('-5.00')).toBeVisible();
  click('第 6 根');
  expect(screen.getByText('+3.00')).toBeVisible();
  expect(screen.getByText(/^净损益差/)).toHaveTextContent('+100.00 元');
  click('价格动量');
  expect(screen.getByText(/^净损益差/)).toHaveTextContent('0.00 元');
  click('登记后观察 0/1 日');
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent('等待登记后的首个收盘');
  click('退出与买回');
  expect(await screen.findByText('暂无退出档案')).toBeVisible();
  expect(JSON.parse(api.mock.calls[1][1]?.body as string).mode).toBe('momentumTrial');
});
