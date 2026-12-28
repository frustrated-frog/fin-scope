import { StrictMode } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MinuteExecution } from './MinuteExecution';
import { gapClockNote, interruptionRanges } from './minuteInterruptions';
import { tradingPeriods, type ExecutionReport, type ExecutionStatus } from './minuteExecutionReport';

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

function orders() {
  const data = status();
  data.report!.orders = {
    source: 'CHECKPOINT', unreadablePoints: 0,
    blocks: [{ id: 1, at: '09:40', codes: ['600001', '600002'] }],
    rows: [
      { at: '09:35', id: 1, code: '600123', side: 'BUY', availableAt: at('09:35:00'), planAt: at('09:30:00'),
        windows: [{ at: '09:40', state: 'RECORDED' }, { at: '09:45', state: 'PENDING' }],
        outcome: 'FILLED', issue: null, quantity: 100, price: 14.7974, resultAt: '09:40' },
      { at: '09:40', id: 1, code: '600123', side: 'SELL', availableAt: at('09:40:11'),
        windows: [{ at: '09:50', state: 'PENDING' }], outcome: 'WAITING', issue: null },
      { at: '09:40', id: 91, code: '600123', side: 'BUY', availableAt: at('09:40:13'),
        windows: [], outcome: 'UNVERIFIED', issue: 'ORDER_CONFLICT' },
    ],
  };
  data.report!.findings.push({ at: '09:40', ids: [91], code: 'ORDER_CONFLICT', incomplete: true,
    count: 1, symbols: ['600123'] });
  return data;
}

it('逐笔委托按账户和收线联动，指定待截止时间不能跳到未来，拦截数量独立统计', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValue(orders());
  render(<MinuteExecution {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: '委托追踪 · 1 笔待核' }));
  expect(screen.getByRole('button', { name: '需复核 1' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('信号与结果不能唯一匹配')).toBeVisible();
  expect(window.location.search).toContain('acceptOrders=review');
  fireEvent.click(screen.getByRole('button', { name: '关联委托 1 笔' }));
  const table = () => within(screen.getByRole('table', { name: '逐笔委托追踪' }));
  expect(table().getByText(/100 股 × 14.7974 元/)).toBeVisible();
  expect(table().getByText('计划 12-28 09:30')).toBeVisible();
  expect(table().queryByRole('button', { name: '09:45' })).toBeNull();
  expect(window.location.search).toContain('acceptAt=09%3A35');
  fireEvent.click(table().getByRole('button', { name: '#1' }));
  fireEvent.click(table().getAllByRole('button', { name: '09:40' })[0]);
  expect(table().getByText('600123 · 卖出')).toBeVisible();
  expect(screen.getByText('#1 · 新发 2 笔 · 有成交 1 · 待截止 1')).toBeVisible();
  expect(screen.getByRole('button', { name: '09:40 关联 2' })).toHaveAttribute('aria-pressed', 'true');
  expect(window.location.search).toContain('acceptBook=1');
  expect(window.location.search).toContain('acceptOrders=related');
  fireEvent.click(screen.getByRole('button', { name: '发单前拦截 2 只次' }));
  expect(screen.getByRole('table', { name: '发单前拦截' })).toHaveTextContent('600001、600002');
  fireEvent.change(screen.getByLabelText('验收账户'), { target: { value: '91' } });
  expect(screen.getByText(/可读记录中没有因缺少完整撮合窗口/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '异常明细' }));
  expect(window.location.search).not.toContain('acceptOrders');
  expect(screen.getByLabelText('09:40 收线明细')).toHaveTextContent('信号与结果不能唯一匹配 1 笔');
  expect(api).toHaveBeenCalledTimes(1);
});

it('直达缺账收线可核对信号与恢复时点，同时披露按账本补查及缺证范围', async () => {
  const data = orders();
  const evidence = data.report!.orders!;
  evidence.source = 'LEDGER';
  evidence.unreadablePoints = 1;
  evidence.rows.push({ id: 91, at: '09:25', code: '600001', side: 'BUY', availableAt: at('09:25:02'),
    windows: [{ at: '09:35', state: 'MISSING', reason: 'NO_POLL' }], issue: 'ORDER_GAP',
    outcome: 'EXPIRED', resultAt: '09:40', nextAt: '09:40' });
  window.history.replaceState({}, '', '/?acceptBook=91&acceptAt=09%3A35&acceptOrders=related');
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  const table = await screen.findByRole('table', { name: '逐笔委托追踪' });
  expect(table).toHaveTextContent('09:35 无轮询记录');
  expect(table).toHaveTextContent('过期');
  expect(table).toHaveTextContent('恢复入账 09:40');
  expect(table).not.toHaveTextContent('600123');
  expect(screen.getByRole('alert')).toHaveTextContent('1 个账本点位缺证');
  expect(screen.getByText(/按原报告点位补查主账本/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '全部委托 2' }));
  expect(screen.getByRole('table', { name: '逐笔委托追踪' })).toHaveTextContent('600123');
  fireEvent.change(screen.getByLabelText('自动验收交易日'), { target: { value: previous } });
  expect(window.location.search).toBe('?acceptDay=' + previous);
  await screen.findByRole('alert');
});

