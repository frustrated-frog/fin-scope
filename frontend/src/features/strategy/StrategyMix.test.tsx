import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { StrategyMix } from './StrategyMix';

const query = { job: 49, family: 'QUALITY', source: 'minute', phase: 'holdout' } as const;
const peer = { job: 50, family: 'RESIDUAL', source: 'minute', name: '资金流入' };
const alternative = { job: 54, family: 'CATALYST', source: 'minute', name: '事件催化' };
const select = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const book = { opening: 10000, closing: 9900, net: -.01, pnl: -100, excess: -.02, drawdown: .01,
  peak: '2026-12-01', trough: '2026-12-02', recovered: null,
  fees: 5, fills: 1, expired: 1, carried: -99, traded: -5, other: 4 };
const combined = { ...book, opening: 20000, closing: 19800, pnl: -200, fees: 10, fills: 2, expired: 2 };
const risk = { bothDown: 1, bothBehind: 2, underwater: 2, longest: 2, jointDepth: .01, deepest: '2026-12-02',
  invested: 2, sharedDays: 1, meanOverlap: .05, peakOverlap: .1, peakDay: '2026-12-02' };
const dependence = { active: [2, 2], rho: null, excessRho: null, reason: '共同收益日不足 20 日' };
const summary = { base: book.peak, end: '2026-12-03', days: 2, benchmark: .01, leftWeight: .5,
  reduction: 0, samePath: false, left: book, right: book, combined, risk, dependence };

function report() {
  const point = { ...book, equity: book.closing, change: book.net };
  const stock = { code: '000001', left: 100, right: 100, leftWeight: .1, rightWeight: .1 };
  const row = { day: book.trough, indexChange: .012, benchmark: .012, overlap: .1, shared: 1, total: 1,
    stocks: [stock], left: point, right: point, combined: { ...point, equity: combined.closing, fees: 10 } };
  return { ...query, minimum: 20, minActive: 10, maxForward: 120, limit: 32,
    anchor: { ...query, name: '反转', rebuilt: true }, selected: peer,
    matches: [peer, alternative].map(partner => ({ partner, ...summary })),
    rows: [row, { ...row, day: summary.end, shared: 0, total: 0, overlap: null, stocks: [] }],
    blocked: [{ partner: { ...peer, job: 39 }, reason: '历史股数不能核平' }] };
}

function review() {
  return { job: query.job, family: query.family, second: peer.job, partnerFamily: peer.family,
    historySource: 'minute', development: { reason: '开发段缺少共同收盘' }, holdout: summary,
    forward: { ...summary, risk: { ...risk, invested: 0 }, samePath: true },
    observation: { base: '2026-12-18', createdAt: '2026-12-19T12:00:00+08:00', first: '2026-12-21',
      days: 0, target: 20, pairs: 36, deadline: null, reason: '等待冻结后的首次共同结算' } };
}

afterEach(() => { vi.restoreAllMocks(); });

it('用共同区间联动图、首尾估值、同股、税费和回撤，不把空仓记作零重叠', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValue(report());
  render(<StrategyMix {...query} onPhase={vi.fn()} />);
  const series = await screen.findByRole('slider');
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    mode: 'alphaMix', version: 1, researchJob: 49, researchFamily: 'QUALITY', trialSource: 'minute', trialPhase: 'holdout',
  });
  expect(screen.getByRole('status')).toHaveTextContent('共同收益日不足 20 日');
  expect(screen.getByText('双方空仓')).toBeVisible();
  expect(series).toHaveAttribute('aria-valuetext', summary.end);
  expect(screen.getByText(/含离线核对的历史持仓/)).toBeVisible();
  select('重叠最高');
  expect(series).toHaveAttribute('aria-valuetext', book.trough);
  expect(screen.getByLabelText('组合估值日')).toHaveValue('1');
  expect(screen.getByLabelText('所选日收盘持仓')).toHaveTextContent('000001');
  expect(screen.getByText('同股 1 / 1 只 · 重叠 10.00%')).toBeVisible();
  expect(within(screen.getByLabelText('所选日收益核对')).getByText('10.00')).toBeVisible();
  select('回撤');
  expect(series).toHaveAttribute('aria-label', '距区间内前高的观测时点');
  fireEvent.keyDown(series, { key: 'Home' });
  expect(screen.getByText(/基期收盘仅用于计算/)).toBeVisible();
  expect(screen.queryByLabelText('所选日收益核对')).toBeNull();
  select('共同回撤最深');
  expect(series).toHaveAttribute('aria-valuetext', book.trough);
  fireEvent.change(screen.getByLabelText('组合估值日'), { target: { value: '2' } });
  expect(screen.getByText('双方空仓')).toBeVisible();
  expect(request).toHaveBeenCalledOnce();
});

