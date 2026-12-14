import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { CrossSectionResearch } from './CrossSectionResearch';
import { DatedStockSelection, type Selection } from './DatedStockSelection';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));

it('按冻结规则展示行业组合、补数结果和实际配置方式', () => {
  const selection: Selection = {
    mode: 'MARKET_MINUTE', names: { A: '样本甲' },
    rule: { filters: [], count: 2, descending: true, rankBy: 'cap', industryRelative: true,
      factors: [{ field: 'roe', weight: 2 }, { field: 'pb', weight: -1 }] },
    sessions: { '2026-12-09': { universe: 60, candidates: ['A', 'B'], ready: ['A'], supplemented: 1,
      minuteGaps: { PRICE_CONFLICT: 1 }, weights: { A: .2 },
      allocations: [{ method: 'RISK_PARITY', horizon: 5, intervals: 12, sizing: {
        asOf: '2026-12-09', base: .8, target: .2, binding: 'TARGET', indexReturn20: -.012,
        heldVolatility: 0, targetVolatility: .6, annualVolatility: .15, netEdge: null,
      } }, null] } },
  };
  const view = render(<DatedStockSelection selection={selection} />);
  expect(screen.getByText(/行业内百分位/)).toHaveTextContent('ROE × 2、市净率 × -1');
  expect(screen.getByText(/其中补齐/)).toHaveTextContent('价格冲突 1 只');
  expect(screen.getByText(/风险平价/)).toHaveTextContent('12 个不重叠区间');
  expect(screen.getByLabelText('动态仓位决策')).toHaveTextContent('80.0% → 20.0%');
  expect(screen.getByLabelText('动态仓位决策')).toHaveTextContent('拟持组合波动偏高');
  expect(screen.getByLabelText('动态仓位决策')).toHaveTextContent('-1.20%');
  expect(screen.queryByText(/预计扣费收益/)).toBeNull();
  expect(screen.getByText('20.0%')).toBeInTheDocument();
  view.rerender(<DatedStockSelection selection={{ ...selection, mode: 'MARKET_DAILY',
    rule: { filters: [], count: 2, descending: false, rankBy: 'cap' } }} />);
  expect(screen.getByText(/总市值升序/)).toHaveTextContent('日线直接回测');
  expect(screen.queryByText(/其中补齐/)).toBeNull();
});

it('收起时保留双方排名靠后的目标和池外持仓，不更改初筛名次', () => {
  const codes = Array.from({length: 15}, (_, i) => String(i + 1));
  render(<DatedStockSelection selection={{ mode: 'MARKET_DAILY',
    rule: { filters: [], count: 15, descending: true, rankBy: 'cap' },
    sessions: { '2026-12-09': { universe: 100, candidates: codes, ready: codes,
      weights: { '14': .24, '16': .05 }, control: { '15': .21 } } },
    names: { '11': '候选甲', '14': '策略乙', '15': '对照丙' } }} />);
  expect(screen.queryByText('候选甲')).toBeNull();
  const row = screen.getByText('策略乙').closest('tr');
  expect(row?.cells[0]).toHaveTextContent(/^14$/);
  expect(row?.cells[2]).toHaveTextContent('24.0%');
  expect(screen.getByText('对照丙').closest('tr')).toHaveTextContent('21.0%');
  expect(screen.getByText('池外持仓').closest('tr')).toHaveTextContent('5.0%');
  fireEvent.click(screen.getByRole('button', { name: '查看全部 15 只' }));
  expect(screen.getByText('候选甲')).toBeVisible();
  expect(screen.getAllByText('池外持仓')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '收起名单' }));
  expect(screen.queryByText('候选甲')).toBeNull();
});