it('旧报告没有委托证据时不把新发、过期和拦截显示为零', async () => {
  vi.spyOn(client, 'api').mockResolvedValue(status());
  render(<MinuteExecution {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: '委托追踪' }));
  expect(screen.getByText(/缺少委托明细/)).toBeVisible();
  expect(screen.queryByText(/新发 0 笔|关联委托 0 笔|拦截 0 只次/)).toBeNull();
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

function firstCheck() {
  const data = orders();
  const report = data.report!;
  report.through = '09:35';
  report.windows = [report.windows[0]];
  report.findings = report.findings.filter(f => f.at === '09:35');
  report.orders!.rows = [{ id: 1, at: '09:35', code: '600123', side: 'BUY', availableAt: at('09:35:00'),
    windows: [{ at: '09:40', state: 'PENDING' }], outcome: 'WAITING', issue: null }];
  report.orders!.blocks = [];
  data.checks = [data.checks[0]];
  return data;
}

it('同一账户从日内累计追到指定检查，保留选择且看不到后来的成交，返回时恢复结果', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(orders()).mockResolvedValueOnce(firstCheck())
    .mockResolvedValue(orders());
  render(<MinuteExecution {...props} />);
  fireEvent.change(await screen.findByLabelText('验收账户'), { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: /^(09:35) ·/ }));
  fireEvent.click(screen.getByRole('button', { name: '关联委托 1 笔' }));
  expect(screen.getByText(/100 股 × 14.7974 元/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '查看 09:35 检查存档' }));
  expect(screen.queryByText(/100 股 × 14.7974 元/)).toBeNull();
  expect(await screen.findByText(/此处仅展示截至 09:35/)).toBeVisible();
  expect(JSON.parse(String(api.mock.calls[1][1]?.body))).toEqual({
    mode: 'minuteExecution', version: 1, date: day, checkThrough: '09:35',
  });
  expect(window.location.search).toContain('acceptThrough=09%3A35');
  expect(screen.getByText('按时验收于 12-28 09:40:01')).toHaveAttribute('title', '最近保存 12-28 09:40:02');
  expect(screen.getByRole('table', { name: '逐笔委托追踪' })).toHaveTextContent('待截止');
  expect(screen.queryByRole('button', { name: /^09:40 ·/ })).toBeNull();
  expect(screen.getByTitle('09:40 不在所选检查范围内')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '返回当日最新' }));
  expect(await screen.findByText(/100 股 × 14.7974 元/)).toBeVisible();
  expect(screen.getByLabelText('验收账户')).toHaveValue('1');
  expect(window.location.search).toContain('acceptOrders=related');
  expect(window.location.search).not.toContain('acceptThrough');
  expect(screen.getByRole('button', { name: /^09:35 ·/ })).toHaveAttribute('aria-pressed', 'true');
});

it('同日指定检查缺失或误返回较晚报告时不回退展示其他收线', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(orders())
    .mockResolvedValueOnce({ ...orders(), checks: [], report: null }).mockResolvedValueOnce(firstCheck());
  window.history.replaceState({}, '', '/?acceptDay=' + day + '&acceptThrough=09%3A35');
  render(<MinuteExecution {...props} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('读取失败');
  expect(screen.queryByLabelText('分时执行核对')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '重新读取' }));
  expect(await screen.findByText(/09:35 没有可用的单独检查记录/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '刷新报告' }));
  expect(await screen.findByText(/此处仅展示截至 09:35/)).toBeVisible();
  expect(api).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole('button', { name: /检查存档/ })).toBeNull();
});

const past = '2026-12-09';

function earlier() {
  const data = orders();
  data.checks = [];
  data.pastDays = [past];
  Object.assign(data.report!, { day: past, session: 'HISTORY', closed: true, through: '15:00', reconstructed: true });
  data.report!.windows = tradingPeriods.flat().map(at => ({ ...data.report!.windows[1], at }));
  const proof = data.report!.orders!;
  proof.source = 'LEDGER';
  proof.rows = [{ id: 1, at: '09:35', availableAt: past + 'T09:35:08+08:00', windows: [{ at: '09:45', state: 'RECORDED' }],
    side: 'SELL', code: '001209', issue: null, outcome: 'REPLACED', resultAt: '09:40' }];
  return data;
}

