import { StrictMode } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { useAlphaCatalog } from './alphaCatalog';
import { AlphaResearch } from './AlphaResearch';
import { readAlphaReport } from './alphaReportRead';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.history.replaceState({}, '', '/');
});

it('严格模式丢弃的首轮不发请求，登记、研究和指定交易日只各读取一次', async () => {
  window.history.replaceState({}, '', '/?minuteDay=2026-12-09&proposalDay=2026-12-02#minute-sources');
  const api = vi.spyOn(client, 'api').mockImplementation(() => new Promise(() => {}));
  function Desk() {
    useAlphaCatalog();
    return <AlphaResearch onAccounts={vi.fn()} />;
  }
  const view = render(<StrictMode><Desk /></StrictMode>);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
  const bodies = api.mock.calls.map(([, request]) => JSON.parse(String(request?.body)));
  expect(bodies).toEqual(expect.arrayContaining([
    { mode: 'alphaRegistry', version: 1 },
    { mode: 'alphaResearch', version: 1, date: '2026-12-02' },
    { mode: 'minuteSources', version: 1, date: '2026-12-09' },
  ]));
  view.unmount();
  expect(api.mock.calls.every(([, request]) => request?.signal?.aborted)).toBe(true);
});

it.each([0, 12])('行情样本有 %d 条时区分缺少快照和未发生修订', async bars => {
  vi.spyOn(client, 'api').mockResolvedValue({
    dates: [], accounts: [], status: {}, existingStudies: [{
      key: '1', title: '动量', start: '2026-11-25', end: '2026-12-03',
      arms: [{ label: '原规则', net: 0, fees: 0, fills: 0, benchmark: 0 }],
    }],
    minuteAudit: {
      day: '2026-12-04', polls: { runs: 0 }, missing: [], missed: [],
      snapshots: bars ? 2 : 0, incomplete: bars ? 0 : 34,
      quoteVersions: { bars, priceRevisions: 0, volumeRevisions: 0 },
    },
  });
  render(<AlphaResearch onAccounts={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: /查看复验明细/ }));
  fireEvent.click(screen.getByText('分钟执行核验 · 2026-12-04'));
  if (bars) {
    expect(screen.getByText(/价格后来变动 0 条，成交量变动 0 条/)).toBeVisible();
    expect(screen.queryByText(/无法判断价格/)).toBeNull();
  } else {
    expect(screen.getByText(/无法判断价格和成交量是否发生修订/)).toBeVisible();
    expect(screen.getByText(/34 个账本点位缺少完整输入/)).toBeVisible();
    expect(screen.queryByText(/价格后来变动 0 条/)).toBeNull();
  }
});

it.each([0, 502, 503, 504])('短暂错误 %d 后只重读同一个只读查询', async status => {
  vi.useFakeTimers();
  const api = vi.spyOn(client, 'api').mockRejectedValueOnce(new client.ApiError(status, '中断'))
    .mockResolvedValueOnce({ rows: [1] });
  const pending = readAlphaReport({ mode: 'alphaResearch', researchJob: 17 }, new AbortController().signal);
  await vi.advanceTimersByTimeAsync(999);
  expect(api).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(await pending).toEqual({ rows: [1] });
  expect(api.mock.calls[1]).toEqual(api.mock.calls[0]);
  expect(JSON.parse(String(api.mock.calls[1][1]?.body))).toEqual({ mode: 'alphaResearch', researchJob: 17, version: 1 });
});

it('切换日期取消待重试的查询，清理计时器', async () => {
  vi.useFakeTimers();
  const api = vi.spyOn(client, 'api').mockRejectedValue(new client.ApiError(502, '中断'));
  const ctrl = new AbortController();
  const pending = readAlphaReport({ mode: 'minuteSources', date: '2026-12-25' }, ctrl.signal);
  await vi.advanceTimersByTimeAsync(100);
  ctrl.abort();
  await expect(pending).rejects.toHaveProperty('name', 'AbortError');
  expect(vi.getTimerCount()).toBe(0);
  expect(api).toHaveBeenCalledTimes(1);
});

it.each([[400, 1], [422, 1], [502, 2]])('错误 %d 最多请求 %d 次，失败交回页面', async (status, count) => {
  vi.useFakeTimers();
  const error = new client.ApiError(status, '失败');
  const api = vi.spyOn(client, 'api').mockRejectedValue(error);
  const done = expect(readAlphaReport({ mode: 'alphaRegistry' }, new AbortController().signal)).rejects.toBe(error);
  await vi.advanceTimersByTimeAsync(5000);
  await done;
  expect(api).toHaveBeenCalledTimes(count);
});
