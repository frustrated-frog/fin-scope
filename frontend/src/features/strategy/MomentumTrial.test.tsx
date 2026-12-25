import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MomentumTrial, type MomentumReport } from './MomentumTrial';

const props = { version: 37, day: '', tick: 0, linked: true };

function sample(): MomentumReport {
  const first = '2026-12-07';
  const end = '2026-12-25';
  const at = end + 'T09:45:00+08:00';
  const hold = {
    opening: 10000, closing: 9900, pnl: -100, net: -.01, beforeFees: -90, fees: 10, drawdown: .02,
    fills: 2, earlySells: 0, repurchases: 1, stocks: { '600715': -100 }, openingMarks: { '600715': 2100 },
    closingMarks: { '600715': 2000 }, trades: [
      { at, code: '600715', side: 'SELL' as const, quantity: 100, price: 20, fee: 5, early: false },
      { at: end + 'T10:00:00+08:00', code: '600715', side: 'BUY' as const, quantity: 100, price: 19.9, fee: 5, early: false },
    ],
  };
  const lock = { ...hold, pnl: -60, net: -.006, closing: 9940, beforeFees: -55, fees: 5, repurchases: 0,
    stocks: { '000823': -10, '600715': -50 }, fills: 1, trades: hold.trades.slice(0, 1) };
  const early = { ...lock, earlySells: 1, trades: [{ ...lock.trades[0], early: true }] };
  const period = {
    after: null, first, end, benchmark: -.018, observed: 612, expected: 720, partial: 7, missingDays: [],
    missingCloses: ['2026-12-22'], arms: { original: hold, hold, early, lock, both: early },
  };
  return {
    version: 37, symbols: 18, capital: 10000, createdAt: '2026-12-25T20:15:59+08:00', fingerprint: 'abcdef12345678',
    schedule: ['2026-12-28', '2026-12-29'],
    history: [period, { ...period, after: '2026-12-21', first: '2026-12-22', end: '2026-12-24',
      arms: { ...period.arms, lock: hold } }],
    observation: { elapsed: 0, periods: [], reason: '等待登记后的首个收盘' },
  };
}

it('按需读取，切换规则、证券和三日窗口时同步更新损益与逐笔成交', async () => {
  const api = vi.spyOn(client, 'api').mockResolvedValue(sample());
  render(<MomentumTrial {...props} linked={false} />);
  expect(api).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /查看动量实验/ }));
  expect(await screen.findByText('缺收盘 2026-12-22')).toBeVisible();
  expect(JSON.parse(api.mock.calls[0][1]?.body as string)).toEqual({ version: 37, mode: 'momentumTrial' });
  expect(screen.getByText('五分钟快照 612/720')).toBeVisible();
  expect(screen.getByText('行情不全 7 个时点')).toBeVisible();
  expect(screen.getByText(/扣费前差额/)).toHaveTextContent('+35.00');
  expect(screen.getByText(/费用节省/)).toHaveTextContent('+5.00');
  expect(screen.getByText(/净损益差 /)).toHaveTextContent('+40.00');
  const trades = screen.getByRole('table', { name: '最短持有两日600715成交' });
  expect(within(trades).getByText('19.9000')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '000823' }));
  expect(screen.getByText(/其余证券差额合计/)).toHaveTextContent('+50.00');
  expect(screen.getAllByText('区间内无成交')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: '亏损提前退出' }));
  expect(screen.getByText('提前卖')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '当日禁止买回' }));
  fireEvent.change(screen.getByLabelText('动量复验区间'), { target: { value: '1' } });
  expect(screen.getByText(/净损益差 /)).toHaveTextContent('净损益差 0.00 元');
  expect(screen.getByText(/三交易日窗口可能重叠/)).toBeVisible();
  expect(screen.getByText(/2026-12-24 15:00/)).toBeVisible();
});

it('登记后无收盘时隐藏历史结果，刷新后只展示当期样本', async () => {
  const current = sample();
  current.observation = { elapsed: 1, periods: [{ ...current.history[0], end: current.schedule[0], observed: 47, expected: 48 }] };
  vi.spyOn(client, 'api').mockResolvedValueOnce(sample()).mockResolvedValueOnce(current);
  const view = render(<MomentumTrial {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: /登记后观察 0\/2/ }));
  expect(screen.getByText('等待登记后的首个收盘')).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.queryByRole('combobox')).toBeNull();
  view.rerender(<MomentumTrial {...props} tick={1} />);
  fireEvent.click(await screen.findByRole('button', { name: /登记后观察 1\/2/ }));
  expect(screen.getByText('五分钟快照 47/48')).toBeVisible();
  expect(screen.queryByText('五分钟快照 612/720')).toBeNull();
});

it('查看旧日期时撤销旧请求，错误允许重试，未登记时保留原因', async () => {
  const api = vi.spyOn(client, 'api').mockImplementationOnce(() => new Promise(() => {}))
    .mockRejectedValueOnce(new Error('复验读取超时')).mockResolvedValueOnce({ reason: '所选日期尚未登记动量复验' });
  const view = render(<MomentumTrial {...props} />);
  const signal = api.mock.calls[0][1]?.signal;
  view.rerender(<MomentumTrial {...props} day="2026-12-21" />);
  expect(signal?.aborted).toBe(true);
  expect(await screen.findByRole('alert')).toHaveTextContent('复验读取超时');
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(await screen.findByText('所选日期尚未登记动量复验')).toBeVisible();
  expect(JSON.parse(api.mock.calls[2][1]?.body as string).date).toBe('2026-12-21');
  expect(screen.queryByRole('table')).toBeNull();
});
