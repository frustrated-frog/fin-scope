import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { RegimeReview } from './RegimeReview';

const query = { job: 63, family: 'DISCLOSURE', phase: 'development', source: 'daily' } as const;

function report() {
  const control = { fees: 0, fills: 0, count: 0, orders: [] };
  const strategy = { fees: 5, fills: 1, count: 1,
    orders: [{ code: '600001', action: '成交', side: 'BUY', price: 10, quantity: 100, fee: 5 }] };
  const values = { main: .015, peer: 0, benchmark: .02, gap: .015, excess: -.005 };
  const entry = { ...values, signal: '2026-11-02', day: '2026-11-03', trend: '震荡', rotation: '全部更替',
    breadth: .41, index20: -.012, covered: 200, universe: 250, sectors: 18, previousLeaders: ['食品'],
    leaders: ['银行'], capturedAt: '2026-11-06T18:00:00+08:00', reconstructed: true, strategy, control, changed: true };
  const group = { ...values, strategy, control, days: 1, positive: 1, changed: 1, bestDay: entry.day,
    expired: 0, withoutBest: null, meanGap: .015, reason: '不足 10 日' };
  const unknown = { ...group, label: '资料不足', reason: '缺少可核验的环境资料' };
  return { ...query, base: entry.signal, end: '2026-11-04', opening: [10000, 10000], band: .02, minimum: 10,
    groups: { trend: [{ ...group, label: '震荡' }, { label: '上涨', days: 0, reason: '区间内没有这类交易日' }, unknown],
      rotation: [{ ...group, label: '全部更替' }, unknown] },
    rows: [entry, { ...entry, signal: entry.day, day: '2026-11-04', trend: '资料不足', rotation: '资料不足',
      reason: '收盘环境未归档或尚不可用', reconstructed: false, capturedAt: undefined }],
    total: { ...group, label: '全部', days: 2, main: .03, gap: .03, benchmark: .04, excess: -.01, withoutBest: .015 } };
}

afterEach(() => { vi.restoreAllMocks(); });

it('uses one selected book for both axes and drills down to the previous close and orders', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValue(report());
  const onPhase = vi.fn();
  const onForward = vi.fn();
  render(<RegimeReview {...query} onPhase={onPhase} onForward={onForward} />);
  const table = await screen.findByRole('table', { name: '市场趋势贡献' });
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    mode: 'alphaRegimes', version: 1, researchFamily: query.family, researchJob: 63,
    trialPhase: 'development', trialSource: 'daily',
  });
  expect(within(table).getByText('区间内没有这类交易日')).toBeVisible();
  expect(within(table).getByText('-1.00')).toBeVisible();
  expect(screen.getByText(/环境事后补建 1 日/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /资料不足/ }));
  expect(screen.getByText('收盘环境未归档或尚不可用')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '行业轮动' }));
  expect(screen.queryByLabelText('环境逐日核对')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /全部更替/ }));
  expect(screen.getByText(/五日前 食品/)).toHaveTextContent('当期前五 银行');
  expect(screen.getByText('2026-11-02 收盘')).toBeVisible();
  expect(screen.getByText(/600001 买入/)).toHaveTextContent('100 股 × 10 元');
  fireEvent.click(screen.getByRole('button', { name: '全部 +' }));
  expect(screen.getByLabelText('组内估值日')).toHaveValue('1');
  fireEvent.click(screen.getByRole('button', { name: '定位最佳日' }));
  expect(screen.getByLabelText('组内估值日')).toHaveValue('0');
  fireEvent.click(screen.getByRole('button', { name: '留出段' }));
  fireEvent.click(screen.getByRole('button', { name: '配对模拟' }));
  expect(onPhase).toHaveBeenCalledWith('holdout');
  expect(onForward).toHaveBeenCalledOnce();
  expect(request).toHaveBeenCalledOnce();
});

it('cancels the previous phase, rejects cross-book results and retains the reason from the ledger', async () => {
  const request = vi.spyOn(client, 'api').mockReturnValueOnce(new Promise<never>(() => {}))
    .mockResolvedValueOnce(report())
    .mockResolvedValueOnce({ ...query, source: 'forward', reason: '公司权益待核' })
    .mockResolvedValueOnce({ ...report(), source: 'forward' });
  const view = render(<RegimeReview {...query} onPhase={vi.fn()} />);
  const signal = request.mock.calls[0][1]?.signal;
  view.rerender(<RegimeReview {...query} source="forward" settled="2026-11-03" onPhase={vi.fn()} />);
  expect(signal?.aborted).toBe(true);
  expect(await screen.findByText(/与所选研究不匹配/)).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  fireEvent.click(screen.getByText('重新读取'));
  expect(await screen.findByText(/公司权益待核/)).toBeVisible();
  view.rerender(<RegimeReview {...query} source="forward" settled="2026-11-04" onPhase={vi.fn()} />);
  expect(await screen.findByText(/最近共同结算/)).toBeVisible();
  expect(request).toHaveBeenCalledTimes(4);
});