it('启用前只读复核按需加载且不产生漏验提示、原报告或按时记录，可一键返回最新', async () => {
  const live = { ...status(), pastDays: [past] };
  const api = vi.spyOn(client, 'api').mockResolvedValueOnce(live).mockResolvedValueOnce(earlier()).mockResolvedValue(live);
  render(<MinuteExecution {...props} />);
  expect(await screen.findByRole('option', { name: past + ' · 账本复核' })).toBeInTheDocument();
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText('自动验收交易日'), { target: { value: past } });
  expect(await screen.findByText(/本次按留存证据计算/)).toBeVisible();
  expect(screen.getByText('按账本复核于 12-28 09:46:00')).toBeVisible();
  expect(screen.queryByText(/缺单独检查记录|按时检查|全天通过/)).toBeNull();
  expect(screen.queryByRole('button', { name: /检查存档/ })).toBeNull();
  expect(JSON.parse(String(api.mock.calls[1][1]?.body))).toEqual({ version: 1, date: past, mode: 'minuteExecution' });
  fireEvent.click(screen.getByRole('button', { name: '委托追踪' }));
  expect(screen.getByRole('table', { name: '逐笔委托追踪' })).toHaveTextContent('原计划已被替换');
  expect(screen.getByText('撮合前被替换')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /^09:45 ·/ }));
  expect(screen.getByRole('button', { name: '关联委托 0 笔' })).toBeVisible();
  expect(screen.getByText(/按当日留存的账本复核/)).toBeVisible();
  expect(screen.queryByText(/按原报告点位/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '验收记录' }));
  expect(screen.getByText(/另有 1 天可按账本复核/)).toBeVisible();
  expect(screen.getByRole('table', { name: '最近交易日验收' })).not.toHaveTextContent(past);
  fireEvent.click(screen.getByRole('button', { name: /最新 2026-12-28/ }));
  expect(await screen.findByText('按时检查 2 / 2 个窗口')).toBeVisible();
  expect(window.location.search).toBe('');
});

