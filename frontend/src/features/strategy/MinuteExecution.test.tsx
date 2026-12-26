import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteExecution } from './MinuteExecution';
import type { ExecutionReport, ExecutionStatus } from './minuteExecutionReport';

const day = '2026-12-28';
const previous = '2026-12-25';
const at = (clock: string) => day + 'T' + clock + '+08:00';
const props = { compact: false, onAccount: vi.fn(), open: vi.fn() };

function status(): ExecutionStatus {
  const good = { due: 2, missing: 0, points: 2, archived: 2, timed: 2, expected: 36, used: 36,
    cached: 0, unusedCached: 0, verified: 36, invalid: 0, unverified: 0, partial: 0, early: 0, late: 0,
    standby: 1, recovered: 0, mismatch: 0 };
  const report: ExecutionReport = {
    day, through: '09:40', closed: false, result: 'REVIEW', session: 'RUNNING',
    polls: { runs: 2, tracked: 2, complete: 2, reconciled: 2, failed: 0, unfinished: 0, outsideWindow: 0, orphaned: 0 },
    totals: { ...good, due: 4, missing: 1, points: 3 },
    accounts: [{ ...good, id: 1, python: false }, { ...good, id: 91, python: true, missing: 1, points: 1, archived: 0 }],
    feed: { tracked: 2, requested: 36, outcomes: { STALE_FALLBACK: 1, FRESH_FALLBACK: 1 },
      routes: {}, maxDurationMs: 56, maxStaleSeconds: 12, routeStats: {
        standby: { attempts: 1, ok: 1, skipped: 0, samples: 1, p50Ms: 56, p95Ms: 56, maxMs: 56 } } },
    coverage: [{ period: 'AM', slots: 2, polled: 2, full: 1, verifiedFull: 1, polls: 2, measured: 2,
      requested: 36, received: 36, current: 35 }],
    windows: [
      { at: '09:35', due: [1, 91], points: [1], archived: [1], polls: 1, tracked: 1, reconciled: 1, sharedFull: null,
        best: { current: 17, requested: 18 }, blocked: 1 },
      { at: '09:40', due: [1, 91], points: [1, 91], archived: [1], polls: 1, tracked: 1, reconciled: 1,
        sharedFull: { at: at('09:41:02'), count: 18, verified: true }, best: { current: 18, requested: 18 }, blocked: 0 },
    ],
    findings: [
      { at: '09:35', code: 'MISSING', reason: 'WINDOW_EXPIRED', ids: [91], incomplete: false },
      { at: '09:35', code: 'EXPIRED', ids: [91], incomplete: false },
      { at: '09:40', code: 'NO_ARCHIVE', ids: [91], incomplete: true },
    ],
    deadlines: { accounts: 2, errors: 0, committed: 3, expired: 1, late: 0, unverified: 0, lateSignals: 0, unverifiedSignalRows: 0,
      rows: [{ at: '09:35', id: 91, outcome: 'WINDOW_EXPIRED', started: at('09:36:00'), finished: at('09:40:01'),
        overtimeMs: 1000, nextAt: at('09:40:00'), priorOrders: [{ code: '600000', side: 'SELL', availableAt: at('09:34:01'),
          resolution: { at: at('09:40:00'), action: '未成交', reason: '委托过期' } }] }] },
  };
  const last = { day, through: '09:40', checkedAt: at('09:45:05'), firstCheckedAt: at('09:45:05'), origin: 'ON_TIME',
    result: 'REVIEW', accounts: 2, due: 4, missing: 1, points: 3, cached: 0, partial: 0, archived: 2,
    late: 0, expired: 1, polls: 2, reconciled: 2, firstIssue: '09:35' } as const;
  return { status: 'CURRENT', failure: null, asOf: at('09:46:00'), activatedAt: previous + 'T16:00:00+08:00',
    expected: { day, through: '09:40', dueAt: at('09:45:00') }, nextAt: at('09:50:00'), report,
    checks: [{ ...last, through: '09:35', checkedAt: at('09:40:02'), firstCheckedAt: at('09:40:01') }, last],
    recent: [{ ...last, checks: 2, expected: 2, onTime: 2, session: 'RUNNING' },
      { ...last, day: previous, through: '15:00', origin: 'HISTORY', checks: 1, expected: 48, onTime: 0, session: 'HISTORY' }] };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  window.history.replaceState({}, '', '/');
});

