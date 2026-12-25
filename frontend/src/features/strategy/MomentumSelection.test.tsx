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

function execution() {
  const study = sample();
  const { first, end, slots, horizons } = study.history[0];
  const [a, b] = horizons.secondClose.matches.map(m => m.at);
  const c = '2026-12-22T09:35:00+08:00';
  const ready = {
    rank: 2, code: '600002', score: 1.8, free: 1, lot: 100, minimum: 1005.50, availableCash: 2500,
    gate: '预计可买', overCap: false, budget: 2500,
  };
  const filled = { ...ready, quantity: 200, price: 10, fee: 5, available: horizons.secondClose.matches[0].ready, resolved: b };
  const denied = {
    ...ready, rank: 1, code: '600001', minimum: 2606.3, overCap: true, gate: '单席预算不足一手',
    available: filled.available, rejected: '资金不足', resolved: b,
  };
  const base = { cash: 10000, cap: 2500, held: 0, pending: 0, engine: 'cn-paper-5m-v2' };
  const counts = {
    candidates: 3, buyable: 2, submitted: 3, filled: 2, outside: 0, pending: 0,
    gates: { 预计可买: 2, 单席预算不足一手: 1 }, overCap: { 单席预算不足一手: 1 },
    rejections: { 资金不足: 1 }, buyableRejections: {},
  };
  const comparison = { times: [a, b], omitted: [] as string[], days: 1, counts,
    high: .007, ready: -.001, filled: -.001, parts: { 单席预算不足一手: -.008 } };
  const empty = { times: [], omitted: [], days: 0, counts: {} };
  return {
    first, end, slots, fingerprint: study.fingerprint,
    totals: { ...counts, candidates: 5, buyable: 4, submitted: 5, pending: 1, gates: { ...counts.gates, 预计可买: 4 },
      buyableRejections: { 委托超时: 1 }, rejections: { 资金不足: 1, 委托超时: 1 } },
    decisions: {
      [a]: { ...base, at: a, members: [denied, filled] },
      [b]: { ...base, at: b, members: [{ ...filled, available: b, resolved: '2026-12-21T09:55:00+08:00' }] },
      [c]: { ...base, at: c, members: [
        { ...ready, code: '600003', rank: 1, available: c, rejected: '委托超时', resolved: '2026-12-22T10:00:00+08:00',
          windows: [
            { at: '2026-12-22T09:40:00+08:00', polls: 1, firstPoll: '2026-12-22T09:40:14+08:00' },
            { at: '2026-12-22T09:45:00+08:00', polls: 0, previous: '2026-12-22T09:40:14+08:00',
              next: '2026-12-22T10:00:01+08:00', suspendedMs: 900000 },
          ] },
        { ...ready, code: '600004', available: c },
      ] },
    },
    horizons: {
      secondClose: comparison, bars12: empty, nextClose: empty,
      bars6: { ...comparison, times: [a], high: .003, ready: 0, filled: 0, parts: { 单席预算不足一手: -.003 },
        counts: { ...counts, candidates: 2, buyable: 1, submitted: 2, filled: 1, gates: { ...counts.gates, 预计可买: 1 } } },
    },
  };
}

it('成交归因按需加载，区分事前判断与旧版委托，切换终点复用同一份账本', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(sample()).mockResolvedValueOnce(execution());
  render(<MomentumTrial {...props} selectionLinked />);
  await screen.findByText('委托预算不足一手');
  expect(api).toHaveBeenCalledTimes(1);
  click('成交归因');
  expect(await screen.findByText('筛选差')).toHaveTextContent('-80.00');
  expect(screen.getByText(/^撮合差/)).toHaveTextContent('0.00');
  expect(JSON.parse(api.mock.calls[1][1]?.body as string)).toEqual({
    mode: 'momentumExecution', version: 37, cohortWindow: 'prior',
  });
  click('单席预算不足一手');
  const table = screen.getByRole('table', { name: '逐股可买条件与模拟委托' });
  expect(within(table).getByText('资金不足').closest('tr')).toHaveAttribute('data-active', 'true');
  expect(screen.getByText('100 股 · 超限')).toBeVisible();
  click('第 6 根');
  expect(screen.getByText('筛选差')).toHaveTextContent('-30.00');
  expect(screen.getByRole('button', { name: '全部' })).toHaveAttribute('aria-pressed', 'true');
  click('第 12 根');
  expect(screen.getByRole('status')).toHaveTextContent('仅展示全段候选');
  expect(screen.queryByText(/^撮合差/)).toBeNull();
  click('第二日收盘');
  expect(screen.getByText(/同批买入 ·/)).toHaveAttribute('aria-pressed', 'true');
  expect(api).toHaveBeenCalledTimes(2);
});