it.each(['current', 'unsaved', 'unknown', 'live', 'saved', 'partial'])('历史复核不能替代真实缺失的检查或混入验收记录 · %s', async kind => {
  const data = earlier();
  if (kind === 'current') {
    data.activatedAt = past + 'T09:30:00+08:00';
  } else if (kind === 'unsaved') {
    data.report!.reconstructed = false;
  } else if (kind === 'unknown') {
    data.pastDays = [];
  } else if (kind === 'live') {
    data.report!.session = 'VERIFIED';
  } else if (kind === 'partial') {
    data.report!.windows.pop();
  } else {
    data.checks = status().checks;
  }
  vi.spyOn(client, 'api').mockResolvedValue(data);
  window.history.replaceState({}, '', '/?acceptDay=' + past);
  render(<MinuteExecution {...props} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('读取失败');
  expect(screen.queryByLabelText('分时执行核对')).toBeNull();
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

function interrupted() {
  const data = status();
  const report = data.report!;
  const closes = tradingPeriods.flat();
  Object.assign(report, { through: '15:00', closed: true, session: 'REVIEW', findings: [] });
  report.windows = closes.map(clock => clock < '13:55' ? { ...report.windows[1], at: clock }
    : { ...report.windows[1], at: clock, points: [], archived: [], best: null, sharedFull: null,
        polls: 0, tracked: 0, reconciled: 0, gap: { previous: at('13:53:32.950393') } });
  const saved = at('15:14:08.922937');
  data.asOf = at('15:15:00');
  data.checks = closes.filter(t => t <= '13:45').map(through => ({ ...data.checks[1], through }));
  data.checks.push({ ...data.checks[1], through: '15:00', origin: 'CATCH_UP', checkedAt: saved, firstCheckedAt: saved });
  return data;
}

it('分别定位无轮询、缺独立验收与补验，缺账按所选账户计算，保持原检查记录', async () => {
  const data = interrupted();
  const api = vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<MinuteExecution {...props} />);
  const runs = within(await screen.findByRole('group', { name: '轮询和验收缺口' }));
  expect(runs.getAllByRole('button')).toHaveLength(3);
  fireEvent.click(runs.getByRole('button', { name: '无行情轮询 13:55–15:00 · 14 个时点 · 缺账 28 次' }));
  expect(screen.getByLabelText('13:55 收线明细')).toHaveTextContent('缺休眠计时，停顿原因未确认');
  expect(window.location.search).toContain('acceptAt=13%3A55');
  fireEvent.change(screen.getByLabelText('验收账户'), { target: { value: '91' } });
  expect(runs.getByRole('button', { name: /无行情轮询.*缺账 14 次/ })).toBeVisible();
  fireEvent.click(runs.getByRole('button', { name: '缺单独检查 13:50–14:55 · 14 个时点' }));
  expect(screen.getByLabelText('13:50 收线明细')).toHaveTextContent('1 轮 · 留存 1 轮');
  expect(window.location.search).toContain('acceptBook=91');
  expect(window.location.search).toContain('acceptAt=13%3A50');
  fireEvent.click(runs.getByRole('button', { name: '补验 15:00 · 15:14:08 记录' }));
  expect(screen.getByLabelText('15:00 收线明细')).toHaveTextContent('无轮询记录');
  expect(screen.getByRole('button', { name: '查看 15:00 检查存档' })).toBeVisible();
  expect(api).toHaveBeenCalledTimes(1);
});

it('不能跨午休、无样本和缺失的时点合并，已入账的账户不重复计入缺账', () => {
  const slot = interrupted().report!.windows[47];
  const windows = ['11:25', '11:30', '13:05', '13:10', '13:15', '13:25'].map(t =>
    ({ ...slot, at: t, points: t === '11:25' ? [1] : [], due: t === '13:10' ? [91] : [1, 91] }));
  const ranges = interruptionRanges(windows, 1, new Map());
  expect(ranges.map(r => [r.first, r.last, r.missing])).toEqual([
    ['11:25', '11:30', 1], ['13:05', '13:05', 1], ['13:15', '13:15', 1], ['13:25', '13:25', 1],
  ]);
  expect(interruptionRanges(windows, 0, new Map()).map(r => r.missing)).toEqual([3, 5, 2]);
});

it('收盘实测只展示整段时长，零休眠与缺少计时区分，优先使用真实后续轮询', () => {
  const data = interrupted();
  const report = data.report!;
  const slot = report.windows[34];
  const last = data.checks[data.checks.length - 1];
  const note = () => gapClockNote(data, report, slot);
  last.closingClock = { lastPollAt: slot.gap!.previous!, capturedAt: at('15:14:08.923'), suspendedMs: 0 };
  last.checkedAt = at('15:14:09');
  expect(note()).toContain('至 15:14:08 验收采样，实测休眠共 0 秒（含休市时段，无法按收线拆分）');
  last.closingClock.suspendedMs = 4_800_000;
  expect(note()).toContain('实测休眠共 4800 秒');
  slot.gap!.next = at('14:00:16');
  expect(note()).toContain('缺休眠计时');
  slot.gap!.suspendedMs = 25_145;
  expect(note()).toBe('两轮之间实测休眠 25.145 秒');
});

it('下午报告利用上午独立检查记录，不能挪用收盘计时或在历史复核中显示', () => {
  const data = interrupted();
  const report = data.report!;
  const slot = report.windows[23];
  const morning = data.checks[23];
  Object.assign(slot, { polls: 0, gap: { previous: at('11:26:44') } });
  morning.checkedAt = at('11:35:11');
  morning.closingClock = { lastPollAt: slot.gap!.previous!, capturedAt: at('11:35:10'), suspendedMs: 30_000 };
  report.closingClock = { lastPollAt: at('13:53:32'), capturedAt: at('15:14:08'), suspendedMs: 3_000_000 };
  expect(gapClockNote(data, report, slot)).toContain('至 11:35:10 验收采样，实测休眠共 30 秒');
  morning.origin = 'HISTORY';
  expect(gapClockNote(data, report, slot)).toContain('缺休眠计时');
});

it.each([
  { suspendedMs: -1 }, { suspendedMs: 5_000_000 }, { suspendedMs: NaN }, { suspendedMs: 1.1 },
  { capturedAt: at('15:04:59') }, { capturedAt: at('15:14:11') }, { capturedAt: 'invalid' },
  { capturedAt: previous + 'T15:14:06+08:00' }, { lastPollAt: at('13:53:31') },
])('计时与轮询、时间或存档边界矛盾时保留未知 %o', fields => {
  const data = interrupted();
  const report = data.report!;
  const slot = report.windows[34];
  data.checks[data.checks.length - 1].closingClock = {
    lastPollAt: slot.gap!.previous!, capturedAt: at('15:14:07'), suspendedMs: 800, ...fields,
  };
  expect(gapClockNote(data, report, slot)).toContain('缺休眠计时');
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