it('单独查询全账户报告，按收线和账户联动账本、回滚、恢复与行情链接', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValue(status());
  const view = render(<StrictMode><MinuteExecution {...props} /></StrictMode>);
  expect(await screen.findByText(/后续首笔入账 09:40:00/)).toBeVisible();
  expect(screen.getByText(/600000.*未成交.*委托过期/)).toBeVisible();
  expect(screen.getByText(/更新 12-28 09:40:02/)).toBeVisible();
  expect(screen.getByText('3 / 4')).toBeVisible();
  expect(screen.getByText('拦截缓存 1 只次')).toBeVisible();
  expect(api).toHaveBeenCalledTimes(1);
  expect(JSON.parse(String(api.mock.calls[0][1]?.body))).toEqual({ mode: 'minuteExecution', version: 1 });
  const first = screen.getByRole('button', { name: /^09:35 ·/ });
  fireEvent.keyDown(first, { key: 'ArrowRight' });
  const second = screen.getByRole('button', { name: /^09:40 ·/ });
  expect(second).toHaveFocus();
  expect(second).toHaveAttribute('aria-pressed', 'true');
  fireEvent.change(screen.getByLabelText('验收账户'), { target: { value: '91' } });
  expect(second).toHaveAttribute('aria-pressed', 'true');
  expect(window.location.search).toContain('acceptBook=91');
  expect(window.location.search).toContain('acceptAt=09%3A40');
  expect(screen.getByRole('link', { name: /逐轮行情/ })).toHaveAttribute('href',
    '?agentView=strategy&quantTab=alphaResearch&minuteDay=2026-12-28&minuteAt=09%3A40#minute-sources');
  expect(screen.getAllByText('无凭证')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: '查看 #91 账本' }));
  expect(props.onAccount).toHaveBeenCalledWith(91, day);
  fireEvent.click(screen.getByRole('button', { name: '下一异常' }));
  expect(first).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '逐户核对' }));
  fireEvent.click(screen.getByRole('button', { name: '#1' }));
  expect(screen.queryByText(/后续首笔入账/)).toBeNull();
  expect(screen.getByRole('button', { name: '下一异常' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '行情入口' }));
  expect(within(screen.getByRole('table', { name: /入口尝试/ })).getAllByText('56')).toHaveLength(3);
  expect(screen.getByText(/备用通过 1 只次/)).toBeVisible();
  view.unmount();
  expect(api.mock.calls[0][1]?.signal?.aborted).toBe(true);
});

it('历史收线链接可恢复，切换日期后取消旧请求，错误日期不能覆盖已选交易日', async () => {
  window.history.replaceState({}, '', '/?acceptBook=91&acceptAt=09%3A40');
  const api = vi.spyOn(client, 'api').mockResolvedValue(status());
  render(<MinuteExecution {...props} />);
  expect(await screen.findByRole('button', { name: '查看 #91 账本' })).toBeVisible();
  expect(screen.getByRole('button', { name: /^09:40 ·/ })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '验收记录' }));
  expect(screen.getByText('启用前')).toBeVisible();
  expect(screen.getByText(/尚无启用后已收盘的交易日样本/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: previous }));
  expect(await screen.findByRole('alert')).toHaveTextContent('读取失败');
  expect(window.location.search).toBe('?acceptDay=' + previous);
  expect(api.mock.calls[0][1]?.signal?.aborted).toBe(true);
  expect(JSON.parse(String(api.mock.calls[1][1]?.body))).toEqual({ mode: 'minuteExecution', date: previous, version: 1 });
  expect(screen.queryByText(/全账户 · 需复核/)).toBeNull();
});

it('按下次到期时间刷新，切到后台暂停并在返回前台时立刻重读，失败只展示已标明日期的旧报告', async () => {
  vi.useFakeTimers();
  const data = status();
  const api = vi.spyOn(client, 'api').mockResolvedValue(data);
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  const view = render(<MinuteExecution {...props} compact />);
  async function advance(ms: number) {
    await act(async () => vi.advanceTimersByTimeAsync(ms));
  }
  await advance(243999);
  expect(api).toHaveBeenCalledTimes(1);
  await advance(1);
  expect(api).toHaveBeenCalledTimes(2);
  hidden.mockReturnValue(true);
  fireEvent(document, new Event('visibilitychange'));
  await advance(600000);
  expect(api).toHaveBeenCalledTimes(2);
  hidden.mockReturnValue(false);
  api.mockRejectedValueOnce(new Error('internal details'));
  fireEvent(document, new Event('visibilitychange'));
  await advance(0);
  expect(api).toHaveBeenCalledTimes(3);
  expect(screen.getByRole('alert')).toHaveTextContent('保留 12-28 09:46:00 读取的旧报告');
  expect(screen.queryByText('internal details')).toBeNull();
  await advance(30000);
  expect(screen.queryByRole('alert')).toBeNull();
  view.unmount();
  await advance(600000);
  expect(api).toHaveBeenCalledTimes(4);
});

it('通过账本核对但有补验时，账户页不能报全天通过', async () => {
  const data = status();
  Object.assign(data.report!, { closed: true, through: '15:00', result: 'VERIFIED', session: 'CHECK_GAP' });
  Object.assign(data.recent[0], { through: '15:00', result: 'VERIFIED', session: 'CHECK_GAP', onTime: 46, expected: 48 });
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} compact />);
  expect(await screen.findByText('缺按时检查')).toBeVisible();
  expect(screen.getByText('按时检查 46 / 48 个窗口')).toBeVisible();
  expect(screen.queryByText('全天通过')).toBeNull();
});

