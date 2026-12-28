import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { StrategyValidation } from './StrategyValidation';
import { TradeReview } from './TradeReview';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
const request = vi.mocked(api);
const trade = {
  code: '600001', start: '2026-12-01', end: '2026-12-02', peak: 45, trough: -15,
  net: -15, giveback: 60, commission: 10, tax: 1, fees: 11, slippage: 2, dividends: 0,
  path: [['2026-12-01', 45, 100], ['2026-12-02', -15, 0]], entryChange: [null, .01, null, null],
  afterExit: [null, null, null],
};
const row = {
  rule: 'BASE', label: '原策略', net: -.0015, fees: 11, fills: 2, maximumDrawdown: .006, series: [1.0045, .9985],
  review: {trades: [trade], closed: 1, wins: 0, closedNet: -15, openNet: 0, lossFromEntry: 0, turnedLoss: 1,
    unallocated: 0, switches: [{day: '2026-12-02', buys: ['600001'], sales: ['600002'], alternative: '600003',
      source: 'SCREEN', bought: [.04, .02, null], held: [.01, -.02, null], missed: [.02, .03, null]}]},
};
const data = {
  job: 47, capital: 10000, names: { '600001': '样本甲', '600002': '样本乙' },
  days: ['2026-12-01', '2026-12-02'], benchmark: [1, 1.01],
  rows: [row, {rule: 'WAIT', label: '再确认', reason: '缺少开盘行情'}],
};
beforeEach(() => request.mockReset());

