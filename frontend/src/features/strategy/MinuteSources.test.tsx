import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteSources, type SourceAudit, type SourceSlot } from './MinuteSources';

const today = '2026-12-25';
const prior = '2026-12-17';
const at = (time: string) => today + 'T' + time + '+08:00';
const normal = { used: 18, expected: 18, primary: 18, standby: 0, cached: 0, unusedCached: 0, unknown: 0 };
const cached = { ...normal, primary: 0, cached: 18 };
const partial = { ...normal, primary: 1, used: 1, unusedCached: 17 };
const props = { tick: 0, linked: true };
const days = [today, prior, '2026-12-03'];

function round(time: string, current: number, account: string) {
  return {
    started: at(time), phase: 'COMPLETE', requested: 65, current, received: 65, timedOut: 0, account,
    latest: at(current ? '14:25:00' : '14:05:00'),
  };
}

function history(): SourceAudit {
  return {
    day: today, polls: { runs: 16, outsideWindow: 1 }, feed: null,
    comparison: { id: 37, inputs: { '14:05': cached, '14:25': partial, '14:30': normal } },
    slots: [
      { at: '10:40', polls: 0, batch: null, decision: null },
      { at: '14:05', polls: 1, batch: { latest: at('14:05:00') }, decision: { inputs: cached } },
      { at: '14:10', polls: 12, batch: { latest: at('14:05:00') }, decision: null,
        coverage: { runs: 12, received: 780, requested: 780, current: 0 },
        rounds: Array.from({ length: 12 }, (_, i) => round('14:10:' + (10 + i), 0, 'NO_FRESH_BAR')) },
      { at: '14:25', polls: 2, batch: { latest: at('14:25:00') }, decision: { inputs: partial },
        rounds: [round('14:26:48', 2, 'COMMITTED'), round('14:28:30', 65, 'ALREADY_PROCESSED')] },
      { at: '14:30', polls: 0, batch: null, decision: { inputs: normal } },
    ],
  };
}

function details() {
  return within(screen.getByRole('region', { name: '所选收线的行情核验' }));
}

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState({}, '', '/');
});

it('独立展开真实轮询，区分已用缓存、未用缓存和无决策，并显示恢复先后', async () => {
  const audit = history();
  const api = vi.spyOn(client, 'api').mockResolvedValue({ days, audit });
  render(<MinuteSources initial={audit} linked={false} tick={0} />);
  expect(api).not.toHaveBeenCalled();
  expect(screen.getByText('曾用缓存 1 个时点')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '核对行情来源' }));
  expect(await screen.findByRole('button', { name: '需核对 4' })).toHaveAttribute('aria-pressed', 'true');
  expect(JSON.parse(String(api.mock.calls[0][1]?.body))).toEqual({ mode: 'minuteSources', version: 1 });
  expect(details().getByRole('row', { name: '#1 18/18 0 0 18 0 0' })).toBeVisible();
  expect(details().getByRole('row', { name: '#37 18/18 0 0 18 0 0' })).toBeVisible();
  expect(details().getByText(/无法判断请求失败原因/)).toBeVisible();
  expect(screen.getByText(/其中 1 轮在收线后/)).toBeVisible();
  fireEvent.keyDown(screen.getByRole('button', { name: '14:05 已用缓存' }), { key: 'ArrowRight' });
  expect(screen.getByRole('button', { name: '14:10 缺决策' })).toHaveFocus();
  expect(details().getAllByText('无决策点')).toHaveLength(2);
  expect(details().getByText(/12 轮均无当期行情，最新标签一直停在 14:05:00/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '14:25' }));
  expect(details().getByRole('row', { name: '#37 1/18 1 0 0 17 0' })).toBeVisible();
  expect(details().getByText(/14:26:48.*2\/65.*14:28:30.*65\/65/)).toBeVisible();
  fireEvent.click(screen.getByText(/14:25 逐轮取价/));
  const rounds = within(screen.getByRole('table', { name: '14:25 逐轮取价' }));
  expect(rounds.getByRole('row', { name: /14:26:48.*决策已入账/ })).toBeVisible();
  expect(rounds.getByRole('row', { name: /14:28:30.*该时点已处理/ })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '14:30 其他时点' }));
  expect(screen.getByRole('button', { name: '全部 5' })).toHaveAttribute('aria-pressed', 'true');
  expect(details().getByRole('row', { name: '#1 18/18 18 0 0 0 0' })).toBeVisible();
  expect(screen.queryByText(/逐轮取价/)).toBeNull();
});