it('直达归因后可以追溯全段可买未成交，不将期末待定计为拒绝，前向未到期清空历史', async () => {
  vi.spyOn(client, 'api').mockResolvedValueOnce(sample()).mockResolvedValueOnce(execution());
  render(<MomentumTrial {...props} executionLinked />);
  fireEvent.click(await screen.findByRole('button', { name: /全段候选 · 3/ }));
  const evidence = within(screen.getByRole('table', { name: '过期买单与共同轮询' }));
  expect(evidence.getByText(/首轮 09:40:14/)).toBeVisible();
  expect(evidence.getByText('09:40:14 → 10:00:01')).toBeVisible();
  expect(evidence.getByText('900.0 秒')).toBeVisible();
  fireEvent.click(evidence.getAllByRole('button', { name: '2026-12-22 09:35' })[0]);
  expect(screen.getByLabelText('归因信号时点')).toHaveValue('2026-12-22T09:35:00+08:00');
  click('预计可买未成交 1');
  const times = screen.getByLabelText('归因信号时点');
  expect(within(times).getAllByRole('option')).toHaveLength(1);
  expect(times).toHaveValue('2026-12-22T09:35:00+08:00');
  expect(screen.getByText('09:35:00 可用 → 12-22 10:00')).toBeVisible();
  expect(screen.getByText('期末待定').closest('tr')).toHaveAttribute('data-active', 'false');
  click('第 6 根');
  expect(screen.getByText('委托超时')).toBeVisible();
  click('登记后观察 0/1 日');
  expect(screen.getByRole('status')).toHaveTextContent('等待登记后的首个收盘');
  expect(screen.queryByLabelText('归因信号时点')).toBeNull();
});

it('前后两次启动的间隔不能代替休眠时长，切回同批买入清空全段证据', async () => {
  const data = execution();
  for (const d of Object.values(data.decisions)) {
    for (const row of d.members) {
      if ('windows' in row) {
        for (const w of row.windows) {
          delete w.suspendedMs;
        }
      }
    }
  }
  vi.spyOn(client, 'api').mockResolvedValueOnce(sample()).mockResolvedValueOnce(data);
  render(<MomentumTrial {...props} executionLinked />);
  fireEvent.click(await screen.findByRole('button', { name: /全段候选 · 3/ }));
  expect(screen.getByText('未测量')).toBeVisible();
  expect(screen.getByText('09:40:14 → 10:00:01')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /同批买入 · 2/ }));
  expect(screen.queryByRole('table', { name: '过期买单与共同轮询' })).toBeNull();
});

it('前向只请求所选收盘，登记、日期或逐股成交不符时拒绝混用，允许重试', async () => {
  const study = sample();
  const history = execution();
  const forward = { ...execution(), first: '2026-12-28', end: '2026-12-28' };
  study.observation = { elapsed: 1, periods: [{ ...study.history[0], first: forward.first, end: forward.end }] };
  const wrong = execution();
  wrong.decisions[wrong.horizons.secondClose.times[0]].members[1].code = '600999';
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(study).mockResolvedValueOnce({ ...history, fingerprint: 'other' })
    .mockResolvedValueOnce(wrong).mockResolvedValueOnce(history).mockResolvedValueOnce(history)
    .mockResolvedValueOnce(forward);
  render(<MomentumTrial {...props} executionLinked />);
  for (let attempt = 0; attempt < 2; attempt++) {
    expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
    expect(screen.queryByLabelText('归因信号时点')).toBeNull();
    click('重试');
  }
  await screen.findByLabelText('归因信号时点');
  click('登记后观察 1/1 日');
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
  expect(screen.queryByLabelText('归因信号时点')).toBeNull();
  expect(JSON.parse(api.mock.calls[4][1]?.body as string)).toEqual({
    mode: 'momentumExecution', version: 37, date: '2026-12-28', cohortWindow: 'registered',
  });
  click('重试');
  expect(await screen.findByLabelText('归因信号时点')).toBeVisible();
});