it('联动交易、换仓观察和滚动窗口，数据不足时不展示原策略明细', async () => {
  request.mockResolvedValue(data);
  const change = vi.fn();
  render(<TradeReview job={47} phase="holdout" onPhase={change} />);
  expect(await screen.findByText('样本甲 600001')).toBeInTheDocument();
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toMatchObject({
    mode: 'alphaTrial', trialSource: 'minute', trialPhase: 'holdout', researchJob: 47,
  });
  fireEvent.change(screen.getByLabelText('按交易结果筛选'), {target: {value: '持有中'}});
  expect(screen.getByText('本段没有符合筛选条件的交易。')).toBeInTheDocument();
  fireEvent.click(screen.getByText('换仓与错失'));
  expect(screen.getByText('+4.00 个百分点')).toBeInTheDocument();
  fireEvent.click(screen.getByText('+1 日'));
  expect(screen.getByText('+3.00 个百分点')).toBeInTheDocument();
  fireEvent.click(screen.getByText('滚动收益'));
  expect(screen.getByText(/不足十日/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('再确认'));
  expect(screen.queryByLabelText('滚动十日比较')).toBeNull();
  fireEvent.click(screen.getByText('开发段'));
  expect(change).toHaveBeenCalledWith('development');
});

it('失败可重试，切换模拟账户后不沿用回测阶段或事后买卖数据', async () => {
  request.mockRejectedValueOnce(new Error('暂时无法读取')).mockResolvedValueOnce(data);
  render(<TradeReview job={47} phase="holdout" onPhase={vi.fn()} />);
  fireEvent.click(await screen.findByText('重新读取'));
  await screen.findByText('样本甲 600001');
  request.mockResolvedValueOnce({...data, rows: [{rule: '49', label: '主账户 #49', reason: '等待收盘估值'}]});
  fireEvent.click(screen.getByText('模拟账本'));
  await waitFor(() => expect(screen.getByText('等待收盘估值')).toBeInTheDocument());
  expect(screen.queryByText('样本甲 600001')).toBeNull();
  expect(screen.queryByText('留出段')).toBeNull();
});

it('首个收盘直接核对未计费用与滑点的盈亏及成本', async () => {
  const first = {...trade, path: [trade.path[0]], net: 45, end: undefined, fees: 5, slippage: 1.5};
  request.mockResolvedValue({...data, rows: [{...row, review: {...row.review, trades: [first]}}]});
  render(<TradeReview job={47} phase="holdout" onPhase={vi.fn()} />);
  expect(await screen.findByText('首日净额')).toBeInTheDocument();
  expect(screen.getByText('+51.50')).toBeInTheDocument();
  expect(screen.getByText('-6.50')).toBeInTheDocument();
  expect(screen.queryByRole('slider')).toBeNull();
});

it('仅在历史五分钟复盘展示归因证据，逐段核对观察值并保留全期价格', async () => {
  request.mockResolvedValue(data);
  const price = { raw: [10, 11], adjusted: [8.333333, 9.166667], rebased: [9, 9.9], factor: 1.2, anchorFactor: 1.08 };
  const reviewBasis = {
    format: 'REVIEW_BASIS_V1', source: 'SINA_QFQ_FACTOR', digest: 'a'.repeat(64), codes: ['600001'],
    anchor: '2026-12-14', retrievedAt: '2026-12-28T12:10:10+08:00',
    prices: { '2026-03-25/600001': price, '2026-03-24/600001': price },
    changes: { 'development/controlReview': [{ original: [null, 0.1, 0.2], replay: [null, 0.10000001, 0.19999999] }] },
  };
  const validation = { mechanism: 'inflow' as const, reviewBasis, blocks: [], forward: { days: 0, windows: [] } };
  const props = { job: 47, onPhase: vi.fn(), validation };
  const { rerender } = render(<TradeReview {...props} phase="holdout" />);
  await screen.findByText('样本甲 600001');
  expect(screen.getByText('留出段观察值无变化')).toBeVisible();
  expect(screen.queryByLabelText('全期归因复权价格')).toBeNull();
  fireEvent.click(screen.getByText('查看全期复权明细'));
  const table = screen.getByLabelText('全期归因复权价格');
  expect(table.querySelector('tbody th')).toHaveTextContent('2026-03-24');
  expect(table).toHaveTextContent('9.000000 / 9.900000');
  expect(screen.getByText(reviewBasis.digest)).toBeVisible();
  rerender(<TradeReview {...props} phase="development" />);
  expect(screen.getByText('开发段重算观察值 · 策略 0 项 · 对照 2 项')).toBeVisible();
  fireEvent.click(screen.getByText('收起复权明细'));
  expect(screen.queryByText(reviewBasis.digest)).toBeNull();
  rerender(<TradeReview {...props} validation={{ ...validation, reviewBasis: { ...reviewBasis, digest: '无效' } }}
    phase="development" />);
  expect(screen.getByText(/归因复权证据缺失/)).toBeVisible();
  const broken = { ...reviewBasis, prices: { '2026-03-25/600001': { ...price, raw: [10] } } };
  rerender(<TradeReview {...props} validation={{ ...validation, reviewBasis: broken }} phase="holdout" />);
  expect(screen.queryByText('留出段观察值无变化')).toBeNull();
  expect(screen.getByText(/归因复权证据缺失/)).toBeVisible();
  rerender(<TradeReview {...props} phase="development" />);
  fireEvent.click(screen.getByText('模拟账本'));
  expect(screen.queryByLabelText('事后归因复权核验')).toBeNull();
  await screen.findByText('样本甲 600001');
});

it('按冻结研究切换留出分段与真实模拟窗口，开发段不混入留出结果', async () => {
  request.mockResolvedValue(data);
  const validation = {
    mechanism: 'inflow' as const, screened: 120, complete: 119,
    blocks: [{ start: '2026-11-30', end: '2026-12-11', days: 10, net: .013, control: .003, benchmark: .021 }],
    forward: { days: 0, windows: [], reason: '等待配对账户首次收盘' },
  };
  const props = { job: 47, onPhase: vi.fn(), validation, suspensions: { '2026-12-01': { '600001': 10 } } };
  const {rerender} = render(<TradeReview {...props} phase="holdout" />);
  await screen.findByText('样本甲 600001');
  expect(screen.getByText('领先对照 1/1 段 · 跑赢沪深 300 0/1 段')).toBeInTheDocument();
  expect(screen.getByText(/119 \/ 120 股日/)).toBeInTheDocument();
  expect(screen.queryByText('日线近似')).toBeNull();
  expect(screen.getByText('2026-12-01 · 600001 · 10.00 元')).toBeInTheDocument();
  rerender(<TradeReview {...props} phase="development" />);
  expect(screen.queryByLabelText('留出段分段复验')).toBeNull();
  fireEvent.click(screen.getByText('模拟账本'));
  expect(screen.queryByText('已核实停牌')).toBeNull();
  expect(screen.getByText(/等待配对账户首次收盘/)).toBeInTheDocument();
  expect(screen.queryByText('2026-11-30 至 2026-12-11')).toBeNull();
  await screen.findByText('样本甲 600001');
});

it('模拟双方按证券对齐开盘目标，缺对照计划时不显示零仓位', () => {
  const validation = { mechanism: 'contracts' as const, blocks: [], forward: { days: 0, windows: [] } };
  const latest = { day: '2026-12-14', targetDay: '2026-12-15', version: 61, weights: { '600001': .3 } };
  const control = { version: 62, weights: { '600002': .25 } };
  const { rerender } = render(<StrategyValidation data={{ ...validation, latest: { ...latest, control } }} live />);
  const table = screen.getByLabelText('配对账户开盘目标');
  expect(table).toHaveTextContent('60000130.00%0.00%+30.00');
  expect(table).toHaveTextContent('6000020.00%25.00%-25.00');
  rerender(<StrategyValidation data={{ ...validation, latest }} live />);
  expect(screen.queryByLabelText('配对账户开盘目标')).toBeNull();
  expect(screen.getByText(/等待决策日/)).toBeVisible();
  rerender(<StrategyValidation data={{ ...validation, latest: { ...latest, control: { ...control, weights: latest.weights } } }} live />);
  expect(screen.getByText('目标权重相同')).toBeVisible();
});

it('主策略滚动收益读取同一窗口的对照，避免重复显示自身', async () => {
  const sample = { start: '2026-12-01', end: '2026-12-14', net: .01, original: .01, benchmark: 0 };
  request.mockResolvedValue({...data, rows: [
    {...row, label: '主策略', windows: [sample]},
    {...row, rule: 'CONTROL', label: '同条件对照', windows: [{...sample, net: -.02}]},
  ]});
  render(<TradeReview job={47} phase="holdout" onPhase={vi.fn()} />);
  fireEvent.click(await screen.findByText('滚动收益'));
  const table = screen.getByLabelText('滚动十日比较');
  expect(table).toHaveTextContent('同条件对照');
  expect(table).toHaveTextContent('+1.00%-2.00%');
});

it('按证券对齐新旧委托，区分无委托、停牌和部分成交', async () => {
  const sale = { action: '成交', quantityRequested: 200, quantity: 100, price: 10, fee: 5, fillStatus: 'PARTIAL' };
  request.mockResolvedValueOnce({ ...data, rows: [{ ...row, label: '新版本' }, { ...row, rule: 'CONTROL', label: '原主策略 #54' }],
    differences: [
      { day: '2026-12-01', code: '600001', side: 'SELL', strategy: [], control: [sale] },
      { day: '2026-12-02', code: '600002', side: 'BUY', strategy: [{ action: '未成交', reason: '停牌' }], control: [] },
    ] });
  render(<TradeReview job={47} phase="holdout" onPhase={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '委托差异' }));
  const table = screen.getByLabelText('新旧版本委托对照');
  expect(table).toHaveTextContent('卖出无委托100 / 200 股 · 10.0000 元 · 税费 5.00 元 · 部分成交');
  expect(table).toHaveTextContent('买入未成交 · 停牌无委托');
  fireEvent.change(screen.getByLabelText('按差异证券筛选'), { target: { value: '600001' } });
  expect(table).not.toHaveTextContent('停牌');
  expect(table).toHaveTextContent('原主策略 #54');
});