it('只在明确点击后读取相同两项研究的跨段表现，预登记观察与前向模拟分开', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValueOnce(report()).mockResolvedValueOnce(review())
    .mockResolvedValueOnce({ ...report(), selected: alternative });
  render(<StrategyMix {...query} onPhase={vi.fn()} />);
  await screen.findByRole('slider');
  expect(request).toHaveBeenCalledOnce();
  select('跨阶段核验');
  const table = await screen.findByLabelText('分阶段组合表现');
  expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
    mode: 'alphaMixCheck', version: 1, researchJob: 49, researchFamily: 'QUALITY', second: 50, partnerFamily: 'RESIDUAL',
  });
  expect(table).toHaveTextContent('开发段缺少共同收盘');
  expect(table).toHaveTextContent('等待冻结后的首次共同结算');
  expect(screen.getByText(/权益、持仓和成交完全相同/)).toBeVisible();
  expect(screen.getByText('0 / 20 日')).toBeVisible();
  expect(screen.getByText(/从 2026-12-21 起/)).toHaveTextContent('结束日待交易日历确认');
  select(/#54 事件催化/);
  expect(await screen.findByRole('slider')).toBeVisible();
  expect(screen.queryByLabelText('分阶段组合表现')).toBeNull();
  expect(JSON.parse(String(request.mock.calls[2][1]?.body))).toMatchObject({ second: 54, partnerFamily: 'CATALYST' });
  expect(request).toHaveBeenCalledTimes(3);
});

it('阶段切换保留所选组合，缺少该组合时需显式改选', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValueOnce(report())
    .mockResolvedValueOnce({ ...query, source: 'forward', reason: '没有共同的完整收益日' })
    .mockResolvedValueOnce({ ...report(), source: 'forward', anchor: { ...query, source: 'forward', version: 11 },
      selected: { ...alternative, source: 'forward', version: 12 } });
  const onPhase = vi.fn();
  const onForward = vi.fn();
  const view = render(<StrategyMix {...query} onPhase={onPhase} onForward={onForward} />);
  await screen.findByRole('slider');
  select('前向模拟');
  expect(onForward).toHaveBeenCalledOnce();
  view.rerender(<StrategyMix {...query} source="forward" onPhase={onPhase} onForward={onForward} />);
  expect(await screen.findByText(/没有共同的完整收益日/)).toBeVisible();
  expect(screen.queryByRole('slider')).toBeNull();
  expect(JSON.parse(String(request.mock.calls[request.mock.calls.length - 1][1]?.body)))
    .toMatchObject({ second: 50, partnerFamily: 'RESIDUAL', trialSource: 'forward' });
  select('查看本阶段可选策略');
  expect(await screen.findByText(/#49 × #54/)).toBeVisible();
  select('开发段');
  expect(onPhase).toHaveBeenCalledWith('development');
});

it('取消旧请求，拒绝身份、区间或第二策略不一致的结果，异常后允许重试', async () => {
  const request = vi.spyOn(client, 'api').mockReturnValueOnce(new Promise<never>(() => {}))
    .mockResolvedValueOnce({ ...report(), family: 'OTHER' })
    .mockResolvedValueOnce({ ...report(), rows: [] }).mockRejectedValueOnce(new Error('读取异常'))
    .mockResolvedValueOnce(report()).mockResolvedValueOnce({ ...review(), second: 99 })
    .mockResolvedValueOnce(report());
  const view = render(<StrategyMix {...query} onPhase={vi.fn()} />);
  const signal = request.mock.calls[0][1]?.signal;
  view.rerender(<StrategyMix {...query} settled="2026-12-18" onPhase={vi.fn()} />);
  expect(signal?.aborted).toBe(true);
  expect(await screen.findByText(/与所选研究或共同区间不符/)).toBeVisible();
  select('重试');
  expect(await screen.findByText(/与所选研究或共同区间不符/)).toBeVisible();
  select('重试');
  expect(await screen.findByText(/读取异常/)).toBeVisible();
  select('重试');
  await screen.findByRole('slider');
  select('跨阶段核验');
  expect(await screen.findByText(/核验结果与选中的两项研究不符/)).toBeVisible();
  select(/#54 事件催化/);
  expect(await screen.findByText(/与所选研究或共同区间不符/)).toBeVisible();
  expect(screen.queryByRole('slider')).toBeNull();
});