it('展开后按日期请求冻结名单，忽略迟到的响应并支持重试', async () => {
  const request = vi.mocked(api);
  let resolveFirst!: (data: unknown) => void;
  request.mockReturnValueOnce(new Promise(resolve => { resolveFirst = resolve; }))
    .mockRejectedValueOnce(new Error('请求失败'))
    .mockResolvedValueOnce({ day: '2026-12-09', names: { B: '样本乙' },
      session: { universe: 100, candidates: ['B'], ready: ['B'] } });
  const study = { family: 'RESIDUAL', name: '日频研究', hypothesis: '', originalMethod: '',
    adaptation: '', falsifier: '', controlDescription: '', versions: [],
    selection: { mode: 'MARKET_MINUTE' as const, days: ['2026-12-10', '2026-12-09'],
      rule: { rankBy: 'roe', filters: [], count: 1, descending: true } } };
  render(<CrossSectionResearch campaigns={[{ id: 34, day: '2026-12-11', message: '', studies: [study] }]} />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const select = await screen.findByLabelText('选股日期');
  await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toMatchObject({
    mode: 'alphaSelection', researchJob: 34, researchFamily: 'RESIDUAL', date: '2026-12-10',
  });
  fireEvent.change(select, { target: { value: '2026-12-09' } });
  fireEvent.click(await screen.findByRole('button', { name: '重试' }));
  expect(await screen.findByText('样本乙')).toBeInTheDocument();
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => resolveFirst({ day: '2026-12-10', names: {}, session: { candidates: [], ready: [] } }));
  expect(screen.getByText('样本乙')).toBeInTheDocument();
});

it('区分选股与撮合频率，给出决策日之前的三日资金流覆盖', () => {
  render(<DatedStockSelection fiveMinuteExecution selection={{ mode: 'MARKET_DAILY',
    rule: { filters: [], count: 2, descending: true, rankBy: 'avg_amount_20' },
    sessions: { '2026-12-14': { universe: 500, candidates: ['A', 'B'], ready: ['A', 'B'],
      flowCoverage: { complete: 2, screened: 2, dates: ['2026-12-09', '2026-12-10', '2026-12-11'] } } } }} />);
  expect(screen.getByText(/次日开盘五分钟撮合/)).toBeVisible();
  expect(screen.getByText(/连续三日齐全 2\/2 只/)).toHaveTextContent('2026-12-09、2026-12-10、2026-12-11');
});

it('双窗口显示前后强度，筛选转为领先行业不修改选股名单', () => {
  const dates = ['2026-12-04', '2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11'];
  render(<DatedStockSelection fiveMinuteExecution selection={{ mode: 'MARKET_DAILY',
    rule: { filters: [], count: 300, descending: true, rankBy: 'avg_amount_20' },
    sessions: { '2026-12-14': { universe: 500, candidates: ['A'], ready: ['A'],
      flowCoverage: { complete: 300, screened: 300, dates },
      migration: { members: 10, market: [-.02, .01],
        stocks: { A: { industry: '汽车', before: -.1, after: .2 } },
        sectors: [{name: '汽车', count: 6, before: -.05, after: .02, breadth: .8, crossed: true},
          {name: '煤炭', count: 4, before: .03, after: .02, breadth: .75, crossed: false}] } } } }} />);
  expect(screen.getByText(/连续六日资金流齐全/)).toBeVisible();
  expect(screen.queryByText(/连续三日齐全/)).toBeNull();
  expect(screen.getByText('煤炭')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '转为领先 1' }));
  expect(screen.queryByText('煤炭')).toBeNull();
  expect(screen.getByText('+20.00%')).toBeVisible();
});

it('订单按版本显示实际获知时间及重复排除原因', () => {
  const notice = { code: '600001', id: 'n1', title: '样本甲：签订供货合同', published: '2026-12-10T19:00:00',
    at: '2026-12-11T09:10:00.999', version: 1, source: 'CLS_NEWS_FLASH', kind: '合同订单', reason: '五日内已有同公司订单' };
  render(<DatedStockSelection fiveMinuteExecution selection={{ mode: 'MARKET_DAILY',
    rule: { filters: [], count: 6000, descending: true, rankBy: 'avg_amount_20' },
    sessions: { '2026-12-11': { universe: 500, liquid: 400, candidates: [], ready: [],
      contracts: {since: '2026-12-10T15:00:00', cutoff: '2026-12-11T15:00:00',
        feeds: ['CLS_NEWS_FLASH'], events: [notice], blocked: []} } } }} />);
  const table = screen.getByLabelText('订单事件版本证据');
  expect(table).toHaveTextContent('五日内已有同公司订单');
  expect(table).toHaveTextContent('2026-12-11 09:10:00');
  expect(table).toHaveTextContent('财联社快讯 · 版本 1');
  expect(screen.getByText(/流动性初筛 400 只/)).toBeVisible();
});