it('即使迭代未改变委托也能追查原主策略按开盘整手减仓的记录', async () => {
  request.mockResolvedValueOnce({ ...data, rows: [row, { ...row, rule: 'CONTROL', label: '原主策略' }],
    differences: [], partialSales: [{ code: '600001', prior: '2026-11-06', day: '2026-11-09', target: .2158,
      before: 200, after: 100, opening: 11.19, price: 11.1844, fee: 5.56 }] });
  render(<TradeReview job={47} phase="development" onPhase={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '委托差异' }));
  expect(screen.getByText('该阶段两组委托和成交一致。')).toBeVisible();
  const table = screen.getByLabelText('原主策略部分减仓');
  expect(table).toHaveTextContent('21.58%');
  expect(table).toHaveTextContent('200 → 100');
  expect(table).toHaveTextContent('11.18445.56');
});

it('按阶段拆分保留整手的费用与其余盈亏，个股选择联动开盘依据和委托', async () => {
  const decision = { code: '600001', day: '2026-12-02', decision: '2026-12-01', close: 10, opening: 10.1,
    before: 300, planned: 100, target: .25, weight: .25, retained: true, reason: '权重未变，保留原股数' };
  const diff = { reviewed: 2, retained: 1, fills: -1, turnover: -1020, exposure: .012, drawdown: .01,
    net: -15, saved: 5, other: -20 };
  const validation = { mechanism: 'contracts' as const, blocks: [], forward: { days: 0, windows: [] },
    openingStudy: { job: 45, rule: 'KEEP_LOTS_V1' as const, comparison: {
      development: { ...diff, retained: 0, net: 0, saved: 0, other: 0 }, holdout: diff } } };
  const sale = { action: '成交', quantityRequested: 100, quantity: 100, price: 10.09, fee: 5.5, fillStatus: 'FILLED' };
  request.mockResolvedValueOnce({ ...data, rows: [row, { ...row, rule: 'CONTROL', label: '原主策略 #45', net: 0, changes: ['2026-12-02'] }],
    lotDecisions: [decision, { ...decision, code: '600002', retained: false, reason: '超过单股上限' }],
    stockEffects: [{ code: '600001', net: -15 }],
    differences: [{ day: decision.day, code: '600001', side: 'SELL', strategy: [], control: [sale] }] });
  const { rerender } = render(<TradeReview job={47} phase="holdout" onPhase={vi.fn()} validation={validation} />);
  const summary = screen.getByLabelText('开盘整手执行效果');
  expect(summary).toHaveTextContent('扣费后权益差 -15.00 元');
  expect(summary).toHaveTextContent('税费节省 +5.00 元');
  expect(summary).toHaveTextContent('其余盈亏差 -20.00 元');
  const table = await screen.findByLabelText('开盘减仓核查');
  const metrics = screen.getByLabelText('主策略与同条件对照');
  expect(metrics).toHaveTextContent('较原主策略 / 元');
  expect(metrics).toHaveTextContent('-0.15%-15.00');
  expect(metrics).toHaveTextContent('原主策略 #450.00%0.00');
  expect(table).toHaveTextContent('超过单股上限');
  expect(table).toHaveTextContent('10.00 → 10.10+1.00%');
  fireEvent.click(screen.getByRole('button', { name: /样本甲 600001/ }));
  expect(table).not.toHaveTextContent('超过单股上限');
  expect(screen.getByLabelText('按差异证券筛选')).toHaveValue('600001');
  fireEvent.change(screen.getByLabelText('按差异证券筛选'), { target: { value: '600002' } });
  expect(screen.getByText('该证券两组委托和成交一致。')).toBeVisible();
  expect(table).not.toHaveTextContent('权重未变');
  request.mockResolvedValueOnce({ ...data, lotDecisions: [], differences: [] });
  rerender(<TradeReview job={47} phase="development" onPhase={vi.fn()} validation={validation} />);
  expect(await screen.findByText('该阶段两组委托和成交一致。')).toBeVisible();
  expect(screen.queryByLabelText('开盘减仓核查')).not.toBeInTheDocument();
  expect(summary).toHaveTextContent('本段未触发保留');
});