it('漏验、补验可逐窗跳转，切换到无缺账的账户后仍显示自动验收缺口', async () => {
  const data = status();
  data.report!.findings = [];
  data.report!.result = 'PENDING';
  data.checks = [{ ...data.checks[1], origin: 'CATCH_UP', firstCheckedAt: at('09:46:03'), checkedAt: at('09:46:05') }];
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  const missing = await screen.findByRole('button', { name: /^09:35 ·.*缺单独检查记录/ });
  fireEvent.change(screen.getByLabelText('验收账户'), { target: { value: '1' } });
  expect(missing).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('按时检查 0 / 2 个窗口')).toBeVisible();
  expect(screen.getByText('2 个异常时点')).toBeVisible();
  expect(screen.getByText('已纳入后续累计报告')).toBeVisible();
  expect(screen.getByText('首次补验 12-28 09:46:03')).toBeVisible();
  expect(screen.queryByText('共享轮询')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '下一异常' }));
  expect(screen.getByRole('button', { name: /^09:40 ·.*补验/ })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText(/补验 12-28 09:46:03 · 更新 12-28 09:46:05/)).toBeVisible();
  expect(window.location.search).toContain('acceptAt=09%3A40');
});

it('盘中启用前到期的收线不会标为漏验，日期选项保留整日检查缺口', async () => {
  const data = status();
  data.activatedAt = at('09:40:00');
  data.checks = [data.checks[1]];
  Object.assign(data.recent[1], { origin: 'ON_TIME', result: 'VERIFIED', session: 'CHECK_GAP' });
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  expect(await screen.findByRole('button', { name: /^09:35 ·.*历史复核/ })).toBeVisible();
  expect(screen.getByRole('option', { name: previous + ' · 缺按时检查' })).toBeInTheDocument();
  expect(screen.queryByText(/缺单独检查记录/)).toBeNull();
  expect(screen.getByText('1 个异常时点')).toBeVisible();
});

it('只有下午的逐股证据时，上午的数量取齐仍提示缺证', async () => {
  const data = status();
  data.report!.coverage.push({ ...data.report!.coverage[0], period: 'PM' });
  data.report!.coverage[0].verifiedFull = 0;
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: '行情入口' }));
  const table = within(screen.getByRole('table', { name: '上下午行情覆盖' }));
  expect(table.getByRole('row', { name: /上午/ })).toHaveTextContent('缺逐股凭证');
  expect(table.getByRole('row', { name: /下午/ })).not.toHaveTextContent('缺逐股凭证');
});

it('单次请求挂起时超时取消，并保留下一次自动读取', async () => {
  vi.useFakeTimers();
  const api = vi.spyOn(client, 'api').mockImplementationOnce(() => new Promise(() => {})).mockResolvedValue(status());
  render(<MinuteExecution {...props} compact />);
  await act(async () => vi.advanceTimersByTimeAsync(20000));
  expect(api.mock.calls[0][1]?.signal?.aborted).toBe(true);
  expect(screen.getByRole('alert')).toHaveTextContent('读取失败');
  await act(async () => vi.advanceTimersByTimeAsync(30000));
  expect(api).toHaveBeenCalledTimes(2);
  expect(screen.getByText(/到期入账 3 \/ 4 次/)).toBeVisible();
});

it.each([
  ['OVERDUE', '验收逾期'], ['FAILED', '验收失败'], ['NOT_STARTED', '尚未启动'],
  ['NO_CALENDAR', '交易日历未确认'], ['UNREADABLE', '快照无法读取'],
])('任务状态 %s 与上次执行结论分开', async (code, label) => {
  const response = { ...status(), status: code, failure: code === 'FAILED'
    ? { at: at('09:46:00'), day, through: '09:40', type: 'ValueError' } : null };
  vi.spyOn(client, 'api').mockResolvedValue(response);
  render(<MinuteExecution {...props} compact />);
  expect(await screen.findByRole('alert')).toHaveTextContent(label);
  fireEvent.click(screen.getByRole('button', { name: '查看盘中验收' }));
  expect(props.open).toHaveBeenCalledOnce();
});

it('没有历史轮询凭证时区分处理经过、无计时和拦截为零', async () => {
  const data = status();
  data.report!.feed = null;
  data.report!.windows[0].gap = { previous: at('09:32:00'), next: at('09:42:00') };
  data.report!.windows[0].polls = 0;
  data.report!.windows[0].blocked = null;
  data.checks = [{ ...data.checks[1], origin: 'HISTORY' }];
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  await waitFor(() => expect(screen.getByText(/停顿原因未确认/)).toBeVisible());
  expect(screen.getByText(/验收服务启用前/)).toBeVisible();
  expect(screen.queryByText('按时检查')).toBeNull();
  expect(screen.queryByText(/缺单独检查记录/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '行情入口' }));
  expect(screen.getByText(/缓存拦截和入口耗时均无法核实/)).toBeVisible();
  expect(screen.queryByText(/拦截缓存 0 只次/)).toBeNull();
});
