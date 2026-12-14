import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { OpportunityTerminal } from './OpportunityTerminal';
import { AccountRanking } from './AccountRanking';
vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
beforeEach(() => vi.resetAllMocks());
it('filters frozen opportunities and separates experimental advice and fills', async () => {
  vi.mocked(api).mockResolvedValue({
    day: '2026-12-03',
    dates: ['2026-12-03'],
    accounts: [{ id: 'A06/rev2', title: '两日反转' }],
    history: { metrics: [], events: [] },
    frames: {},
    reversal: [],
    rows: [
      { account: 'A06/rev2', name: '候选甲', code: '000001', stage: '新增机会' },
      {
        account: 'A06/rev2',
        name: '委托乙',
        code: '000002',
        stage: '等待入场',
        order: { side: 'BUY', maxShares: 100 },
      },
    ],
  });
  render(<OpportunityTerminal />);
  fireEvent.click(await screen.findByRole('button', { name: /等待入场/ }));
  expect(screen.queryByRole('button', { name: /候选甲/ })).toBeNull();
  expect(screen.getByText(/尚无成交记录/)).toBeVisible();
  expect(screen.getByText(/买入 · 100 股/)).toBeVisible();
});
it('绩效和筛选计数只包含当前分组账户', async () => {
  vi.mocked(api).mockResolvedValue({ dates: [], end: '2026-12-11', rows: [
    { id: 'paper/51', title: '探索主策略', state: 'RUNNING', days: 0, reason: '缺少收盘' },
    { id: 'paper/49', title: '核心主策略', state: 'RUNNING', days: 0, reason: '缺少收盘' },
  ] });
  render(<AccountRanking scope={new Map([['paper/51', '2026-12-14']])} onOpen={vi.fn()} onChange={vi.fn()} />);
  expect(await screen.findByText(/探索主策略/)).toBeVisible();
  expect(screen.queryByText(/核心主策略/)).toBeNull();
  expect(screen.getByText('所选区间早于开户日 2026-12-14')).toBeVisible();
  expect(screen.getByRole('button', { name: '全部 1' })).toBeVisible();
});

it('requires explicit confirmation before altering a running account', async () => {
  vi.mocked(api).mockResolvedValue({
    dates: [],
    rows: [{ id: 'A07/event', title: '事件账户', state: 'OPENED', days: 0, reason: '缺少收盘' }],
  });
  render(<AccountRanking onOpen={vi.fn()} onChange={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: '切换至 V2' }));
  fireEvent.click(screen.getByText('取消'));
  expect(vi.mocked(api)).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText('暂停'));
  fireEvent.click(screen.getByText('确认操作'));
  await waitFor(() =>
    expect(vi.mocked(api).mock.calls.some(([, v]) => String(v?.body).includes('"action":"PAUSED"'))).toBe(
      true,
    ),
  );
});

it('switches the portfolio and signal evidence together between holdout and development', async () => {
  const batch = {
    version: 'V1',
    days: 27,
    capital: 10000,
    fees: 100,
    fills: 4,
    dd: 0.02,
    excess: 0,
    timing: { complete: true, buckets: { 隔夜: -0.03 } },
  };
  vi.mocked(api).mockResolvedValue({
    accounts: [],
    dates: [],
    frames: {},
    rows: [],
    history: {},
    reversal: [],
    comparison: [
      { ...batch, phase: '开发', net: -0.05 },
      { ...batch, phase: '检验', net: 0.18 },
    ],
    sessionResearch: {
      families: [{ phase: '检验', key: 'A11', days: 26, priced: 78, selected: 78, net: -0.013 }],
    },
  });
  render(<OpportunityTerminal />);
  expect(await screen.findByText('18.00%')).toBeVisible();
  expect(screen.getByText('A11 · 隔夜与盘中收益')).toBeVisible();
  fireEvent.change(screen.getByLabelText('研究分期'), { target: { value: '开发' } });
  expect(screen.getByText('-5.00%')).toBeVisible();
  expect(screen.queryByText('A11 · 隔夜与盘中收益')).toBeNull();
});

it('requests independent events by default and lets the reader inspect original reports', async () => {
  vi.mocked(api).mockImplementation(async (_url, opts) => {
    const req = JSON.parse(String(opts?.body));
    if (req.mode === 'eventPopulation') {
      return {
        total: 1,
        items: [
          { id: '1', kind: '合同订单', title: req.economic ? '同一合同' : '首发报道', at: '2026-12-01' },
        ],
      };
    }
    return {
      accounts: [],
      dates: [],
      frames: {},
      rows: [],
      history: {},
      reversal: [],
      eventCount: 3,
      economicSummary: { reports: 3, groups: 1, projected: 0, annual: 0 },
    };
  });
  render(<OpportunityTerminal />);
  const summary = await screen.findByText('检索全部 3 条事件');
  const details = summary.closest('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  expect(await screen.findByText('同一合同')).toBeVisible();
  fireEvent.change(screen.getByLabelText('事件统计口径'), { target: { value: 'reports' } });
  expect(await screen.findByText('首发报道')).toBeVisible();
});

it('compares the same closes, locates fee losses and opens the selected account on its last mark', async () => {
  const dates = ['2026-12-04','2026-12-07','2026-12-08','2026-12-09','2026-12-10','2026-12-11'];
  const onOpen = vi.fn();
  const data = { dates, days: dates, start: dates[0], end: dates[5], benchmark: -.001, rows: [
    { id: 'paper/1', title: '趋势', release: '#1', days: 6, state: 'RUNNING', last: dates[5],
      net: -.002, beforeFees: .003, excess: -.001, fees: 50, feeRate: .005, equity: [10000,10000,10010,10030,9950,9980] },
    { id: 'A03/fixed', title: '低波', state: 'RUNNING', days: 5, reason: '缺少收盘', resumeFrom: dates[1] },
    { id: 'paper/2', title: '空仓', state: 'RUNNING', days: 6, net: 0, weight: 0, excess: .001 },
  ] };
  vi.mocked(api).mockResolvedValue(data);
  render(<AccountRanking onOpen={onOpen} onChange={vi.fn()}/>);
  expect(await screen.findByText(/跑赢账户中 1 户各日收盘均空仓/)).toBeVisible();
  expect(screen.getByRole('button', { name: '盈利且跑赢 0' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /扣费转亏 1/ }));
  expect(screen.queryByText(/低波/)).toBeNull();
  expect(screen.getByText('+0.30%')).toBeVisible();
  expect(screen.getByText('-0.20%')).toBeVisible();
  fireEvent.click(screen.getByText(/趋势/));
  expect(onOpen).toHaveBeenCalledWith('paper/1', dates[5]);
  fireEvent.click(screen.getByRole('button', { name: /暂不可比 1/ }));
  fireEvent.click(screen.getByText(/全表从 12-07/));
  await waitFor(() => expect(JSON.parse(String(vi.mocked(api).mock.calls.slice(-1)[0]?.[1]?.body)))
    .toMatchObject({ mode: 'accountRanking', date: dates[5], compareDate: dates[1] }));
  fireEvent.click(await screen.findByRole('button', { name: '3 日' }));
  await waitFor(() => expect(JSON.parse(String(vi.mocked(api).mock.calls.slice(-1)[0]?.[1]?.body)))
    .toMatchObject({ date: dates[5], compareDate: dates[2] }));
});