it('分开显示股票取价结果和双入口记录，部分轮次缺记录时仅计算留存部分', async () => {
  const feed = {
    tracked: 1, requested: 3, outcomes: { FRESH_FALLBACK: 1, STALE_FALLBACK: 1, TIMEOUT: 1 },
    routes: { primary: { DNS_ERROR: 1, CIRCUIT_OPEN: 1 }, standby: { OK: 1, LATE_BAR: 1 } },
    delayedThrough: { standby: at('14:05:00') },
    maxDurationMs: 890, maxStaleSeconds: 300,
  };
  const slot: SourceSlot = {
    at: '14:25', polls: 2, batch: null, feed, decision: { inputs: { ...normal, primary: 17, standby: 1 } },
    coverage: { runs: 1, requested: 3, received: 2, current: 1 },
  };
  const audit: SourceAudit = {
    day: today, polls: { runs: 4 }, slots: [slot], feed: { ...feed, tracked: 3, requested: 5,
      outcomes: { FRESH_PRIMARY: 2, ...feed.outcomes } },
  };
  vi.spyOn(client, 'api').mockResolvedValue({ days, audit });
  render(<MinuteSources {...props} />);
  await screen.findByRole('button', { name: '14:25 取价受阻' });
  expect(details().getByText(/留存 1\/2 轮 · 3 只次.*300 秒.*890 ms/)).toBeVisible();
  expect(details().getByText(/备用通过 1 · 缓存拦截 1 · 批次截止未返回 1/)).toBeVisible();
  expect(details().getByText(/域名解析失败 1 · 熔断跳过 1/)).toBeVisible();
  expect(details().getByText(/返回目标线 1 · 行情滞后 1 · 旧线最晚至 14:05:00/)).toBeVisible();
  expect(screen.getByText(/仅 1\/2 轮留有完整计数/)).toBeVisible();
  fireEvent.click(details().getByRole('button', { name: '全天' }));
  expect(details().getByText(/留存 3\/4 轮 · 5 只次/)).toBeVisible();
  expect(screen.queryByText(/曾用缓存/)).toBeNull();
});

it('核验日期和提案互相独立，切换时撤销在途请求并清空过期数据', async () => {
  window.history.replaceState({}, '', '/?proposalDay=2026-12-02&minuteDay=' + today + '#minute-sources');
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce({ days, audit: history() })
    .mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValueOnce({ days, audit: null });
  render(<MinuteSources {...props} />);
  await screen.findByText('曾用缓存 1 个时点');
  expect(JSON.parse(String(api.mock.calls[0][1]?.body)).date).toBe(today);
  const select = screen.getByLabelText('行情核验交易日');
  fireEvent.change(select, { target: { value: prior } });
  expect(screen.queryByText('曾用缓存 1 个时点')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent('正在读取');
  expect(window.location.search).toContain('proposalDay=2026-12-02');
  expect(window.location.search).toContain('minuteDay=' + prior);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  fireEvent.change(select, { target: { value: '2026-12-03' } });
  expect(api.mock.calls[1][1]?.signal?.aborted).toBe(true);
  expect(await screen.findByText('所选日期没有五分钟行情核验记录。')).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
});

it('核验请求异常或返回错误日期时保留重试入口，缺少输入快照不能当作零缓存', async () => {
  window.history.replaceState({}, '', '/?minuteDay=' + today);
  const audit = history();
  audit.slots = [{ at: '14:05', polls: 1, batch: null, decision: { inputs: null } }];
  audit.comparison = { id: 77, inputs: { '14:05': { ...normal, primary: 0, unknown: 18 } } };
  vi.spyOn(client, 'api').mockRejectedValueOnce(new Error('hidden'))
    .mockResolvedValueOnce({ days, audit: { ...audit, day: prior } }).mockResolvedValueOnce({ days, audit });
  render(<MinuteSources {...props} />);
  expect(await screen.findByRole('alert')).not.toHaveTextContent('hidden');
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  await screen.findByText('未留存输入快照');
  expect(details().getByRole('row', { name: '#77 18/18 0 0 0 0 18' })).toBeVisible();
  expect(screen.queryByText(/曾用缓存/)).toBeNull();
});
