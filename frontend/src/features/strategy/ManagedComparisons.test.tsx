import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { AstraDesk } from './ResearchPanels';
import { RecentPairReview, type RecentPair } from './ForwardReview';
import type { VariantStudy } from './VariantComparison';
import { CrossSectionResearch, ManagedComparisons, type CrossCampaign } from './CrossSectionResearch';

function campaign(): CrossCampaign {
  const leg = { net: 0.031, fees: 15, fills: 3, observedOpening: 3, requested: 3, staleMarks: 0,
    unresolvedActionDays: 0, meanDeviation: 0, averageTargetHeld: 3, maximumDrawdown: 0.04 };
  const period = { start: '2026-11-25', end: '2026-12-11', days: 13, maxStocks: 100, net: 0.25,
    baseline: 0.1, benchmark: 0.05, maximumDrawdown: 0.07, carriedMarks: 0 };
  const control = { ...leg, net: 0.041, fees: 20, fills: 4 };
  return { id: 81, day: period.end, message: '', studies: [{
    family: 'QUALITY', name: '质量排序', hypothesis: '', originalMethod: '', adaptation: '',
    falsifier: '', controlDescription: '', portfolioAware: true, holdout: period,
    dailyExecution: { unavailableDates: {},
      holdout: { capital: 10000, strategy: leg, control, benchmark: 0.01 },
      development: { capital: 10000, strategy: { ...leg, net: 0 }, control, benchmark: 0.08 } },
    versions: [{ id: 12, capital: 10000, control: true }, { id: 11, capital: 10000,
      plan: { day: '2026-12-14', orders: 2, targets: 2, belowLot: 0, missingRaw: 0, targetExecution: true } }],
  }] };
}

it('把历史短样本、零成交和冻结长区间分开说明', () => {
  const batch = campaign();
  const view = render(<CrossSectionResearch campaigns={[batch]} />);
  const note = () => screen.getByLabelText('日频样本核对');
  expect(note()).toHaveTextContent('留出仅 13 日');
  expect(within(note()).getByRole('link')).toHaveAttribute('href', '?agentView=strategy&quantTab=longHorizon');
  batch.studies[0].dailyExecution!.holdout!.strategy.fills = 0;
  view.rerender(<CrossSectionResearch campaigns={[batch]} />);
  expect(note()).toHaveTextContent('留出零成交');
  const next = campaign();
  next.dailyWindow = { start: '2025-12-30', developmentEnd: '2026-09-24', holdoutStart: '2026-09-28',
    end: '2026-12-25', sessions: 240, holdoutDays: 60 };
  next.studies[0].holdout!.days = 60;
  view.rerender(<CrossSectionResearch campaigns={[next]} />);
  expect(note()).toHaveTextContent('已冻结 240 日 · 开发 180 日 · 留出 60 日');
  expect(note()).not.toHaveTextContent('零成交');
  expect(note()).not.toHaveTextContent('短期结果');
});

function pairedCampaign() {
  const batch = campaign();
  const study = batch.studies[0];
  const leg = { opening: 10000, pnl: 100, net: .01, drawdown: .02, fills: 6, fees: 34.5,
    turnover: .98, unfilled: 1, expired: 0 };
  const period = {
    start: '2026-11-02', end: '2026-11-27', days: 20, gap: .010006, drawdownGap: -.01,
    positionDays: 9, fillDays: 4, benchmark: .004, strategy: leg,
    control: { ...leg, pnl: -.06, net: -.000006, drawdown: .03 },
  };
  study.forwardReview = {
    verdict: 'PRIORITY', reason: '两段均领先且回撤未扩大', days: 20, window: 20, blockDays: 10,
    total: period, blocks: [{ ...period, end: '2026-11-13', days: 10 }, { ...period, start: '2026-11-16', days: 10 }],
  };
  study.forwardContributions = { reason: '缺少完整逐笔明细' };
  study.dailyExecution!.holdout!.pnlAttribution = { reason: '缺少历史路径' };
  return batch;
}

const recent: RecentPair = {
  start: '2026-11-24', end: '2026-11-27', benchmark: -0.01, grossGap: -15, feeSaving: 5, pnlGap: -10,
  strategy: { opening: 1000, pnl: -20, fees: 5, beforeFees: -15, net: -.02, fills: 1, repurchases: 0 },
  control: { opening: 1100, pnl: -10, fees: 10, beforeFees: 0, net: -10 / 1100, fills: 2, repurchases: 1 },
  reason: null,
};

it('动量同步对照展示实际时点、缺失收盘和费用，不借用日频的单股贡献', () => {
  const { rerender } = render(<RecentPairReview result={{ ...recent, benchmark: null,
    coverage: { observed: 120, expected: 144, missingCloses: ['2026-11-25'], stale: 1 } }} />);
  const panel = screen.getByRole('region', { name: '近三日模拟对照' });
  expect(panel).toHaveTextContent('五分钟记录 120 / 144');
  expect(panel).toHaveTextContent('缺少收盘 2026-11-25');
  expect(panel).toHaveTextContent('费用影响 +5.00 元');
  expect(panel).toHaveTextContent('缺基准');
  expect(panel).toHaveTextContent('最短持有 0 次，原规则 1 次');
  expect(screen.queryByLabelText('近三日单股差额')).toBeNull();
  rerender(<RecentPairReview result={{ unavailable: '缺少同步成交记录' }} />);
  expect(screen.getByText(/缺少同步成交记录/)).toBeVisible();
  expect(screen.queryByLabelText('近三日扣费前后对照')).toBeNull();
});

it('前向列表与详情切换同一对模拟账户，缺少资料不沿用前一组或历史收益', () => {
  const batch = pairedCampaign();
  batch.studies[0].forwardReview!.recent = { ...recent,
    stocks: [{ code: '600001', strategy: -20, control: -10, gap: -10 }] };
  const pending = campaign();
  pending.id = 82;
  pending.studies[0].forwardReview = {
    verdict: 'INCOMPLETE', reason: '双方收盘日期不一致', days: 0, window: 20, blockDays: 10,
  };
  render(<CrossSectionResearch campaigns={[batch, pending]} />);
  fireEvent.click(screen.getByRole('button', { name: '前向验证' }));
  const list = within(screen.getByLabelText('日频策略列表'));
  const preview = within(screen.getByLabelText('选中研究概览'));
  expect(list.getByText('优先复验')).toBeVisible();
  expect(list.queryByText('+3.10%')).toBeNull();
  expect(preview.getByText(/20 \/ 20 个共同收盘日/)).toBeVisible();
  expect(preview.getByText(/主账户 #11/)).toHaveTextContent('对照 #12');
  expect(preview.getByText('-0.0006%')).toBeVisible();
  fireEvent.click(preview.getByText(/查看详情/));
  const details = within(screen.getByRole('region', { name: '前向持续验证' }));
  const blocks = details.getByRole('table', { name: '前向分段比较' });
  expect(blocks).toHaveTextContent('11-02 至 11-13');
  expect(blocks).toHaveTextContent('11-16 至 11-27');
  expect(details.getByRole('table', { name: '前向交易质量' })).toHaveTextContent('34.50');
  expect(details.getByRole('table', { name: '近三日单股差额' })).toHaveTextContent('600001');
  expect(details.getByLabelText('近三日模拟对照')).toHaveTextContent('扣费后差额 -10.00 元');
  expect(screen.getByLabelText('交易阶段归因')).toHaveTextContent('缺少完整逐笔明细');
  fireEvent.click(list.getByRole('button', { name: /研究 #82/ }));
  expect(preview.getByText('双方收盘日期不一致')).toBeVisible();
  expect(preview.queryByRole('table')).toBeNull();
  expect(preview.queryByText('+3.10%')).toBeNull();
  expect(screen.queryByLabelText('前向持续验证')).toBeNull();
  expect(screen.queryByLabelText('近三日单股差额')).toBeNull();
  fireEvent.click(within(screen.getByLabelText('日频回测阶段')).getByText('留出段'));
  expect(preview.getByText('+3.10%')).toBeVisible();
  expect(preview.queryByText('双方收盘日期不一致')).toBeNull();
});

it('只有主动打开失效诊断才请求跨段数据，退出时取消并保留当前研究', () => {
  const batch = pairedCampaign();
  batch.studies[0].selection = {
    mode: 'MARKET_DAILY', rule: { rankBy: 'quality', descending: true, count: 4, filters: [] },
  };
  const original = window.location.href;
  const request = vi.spyOn(client, 'api').mockReturnValue(new Promise<never>(() => {}));
  try {
    render(<CrossSectionResearch campaigns={[batch]} />);
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '失效诊断' }));
    expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
      mode: 'alphaDecay', version: 1, researchJob: 81, researchFamily: 'QUALITY', trialSource: 'daily',
    });
    fireEvent.click(screen.getByText('策略互补'));
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
    expect(screen.queryByLabelText('策略失效诊断')).toBeNull();
    fireEvent.click(screen.getByText('返回列表 ↑'));
    window.history.replaceState(null, '', '#cross-research-81-decay');
    fireEvent(window, new HashChangeEvent('hashchange'));
    expect(screen.getByLabelText('策略失效诊断')).toBeVisible();
    expect(screen.queryByLabelText('策略互补分析')).toBeNull();
    expect(screen.getByRole('button', { name: '失效诊断' })).toHaveAttribute('aria-pressed', 'true');
  } finally {
    window.history.replaceState(null, '', original);
    request.mockRestore();
  }
});

it('策略互补链接直达前向组合，切回历史只读原撮合来源，收起后恢复单策略', () => {
  const batch = pairedCampaign();
  batch.studies[0].selection = {
    mode: 'MARKET_DAILY', rule: { rankBy: 'quality', descending: true, count: 4, filters: [] },
  };
  const original = window.location.href;
  const request = vi.spyOn(client, 'api').mockReturnValue(new Promise<never>(() => {}));
  try {
    window.history.replaceState(null, '', '#cross-research-81-forward-mix');
    render(<CrossSectionResearch campaigns={[batch]} />);
    const mix = within(screen.getByLabelText('策略互补分析'));
    expect(mix.getByText('前向模拟')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByLabelText('前向持续验证')).toBeNull();
    expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toMatchObject({
      mode: 'alphaMix', researchJob: 81, researchFamily: 'QUALITY', trialSource: 'forward',
    });
    fireEvent.click(mix.getByText('开发段'));
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
    expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toMatchObject({
      mode: 'alphaMix', trialSource: 'daily', trialPhase: 'development',
    });
    fireEvent.click(screen.getByText('返回列表 ↑'));
    expect(screen.queryByLabelText('策略互补分析')).toBeNull();
    expect(screen.getByText('策略互补')).toBeVisible();
    fireEvent.click(screen.getByText('查看详情 ↓'));
    expect(screen.getByText('单策略复盘')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByLabelText('策略互补分析')).toBeNull();
  } finally {
    window.history.replaceState(null, '', original);
    request.mockRestore();
  }
});

it('直达冻结后验证，区分没有成交和两边成交相同，回看历史后可切回模拟', () => {
  const batch = pairedCampaign();
  const review = batch.studies[0].forwardReview!;
  const total = review.total!;
  Object.assign(total, { positionDays: 0, fillDays: 0, days: 3, gap: 0 });
  total.control = { ...total.strategy };
  Object.assign(review, { days: 3, verdict: 'WATCH', reason: '还需 17 个共同收盘日', blocks: [total] });
  const original = window.location.href;
  try {
    window.history.replaceState(null, '', '#cross-research-81-forward');
    const view = render(<CrossSectionResearch campaigns={[batch]} />);
    const detail = () => within(screen.getByRole('region', { name: '前向持续验证' }));
    expect(detail().getByText('成交与持仓均相同')).toBeVisible();
    expect(detail().getByText('还需 17 个共同收盘日')).toBeVisible();
    total.strategy.fills = total.control.fills = 0;
    total.control.expired = 2;
    view.rerender(<CrossSectionResearch campaigns={[batch]} />);
    expect(detail().getByText('两组均无成交')).toBeVisible();
    expect(detail().getByText('错过撮合窗口 2 条')).toBeVisible();
    expect(detail().getByText(/旧档案未记录逐户取价进度/)).toBeVisible();
    expect(detail().queryByLabelText('模拟开盘调度')).toBeNull();
    const stage = within(screen.getByLabelText('交易阶段归因'));
    fireEvent.click(stage.getByText('留出段'));
    expect(screen.queryByLabelText('前向持续验证')).toBeNull();
    expect(stage.getByText(/缺少历史路径/)).toBeVisible();
    fireEvent.click(stage.getByText('配对模拟'));
    expect(detail().getByText('两组均无成交')).toBeVisible();
  } finally {
    window.history.replaceState(null, '', original);
  }
});

it('前向样本尚未结算时仍按账户显示最近的开盘调度，区分未启动和部分行情', () => {
  const batch = pairedCampaign();
  const review = batch.studies[0].forwardReview!;
  delete review.total;
  Object.assign(review, { days: 0, verdict: 'INCOMPLETE', reason: '等待首次共同收盘' });
  const planned = {
    day: '2026-12-15', frozen: '2026-12-14T20:03:01+08:00', rounds: 0,
    first: null, last: null, finished: null, rightsPending: false, expired: true, required: 2, ready: 0,
    missing: [{ code: '600001', reason: '没有取价回执' }, { code: '600002', reason: '没有取价回执' }],
  };
  review.opening = [
    { ...planned, account: 12, phase: 'PLANNED' },
    { ...planned, account: 11, phase: 'MATCHED', expired: false, rightsPending: true, ready: 1, rounds: 5,
      first: '2026-12-15T09:37:29+08:00', last: '2026-12-15T09:39:30+08:00',
      finished: '2026-12-15T09:39:32+08:00', missing: [{ code: '000001', reason: '首根五分钟线尚未返回' }] },
  ];
  const original = window.location.href;
  try {
    window.history.replaceState(null, '', '#cross-research-81-forward');
    const view = render(<CrossSectionResearch campaigns={[batch]} />);
    const rows = within(screen.getByRole('table', { name: '模拟开盘调度' })).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('策略 #11');
    expect(rows[1]).toHaveTextContent('09:37:29 / 09:39:30');
    expect(rows[1]).toHaveTextContent('1 / 2 只');
    expect(rows[1]).toHaveTextContent('撮合完成 09:39:32');
    expect(rows[1]).toHaveTextContent('撮合时权益待核');
    expect(rows[2]).toHaveTextContent('对照 #12');
    expect(rows[2]).toHaveTextContent('已截止 · 无调度记录');
    fireEvent.click(screen.getByText(/查看 1 只证券的行情缺口/));
    expect(screen.getByText('000001').parentElement).toHaveTextContent('首根五分钟线尚未返回');
    review.opening = [{ ...planned, account: 12, phase: 'PLANNED', expired: false }];
    review.lastMissedOpening = { day: '2026-12-11', accounts: [
      { account: 11, codes: ['000788', '600001'], phase: null, rounds: null },
      { account: 12, codes: ['600001'], phase: 'WAITING', rounds: 3 },
    ] };
    view.rerender(<CrossSectionResearch campaigns={[batch]} />);
    expect(screen.getByText('该账户暂无开盘调度记录')).toBeVisible();
    expect(screen.queryByText('000001')).toBeNull();
    fireEvent.click(screen.getByText('最近错过开盘窗口 · 2026-12-11 · 3 条'));
    expect(screen.getByText(/000788/)).toHaveTextContent('600001');
    expect(screen.getByText('2 条 · 无逐户调度记录')).toBeVisible();
    expect(screen.getByText('1 条 · 等候行情 · 调度 3 轮')).toBeVisible();
    expect(screen.getByText(/旧档案未记录逐户取价进度/)).toBeVisible();
  } finally {
    window.history.replaceState(null, '', original);
  }
});

it('分列逐股损益、未平仓和完整时点观察，切换回测阶段清空旧样本', () => {
  const batch = campaign();
  const execution = batch.studies[0].dailyExecution!;
  const zero = { entry: 0, holding: 0, exit: 0, cost: 0, net: 0 };
  const leg = { ...zero, closed: 1, openPositions: 1, openNet: -20, commission: 14, tax: 1, slippage: 2,
    entryNext: { count: 2, mean: -0.012 }, exitThree: { count: 0, mean: null } };
  const difference = { ...zero, holding: -105, cost: 5, net: -100 };
  execution.holdout!.pnlAttribution = {
    start: '2026-11-25', end: '2026-12-11', days: 13, capital: 10000,
    strategy: { ...leg, holding: 325, cost: -15, net: 310 },
    control: { ...leg, holding: 430, commission: 19, cost: -20, net: 410 },
    difference, stocks: [{ code: '600001', strategy: 310, control: 410, ...difference }], remaining: 0, other: zero,
    focus: { stage: '持有期', amount: -105, drivers: [{ code: '600001', amount: -105 }] },
  };
  execution.development!.pnlAttribution = { reason: '原档案缺少完整持仓路径' };
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const panel = () => within(screen.getByRole('region', { name: '交易阶段归因' }));
  expect(panel().getByText(/策略减对照/)).toHaveTextContent('-100.00 元');
  expect(panel().getByText(/最大负贡献/)).toHaveTextContent('持有期 -105.00 元');
  expect(panel().getByRole('table', { name: '逐股阶段差额' })).toHaveTextContent('600001');
  fireEvent.click(panel().getByText(/查看入场和清仓/));
  const costs = panel().getByRole('table', { name: '费用与持仓观察' });
  expect(costs).toHaveTextContent('-20.00');
  expect(costs).toHaveTextContent('-1.20% · 2 笔');
  expect(costs).toHaveTextContent('无完整样本');
  fireEvent.click(panel().getByRole('button', { name: '开发段' }));
  const phases = within(screen.getByRole('group', { name: '日频回测阶段' }));
  expect(phases.getByRole('button', { name: '开发段' })).toHaveAttribute('aria-pressed', 'true');
  expect(panel().getByRole('status')).toHaveTextContent('原档案缺少完整持仓路径');
  expect(panel().queryByRole('table')).toBeNull();
  expect(panel().queryByRole('button', { name: '配对模拟' })).toBeNull();
});

it('归因和交易复盘双向切换账本，模拟不混入历史时点观察，另一撮合口径不沿用原数', () => {
  const batch = campaign();
  const study = batch.studies[0];
  study.hasTrial = true;
  study.dailyExecution!.holdout!.pnlAttribution = { reason: '缺少历史路径' };
  const zero = { entry: 0, holding: 0, exit: 0, cost: 0, net: 0 };
  const leg = { ...zero, closed: 0, openPositions: 0, openNet: 0, commission: 0, tax: 0, slippage: 0,
    entryNext: { count: 0, mean: null }, exitThree: { count: 0, mean: null } };
  const range = { start: '2026-12-14', end: '2026-12-16', days: 3 };
  const difference = { ...zero, entry: 25, cost: -5, net: 20 };
  const stock = { code: '600001', onlyStrategy: 20, onlyControl: 0, shared: 0, net: 20 };
  study.forwardContributions = { ...range, ...stock, feeEffect: -5, receivable: 0, residual: 0, remaining: 0,
    other: 0, stocks: [{ ...stock, name: '示例甲', days: 1 }], pnlAttribution: {
      ...range, capital: 10000, strategy: { ...leg, ...difference, openPositions: 1, openNet: 20, commission: 5 },
      control: leg, difference, remaining: 0, other: zero, focus: null,
      stocks: [{ code: stock.code, strategy: 20, control: 0, ...difference }],
    } };
  const request = vi.spyOn(client, 'api').mockReturnValue(new Promise<never>(() => {}));
  try {
    render(<CrossSectionResearch campaigns={[batch]} />);
    fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
    const panel = within(screen.getByRole('region', { name: '交易阶段归因' }));
    const review = within(screen.getByRole('region', { name: '策略交易复盘' }));
    expect(panel.getByRole('status')).toHaveTextContent('缺少历史路径');
    fireEvent.click(panel.getByRole('button', { name: '配对模拟' }));
    expect(review.getByRole('button', { name: '模拟账本' })).toHaveAttribute('aria-pressed', 'true');
    expect(request).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({
      body: expect.stringContaining('"trialSource":"forward"'),
    }));
    expect(panel.getByText(/3 个收盘日/)).toHaveTextContent('2026-12-14 至 2026-12-16');
    expect(panel.getByText('示例甲 600001')).toBeVisible();
    expect(panel.queryByText(/建仓至次日开盘/)).toBeNull();
    fireEvent.click(review.getByRole('button', { name: '五分钟复验' }));
    expect(panel.getByRole('status')).toHaveTextContent('此复验没有配对归因');
    expect(panel.queryByText('示例甲 600001')).toBeNull();
    fireEvent.click(panel.getByRole('button', { name: '留出段' }));
    expect(review.getByRole('button', { name: '日线近似' })).toHaveAttribute('aria-pressed', 'true');
    expect(panel.getByRole('status')).toHaveTextContent('缺少历史路径');
  } finally {
    request.mockRestore();
  }
});

it('预设指标跟随阶段，降费时同时提示净额下降，成交相同不记为改善', () => {
  const batch = campaign();
  batch.studies[0].revisionTest = {
    parent: 11, comparator: 'INTERNAL', metric: 'FEES', change: '延长最低持有期',
    counterexample: '市场风格快速切换时可能延迟卖出', frozenAt: '2026-12-12T19:22:11+08:00',
    basis: { job: 11, source: '日线开发段', end: '2026-11-25', detail: '主策略税费 115 元' },
    development: { met: true, gap: -5, netGap: -300, fillDays: 2 },
    holdout: { reason: '两组实际成交相同', fillDays: 0 },
  };
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const check = screen.getByLabelText('预设指标核对');
  expect(check).toHaveTextContent('留出段 · 减少税费 · 无法评价');
  expect(check).toHaveTextContent('两组实际成交相同');
  expect(check).toHaveTextContent('策略内部对照');
  expect(check).toHaveTextContent('主策略税费 115 元');
  expect(check).toHaveTextContent('2026-12-12 19:22');
  fireEvent.click(within(screen.getByLabelText('日频回测阶段')).getByText('开发段'));
  expect(check).toHaveTextContent('主指标改善，但扣费净额下降');
  expect(check).toHaveTextContent('-5.00 元');
  expect(check).toHaveTextContent('-300.00 元');
  expect(check).not.toHaveTextContent('两组实际成交相同');
});

function discoveryCampaign(): CrossCampaign {
  const batch = campaign();
  const plan = {
    source: { id: 'observed-flows', title: '资金行为观察', start: '2026-01-05', end: '2026-09-07', job: 50,
      detail: '41 个窗口，历史流量经事后重建', counterexample: '资金过于拥挤', mechanism: '资金行为', fingerprint: 'evidence',
      idea: '连续流入是否有利', contrast: '对照选新近转正的股票' },
    alternatives: ['市场广度'], criterion: '比较留出段扣费净额', hypothesis: '连续流入可能有利', comparison: '对照为新近转正',
    falsifier: '留出段净额差为负', capital: 10000, chosenAt: '2026-12-11T20:10:00+08:00',
    frozenAt: '2026-12-11T20:11:01+08:00', fingerprint: '98ab6123',
  };
  batch.discoveryPlan = plan;
  batch.studies[0].discoveryTest = {
    source: plan.source, metric: 'NET', frozenAt: plan.frozenAt, fingerprint: plan.fingerprint,
    development: { met: false, netGap: -410, gap: -410, fillDays: 5 },
    holdout: { reason: '两组实际成交相同' },
  };
  return batch;
}

it('独立研究同时展示退步和无法评价，所选阶段与研究概览联动', () => {
  render(<CrossSectionResearch campaigns={[discoveryCampaign()]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const panel = within(screen.getByLabelText('独立选题与扣费检验'));
  expect(panel.getByText('历史观察 #50')).toBeVisible();
  expect(panel.getByText('两组实际成交相同')).toBeVisible();
  expect(panel.getByText('-410.00 元')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /开发段/ }));
  expect(screen.getByLabelText('选中研究概览')).toHaveTextContent('开发段');
  expect(panel.getByRole('button', { name: /开发段/ })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(panel.getByText(/证伪条件与选题范围/));
  expect(panel.getByText('市场广度')).toBeVisible();
});

it('程序有执行偏差时隔离胜负判断，两处研究详情均展示偏差', () => {
  const batch = discoveryCampaign();
  batch.discoveryPlan!.executionIssue = '计数器每次重置';
  batch.studies[0].hypothesis = '按冻结的持有条件检验';
  render(<>
    <CrossSectionResearch campaigns={[batch]} />
    <AstraDesk campaigns={[batch]} jobs={[{ id: batch.id, day: batch.day, state: 'DONE', dynamicUniverse: true,
      message: '保留原回放', pair: [], versions: [] }]}>{() => null}</AstraDesk>
  </>);
  const desk = screen.getByLabelText('Astra 完整策略研究');
  expect(desk).toHaveTextContent('计数器每次重置');
  expect(desk).toHaveTextContent('按冻结的持有条件检验');
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const panel = screen.getByLabelText('独立选题与扣费检验');
  expect(panel).toHaveTextContent('计数器每次重置');
  expect(panel).toHaveTextContent('两组实际成交相同');
  expect(panel).not.toHaveTextContent('-410.00 元');
});

it('拒绝把不同冻结记录的回测结果显示在当前线索下', () => {
  const batch = discoveryCampaign();
  batch.discoveryPlan!.fingerprint = 'other';
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const panel = screen.getByLabelText('独立选题与扣费检验');
  expect(panel).toHaveTextContent('冻结记录与检验结果不一致');
  expect(panel).not.toHaveTextContent('-410.00 元');
});

it('生成程序期间保留选题与进度，不显示检验结论', () => {
  const batch = discoveryCampaign();
  batch.studies = [];
  batch.discoveryPlan!.frozenAt = null;
  batch.discoveryPlan!.fingerprint = '';
  batch.message = '正在编写新策略';
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const panel = screen.getByLabelText('独立选题与扣费检验');
  expect(panel).toHaveTextContent('选题于 2026-12-11 20:10');
  expect(panel).toHaveTextContent('正在编写新策略');
  expect(within(panel).getByText('连续流入是否有利')).toBeVisible();
  expect(within(panel).getByText('连续流入可能有利')).not.toBeVisible();
  expect(panel).not.toHaveTextContent('高于对照');
});

it('旧档案仅在开发段展示研究参考，不倒填预设指标', () => {
  const batch = campaign();
  batch.studies[0].researchObservations = [
    { job: 81, source: '日线开发段', start: '2026-11-02', end: '2026-11-24', detail: '对照独有证券有盈有亏' },
  ];
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  expect(screen.queryByLabelText('开发段研究反馈')).toBeNull();
  fireEvent.click(within(screen.getByLabelText('日频回测阶段')).getByText('开发段'));
  expect(screen.getByLabelText('开发段研究反馈')).toHaveTextContent('对照独有证券有盈有亏');
  expect(screen.queryByLabelText('预设指标核对')).toBeNull();
});

it('迭代诊断与日频回测阶段联动，分开呈现触发、目标和成交差异', () => {
  const batch = campaign();
  const study = batch.studies[0];
  const base = { reason: '已检查，条件未触发', decisionDays: 12, excludedDays: 1, unknownDays: 0,
    checked: 1, missing: 0, hits: 0, hitDays: 0, hitSameTargetDays: 0, targetDays: 0, targetSameFillDays: 0,
    orderDays: 0, fillDays: 0, examples: [] };
  study.revisionEffect = {
    comparator: 'PARENT', unavailableInputs: [], probeLine: 39, terminalChanges: [study.holdout!.end],
    holdout: { ...base, firstCheck: { day: '2026-12-08', code: '300735' } },
    development: { ...base, reason: '目标有差异，成交相同', decisionDays: 53, hits: 1, hitDays: 1,
      targetDays: 1, targetSameFillDays: 1,
      examples: [{ day: '2026-11-04', codes: ['000001'], targetChanged: true, opening: '2026-11-05', fillChanged: false }] },
  };
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const report = within(screen.getByRole('region', { name: '迭代诊断' }));
  expect(report.getByText(/原主策略独立对照/)).toHaveTextContent('第 39 行');
  expect(report.getByText(/首次判断/)).toHaveTextContent('300735');
  expect(report.getByText(/收盘候选或目标/)).toBeVisible();
  fireEvent.click(report.getByRole('button', { name: '开发段' }));
  const phases = within(screen.getByRole('group', { name: '日频回测阶段' }));
  expect(phases.getByRole('button', { name: '开发段' })).toHaveAttribute('aria-pressed', 'true');
  expect(report.queryByText(/300735|收盘候选或目标/)).toBeNull();
  expect(report.getByText(/目标有差异，成交相同/)).toBeVisible();
  fireEvent.click(report.getByText(/查看信号与次日成交/));
  expect(report.getByText(/000001/)).toHaveTextContent('2026-11-05 成交相同');
  fireEvent.click(phases.getByRole('button', { name: '留出段' }));
  expect(report.getByText(/条件未触发/)).toBeVisible();
});

it('所有检查均缺数时不将检查次数计作有效判断，旧文案不覆盖缺数证据', () => {
  const batch = campaign();
  const phase = { reason: '部分条件输入缺失，已知样本未触发', decisionDays: 53, excludedDays: 1, unknownDays: 0,
    checked: 0, missing: 77, hits: 0, hitDays: 0, hitSameTargetDays: 0, targetDays: 0, targetSameFillDays: 0,
    orderDays: 0, fillDays: 0, examples: [], firstCheck: { day: '2026-09-10', code: '000792' } };
  batch.studies[0].revisionEffect = { comparator: 'PARENT', unavailableInputs: [], development: phase, holdout: phase };
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const report = screen.getByLabelText('迭代诊断');
  expect(report).toHaveTextContent('有效判断0 次');
  expect(report).toHaveTextContent('条件数据不足 77 次');
  expect(report).toHaveTextContent('无法判断是否触发');
  expect(report).not.toHaveTextContent('已知样本未触发');
  expect(report).not.toHaveTextContent('首次判断');
});

it('策略引用未提供的输入时不显示零次触发，保留复验差异', () => {
  const batch = campaign();
  const phase = { reason: '触发情况无法验证', decisionDays: 12, excludedDays: 0, unknownDays: 0,
    checked: 9, missing: 0, hits: 0, hitDays: 0, hitSameTargetDays: 0, targetDays: 0, targetSameFillDays: 0,
    orderDays: 0, fillDays: 0, examples: [] };
  batch.studies[0].revisionEffect = { comparator: 'INTERNAL', unavailableInputs: ['rawHighs', 'upperLimits'],
    development: phase, holdout: phase, rightsChanges: [{ phase: 'holdout', side: 'strategy', archived: 15, replay: 13 }] };
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  const report = within(screen.getByLabelText('迭代诊断'));
  expect(report.getByText(/策略内部对照/)).toBeVisible();
  expect(report.getByText(/未复权最高价/)).toHaveTextContent('涨停价');
  expect(report.getByText(/待核权益计数/)).toHaveTextContent('策略 15 → 13');
  expect(report.queryByText('0 次')).toBeNull();
});

it('日频研究保留前向筛选并解释探索组原因', () => {
  const batch = campaign();
  batch.studies[0].paperTier = 'EXPLORATORY';
  batch.studies[0].tierReasons = ['留出期未领先对照'];
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: /前向研究\s*1/ }));
  expect(within(screen.getByLabelText('日频策略列表')).getByText('探索模拟')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /查看详情/ }));
  expect(screen.getByText(/留出期未领先对照/)).toBeVisible();
});

it('使用整手收益与同区间基准，切换开发段不混入模拟结果', () => {
  const open = vi.fn();
  render(<ManagedComparisons campaigns={[campaign()]} onAccount={open} />);
  const table = within(screen.getByRole('table'));
  expect(table.getByText('+3.10%')).toBeVisible();
  expect(table.queryByText('+25.00%')).toBeNull();
  expect(table.getByText('-1.00')).toBeVisible();
  expect(table.getByText('+2.10')).toBeVisible();
  expect(table.getByText('-4.00%')).toBeVisible();
  expect(table.getByText('12-14 计划 · 2 只目标')).toBeVisible();
  expect(table.getByRole('link')).toHaveAttribute('href', '#cross-research-81');
  fireEvent.click(table.getByRole('button', { name: '主 #11 ↗' }));
  expect(open).toHaveBeenCalledWith(11);
  fireEvent.click(table.getByRole('button', { name: '对照 #12 ↗' }));
  expect(open).toHaveBeenLastCalledWith(12);
  fireEvent.click(screen.getByRole('button', { name: '开发段' }));
  expect(table.getByText('0.00%')).toBeVisible();
  expect(table.getByText('-8.00')).toBeVisible();
  expect(table.queryByText('+3.10%')).toBeNull();
});

it('详情区分冻结目标与已生成的委托，回撤和对照口径与总表一致', () => {
  const batch = campaign();
  render(<CrossSectionResearch campaigns={[batch]} />);
  fireEvent.click(screen.getByRole('button', { name: '查看详情 ↓' }));
  expect(screen.getByText(/冻结 2 只目标/)).toHaveTextContent('待开盘按整手计算委托');
  expect(screen.queryByText(/冻结 2 笔委托/)).toBeNull();
  expect(screen.getByText('对照收益')).toBeVisible();
  expect(screen.getByText('-7.00%')).toBeVisible();
  expect(within(screen.getByLabelText('日频研究详情')).getAllByText('-4.00%')).toHaveLength(4);
});

it('分列实际股票仓位和持有的目标股数量，标出复用历史日期的迭代', () => {
  const batch = campaign();
  const [study] = batch.studies;
  study.revisionOf = { job: 80, through: '2026-11-25', comparison: '只改预算' };
  Object.assign(study.dailyExecution!.holdout!.strategy, { meanExposure: .634, averageTargetHeld: 2 });
  Object.assign(study.dailyExecution!.holdout!.control, { meanExposure: 0, averageTargetHeld: null });
  render(<ManagedComparisons campaigns={[batch]} />);
  expect(screen.getByText(/源自 #80/)).toHaveTextContent('与原研究区间重叠');
  expect(screen.getByText('63.4% / 2.00')).toBeVisible();
  expect(screen.getByText('对照 0.0% / 无可比目标')).toBeVisible();
});

it('缺行情不伪造收益，未发布的策略不产生模拟入口，旧研究保持原样', () => {
  const batch = campaign();
  const [study] = batch.studies;
  study.versions = [];
  study.review = '暂不模拟';
  study.dailyExecution!.holdout!.strategy.net = null;
  const view = render(<ManagedComparisons campaigns={[batch]} />);
  expect(screen.getByText('仅回测')).toBeVisible();
  expect(screen.getByText('缺少整手估值')).toBeVisible();
  expect(screen.queryByText('-1.00')).toBeNull();
  expect(within(screen.getByRole('table')).queryByRole('button')).toBeNull();
  study.portfolioAware = false;
  view.rerender(<ManagedComparisons campaigns={[batch]} />);
  expect(view.container).toBeEmptyDOMElement();
});

it('按研究和阶段切换归因，未共同收盘不显示历史数据代替模拟', () => {
  const batch = campaign();
  const other = campaign();
  other.id = 82;
  const report = {
    start: '2026-11-25', end: '2026-12-11', days: 13, net: -100, onlyStrategy: 20, onlyControl: -125, shared: 5,
    feeEffect: 5, receivable: 0, residual: -0, remaining: 1, other: -120, exposureEffect: 13,
    stocks: [{ name: '示例甲', code: '600001', days: 4, onlyStrategy: 20, onlyControl: 0, shared: 0, net: 20 }],
  };
  batch.studies[0].dailyExecution!.holdout!.contributions = report;
  batch.studies[0].forwardContributions = { reason: '等待两个账户共同收盘' };
  other.studies[0].dailyExecution!.holdout!.contributions = { ...report, stocks: [] };
  render(<ManagedComparisons campaigns={[batch, other]} />);
  const area = () => within(screen.getByLabelText('持仓收益差归因'));
  expect(area().getByText('示例甲')).toBeVisible();
  expect(area().getByText('-100.00')).toBeVisible();
  expect(area().getByText('+13.00')).toBeVisible();
  expect(area().queryByText('-0.00')).toBeNull();
  fireEvent.click(area().getByText('配对模拟'));
  expect(area().getByText('等待两个账户共同收盘')).toBeVisible();
  expect(area().queryByText('示例甲')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '查看研究 #82 的收益归因' }));
  expect(area().getByText(/两组均无持仓/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '开发段' }));
  expect(area().getByText(/尚无可逐日拆分/)).toBeVisible();
});

it('复现原对照的研究只标为复验', () => {
  const batch = campaign();
  batch.studies[0].versions = [];
  batch.studies[0].replicatesControl = true;
  render(<ManagedComparisons campaigns={[batch]} />);
  expect(screen.getByText('复现原对照 · 仅回测')).toBeVisible();
  expect(screen.queryByText('待评议')).toBeNull();
});

it('联动日频列表、扣费收益和真实交易日曲线，切换阶段时重置读数', () => {
  const batch = campaign();
  const exec = batch.studies[0].dailyExecution!;
  exec.holdout!.returnSeries = [['2026-12-10', -.001, 0, null], ['2026-12-11', .031, .041, .01]];
  exec.development!.returnSeries = [['2026-11-24', 0, .041, .08]];
  render(<CrossSectionResearch campaigns={[batch]} />);
  const list = within(screen.getByLabelText('日频策略列表'));
  const overview = within(screen.getByLabelText('选中研究概览'));
  expect(list.getByText('+3.10%')).toBeVisible();
  expect(overview.queryByText('+25.00%')).toBeNull();
  expect(overview.getByText('-1.00')).toBeVisible();
  fireEvent.keyDown(overview.getByRole('slider'), { key: 'Home' });
  expect(overview.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-12-10');
  expect(overview.getByText('-0.10%', { selector: 'b' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '开发段' }));
  expect(overview.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-24');
  expect(list.getByText('0.00%')).toBeVisible();
  expect(overview.getByText('+8.00%', { selector: 'b' })).toBeVisible();
});

it('同批次多策略可单独筛选，复验归入历史回测，缺值不借用分数仓位收益', () => {
  const batch = campaign();
  const other = campaign().studies[0];
  Object.assign(other, { family: 'OTHER', name: '风险对照', versions: [], replicatesControl: true });
  other.dailyExecution!.holdout!.strategy.net = null;
  batch.studies.push(other);
  render(<CrossSectionResearch campaigns={[batch]} />);
  const list = within(screen.getByLabelText('日频策略列表'));
  fireEvent.click(list.getByText('风险对照'));
  const overview = within(screen.getByLabelText('选中研究概览'));
  expect(overview.getByText('缺少可用的整手估值')).toBeVisible();
  expect(overview.queryByRole('slider')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /历史回测\s*1/ }));
  expect(list.getAllByRole('button')).toHaveLength(1);
  expect(list.getByText('对照复验')).toBeVisible();
  const search = screen.getByRole('searchbox');
  fireEvent.change(search, { target: { value: '质量' } });
  expect(screen.getByRole('status')).toHaveTextContent('没有匹配的研究');
  expect(screen.queryByLabelText('选中研究概览')).toBeNull();
  fireEvent.click(screen.getByText('重置筛选'));
  expect(within(screen.getByLabelText('日频策略列表')).getAllByRole('button')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: /前向研究\s*1/ }));
  expect(screen.getByLabelText('日频策略列表')).not.toHaveTextContent('风险对照');
  expect(screen.getByLabelText('选中研究概览')).toHaveTextContent('质量排序');
});

it('失败任务没有策略时仍可打开原因，重复跳转到同一编号可再次展开', () => {
  const failed = { id: 82, day: '2026-12-10', state: 'FAILED', studies: [], message: '行情未就绪' };
  const original = window.location.href;
  try {
    window.history.replaceState(null, '', '#cross-research-82');
    render(<div className="alpha-lab"><a href="#cross-research-82">跳至研究</a>
      <CrossSectionResearch campaigns={[campaign(), failed]} /></div>);
    expect(screen.getByLabelText('日频研究详情')).toHaveTextContent('行情未就绪');
    fireEvent.click(screen.getByText(/返回列表/));
    expect(screen.queryByLabelText('日频研究详情')).toBeNull();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '#81' } });
    fireEvent.click(screen.getByText('跳至研究'));
    expect(screen.getByLabelText('日频研究详情')).toHaveTextContent('执行失败');
    expect(screen.getByRole('searchbox')).toHaveValue('');
  } finally {
    window.history.replaceState(null, '', original);
  }
});

it('单项对照跟随选中策略和阶段，明确小额差异、数据覆盖与规则', () => {
  const batch = campaign();
  const row = { rule: 'ORIGINAL', label: '原策略', description: '冻结原版', net: .126025, maximumDrawdown: .026,
    meanExposure: .5, changedDays: 0, fills: 3, requested: 4, fees: 15, staleMarks: 0, unresolvedActionDays: 0 };
  const sample = { start: '2026-11-25', end: '2026-12-11', days: 13, benchmark: .0235,
    flow: { candidates: 3900, reported: 3900, candidateDays: 13 },
    rows: [row, { ...row, rule: 'TRAIL', label: '移动止盈', description: '从峰值回落时退出', net: .12597 },
      { ...row, rule: 'QUALITY', label: '综合选股', description: '完整样本重排' }] };
  batch.studies[0].variantStudy = { capital: 10000, asOf: sample.end, created: '2026-12-12',
    phases: { holdout: sample, development: { ...sample, flow: { candidates: 20, reported: 0, candidateDays: 5 } } } };
  const second = { ...campaign(), id: 82 };
  render(<CrossSectionResearch campaigns={[batch, second]} />);
  const area = within(screen.getByLabelText('单项改进对照'));
  expect(area.getByText('-0.0055')).toBeVisible();
  fireEvent.click(area.getByText('移动止盈'));
  expect(area.getByText('从峰值回落时退出')).toBeVisible();
  expect(area.getByText('-0.55 元')).toBeVisible();
  fireEvent.click(area.getByRole('button', { name: '开发段' }));
  expect(area.getByText(/缺少资金流/)).toBeVisible();
  expect(area.getByText(/有候选 5 日/)).toBeVisible();
  expect(within(screen.getByLabelText('日频回测阶段')).getByText('开发段')).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: /研究 #82 / }));
  expect(screen.queryByLabelText('单项改进对照')).toBeNull();
});

it('择时对照把市场、规则、次日成交与累计收益定位到同一个交易日', () => {
  const batch = campaign();
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .02, .03] };
  const first = '2026-12-09', second = '2026-12-10', last = '2026-12-11';
  const sell = { kind: 'EXIT', name: '甲公司', code: '600001', retreat: .04, stock5: .08,
    outcome: 'FILLED', executionDay: second, shares: 200 } as const;
  const sample = { start: first, end: last, days: 3, benchmark: .015, benchmarkSeries: [0, .01, .015],
    flow: { candidates: 900, reported: 900, candidateDays: 3 },
    market: [{ day: first, regime: '偏弱' as const, index5: .01, index20: -.03, breadth: .32, covered: 301, universe: 422 },
      { day: second }, { day: last, regime: '分化' as const, index5: .02, index20: .03, breadth: .41 }],
    rows: [row, { ...row, rule: 'TRAIL', label: '移动止盈', series: [0, .01, .03], signals: { [first]: [sell] } },
      { ...row, rule: 'CONFIRM', label: '相对强度止盈', signals: {
        [first]: [{ kind: 'DEFER' as const, code: sell.code, retreat: .04, stock5: .08 }],
        [last]: [{ ...sell, outcome: 'SAMPLE_END' as const }] } },
      { ...row, rule: 'MARKET', label: '弱市等企稳', signals: {
        [first]: [{ kind: 'SKIP' as const, code: sell.code, weight: .33 }] } },
      { ...row, rule: 'QUALITY', label: '综合选股' }] };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: '2026-12-12', phases: {
    holdout: sample, development: { ...sample, market: [{ day: '2026-09-01' }], rows: [{ ...row, series: [0] }] } } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  const review = () => within(panel.getByLabelText('市场与持仓时机'));
  expect(review().getByText('暂缓止盈')).toBeVisible();
  expect(review().getByText('移动止盈组 12-10 卖出 200 股')).toBeVisible();
  expect(review().getByText('32.0%')).toBeVisible();
  expect(review().getByText('相对强度止盈（同原版）')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /2026-12-10 · 样本不足/ }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', second);
  fireEvent.click(review().getByRole('button', { name: /下一信号日/ }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', last);
  expect(review().getByText('段末无次日行情')).toBeVisible();
  fireEvent.keyDown(review().getByRole('slider'), { key: 'ArrowLeft' });
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', second);
  expect(review().getByText(/当日未触发/)).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /上一信号日/ }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', first);
  fireEvent.click(panel.getByRole('button', { name: /弱市等企稳/ }));
  expect(review().getByText('预留现金 33.00%')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: '全部 5 组' }));
  fireEvent.click(panel.getByRole('button', { name: /综合选股/ }));
  expect(review().getByText(/本段无弱市/)).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: '择时与退出' }));
  expect(review().getByText('暂缓止盈')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: '开发段' }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-09-01');
  expect(review().queryByText('暂缓止盈')).toBeNull();
});

it('逐日区分反弹和实际放行，分开显示止盈门槛与换仓两侧成交', () => {
  const batch = campaign();
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .02, .03] };
  const first = '2026-12-09', second = '2026-12-10', last = '2026-12-11';
  const held = { code: '600001', name: '原持仓', stock5: -.03 };
  const pair = { ...held, rank: 4, candidateRank: 2, candidate: '600002', candidateName: '新候选', candidate5: .02 };
  const sample: VariantStudy['phases']['holdout'] = {
    start: first, end: last, days: 3, benchmark: .015, flow: { candidates: 900, reported: 900 },
    market: [{ day: first, regime: '偏弱', index1: .015, breadth1: .66, rebound: true },
      { day: second, regime: '偏弱', rebound: true }, { day: last, regime: '分化' }],
    rows: [row, { ...row, rule: 'VOL_TRAIL', label: '波动止盈', signals: {
      [first]: [{ ...held, kind: 'DEFER', retreat: .04, limit: .06, volatility20: .045 }],
      [last]: [{ ...held, kind: 'EXIT', retreat: .04, limit: .03, volatility20: null, outcome: 'SAMPLE_END' }] } },
      { ...row, rule: 'REBOUND', label: '弱市反弹入场', signals: {
        [second]: [{ code: '600002', kind: 'RELEASE', weight: .3, outcome: 'FILLED', executionDay: last, shares: 100 }] } },
      { ...row, rule: 'ROTATE', label: '强弱换仓', signals: {
        [first]: [{ ...pair, kind: 'KEEP', hurdle: null }],
        [second]: [{ ...pair, kind: 'ROTATE', hurdle: .005, executionDay: last, outcome: 'PARTIAL', shares: 100,
          purchase: { executionDay: last, outcome: 'UNFILLED' } }] } }],
  };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: last, phases: { holdout: sample, development: sample } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  const review = () => within(panel.getByLabelText('市场与持仓时机'));
  expect(review().getByText('锁定日波动 4.50%')).toBeVisible();
  expect(review().getByText('回落线 6.00%')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /下一信号日/ }));
  expect(review().getByText('缺波动数据 · 回退')).toBeVisible();
  expect(review().getByText('回落线 3.00%')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /弱市反弹入场/ }));
  expect(review().getByText('弱市反弹 2 日')).toBeVisible();
  expect(review().getByText('1 日额外放行')).toBeVisible();
  expect(review().getByText('12-11 买入 100 股')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /2026-12-09 · 弱市反弹/ }));
  expect(review().getByText('66.0%')).toBeVisible();
  expect(review().getByText(/没有需要额外放行的新仓/)).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /强弱换仓/ }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', second);
  expect(review().getByText('2 日比较 · 1 日拟换仓')).toBeVisible();
  expect(review().getByText('5 日差 +5.00 个百分点')).toBeVisible();
  expect(review().getByText('成本门槛 0.50%')).toBeVisible();
  expect(review().getByText('12-11 部分卖出 100 股')).toBeVisible();
  expect(review().getByText('12-11 买入未成交')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /上一信号日/ }));
  expect(review().getByText('保留 · 整手预算不足')).toBeVisible();
});

it('逐日核对分批卖出后的实际持股、整手预算和连续达标换仓', () => {
  const batch = campaign();
  const first = '2026-12-03', second = '2026-12-04', last = '2026-12-07';
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .02, .03] };
  const held = { code: '600001', name: '原持仓', stock5: .03, retreat: .04 };
  const pair = { code: '600001', name: '原持仓', stock5: -.02, rank: 4, candidate: '600002',
    candidateRank: 2, candidate5: .01, lead: 3, required: 3, hurdle: .005 };
  const sample: VariantStudy['phases']['holdout'] = {
    start: first, end: last, days: 3, benchmark: .015, flow: { candidates: 900, reported: 900 },
    market: [{ day: first }, { day: second }, { day: last }],
    rows: [row,
      { ...row, rule: 'STAGED', label: '强势分批止盈', signals: {
        [first]: [{ ...held, kind: 'TRIM', beforeShares: 400, trimShares: 200, outcome: 'PARTIAL', shares: 100,
          executionDay: second, heldAfter: 320, heldDay: second }],
        [last]: [{ ...held, kind: 'PROTECT', beforeShares: 100, trimShares: 0 }] } },
      { ...row, rule: 'TILT', label: '新仓排名倾斜', signals: {
        [first]: [{ kind: 'SIZE_WAIT', code: '600003', rank: 1, original: .30, reason: 'LOT' }],
        [second]: [{ kind: 'SIZE', code: '600003', rank: 1, original: .30, weight: .35, estimated: 700,
          originalShares: 600, outcome: 'FILLED', executionDay: last, shares: 600 }] } },
      { ...row, rule: 'ROTATE', label: '强弱换仓', net: -.01, series: [0, .02, -.01], signals: {
        [second]: [{ ...pair, kind: 'ROTATE', outcome: 'NO_ORDER', purchase: { outcome: 'NO_ORDER' } }] } },
      { ...row, rule: 'QUALIFIED', label: '连续达标换仓', followUp: true, signals: {
        [first]: [{ ...pair, kind: 'KEEP', qualified: 0, candidate5: -.03 }],
        [second]: [{ ...pair, kind: 'KEEP', qualified: 1 }] } }],
  };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: last, phases: { holdout: sample, development: sample } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  const review = () => within(panel.getByLabelText('市场与持仓时机'));
  expect(review().getByText('计划减持 200 股')).toBeVisible();
  expect(review().getByText('12-04 部分卖出 100 股')).toBeVisible();
  expect(review().getByText('次日余 320 股')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /下一信号日/ }));
  expect(review().getByText('段末无次日行情')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /新仓排名倾斜/ }));
  expect(review().getByText('收盘估算 600 → 700 股')).toBeVisible();
  expect(review().getByText('12-07 买入 600 股')).toBeVisible();
  fireEvent.click(review().getByRole('button', { name: /上一信号日/ }));
  expect(review().getByText('调整预算后首位仍无法多买一手')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: '换仓比较' }));
  expect(review().getByRole('slider')).toHaveAttribute('aria-valuetext', second);
  expect(panel.getByText('追加')).toBeVisible();
  expect(panel.getByText('+400.00 元')).toBeVisible();
  expect(review().getByText('3 / 3 日')).toBeVisible();
  expect(review().getByText('1 / 3 日')).toBeVisible();
  expect(review().getByText('保留 · 达标天数不足')).toBeVisible();
});

it('选股与持有用同一日的因子、排名、持仓及次日成交，缺共同样本时说明原因', () => {
  const batch = campaign();
  const first = '2026-12-10', last = '2026-12-11';
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .03] };
  const sample: VariantStudy['phases']['holdout'] = {
    start: first, end: last, days: 2, benchmark: .015, flow: { candidates: 600, reported: 599 },
    market: [{ day: first }, { day: last }],
    rows: [row,
      { ...row, rule: 'GROWTH', label: '盈利与现金改善', covered: 591, signals: {
        [first]: [{ kind: 'PICK', code: '600001', beforeRank: 12, afterRank: 1, earnings: .04, cashChange: -.01,
          outcome: 'FILLED', executionDay: last, shares: 200 }] } },
      { ...row, rule: 'INFLOW', label: '持续净流入', covered: 0 },
      { ...row, rule: 'DURATION', label: '强留弱退', signals: {
        [first]: [{ kind: 'EXTEND', code: '600002', gain: .2, stock5: .04, index5: .03 }],
        [last]: [{ kind: 'SHORTEN', code: '600003', gain: -.05, stock5: -.06, index5: 0, outcome: 'SAMPLE_END' }] } }],
  };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: last, phases: { holdout: sample, development: sample } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  expect(panel.getByRole('button', { name: '选股与持有' })).toHaveAttribute('aria-pressed', 'true');
  expect(panel.getByText(/591 \/ 600 股日/)).toBeVisible();
  expect(panel.getByText('第 12 → 1 名')).toBeVisible();
  expect(panel.getByText('-1.00 个百分点')).toBeVisible();
  expect(panel.getByText('12-11 买入 200 股')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /强留弱退/ }));
  expect(panel.getByText('保留持仓目标')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /下一信号日/ }));
  expect(panel.getByText('段末无次日行情')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /持续净流入/ }));
  expect(panel.getByText('本段缺少该规则所需的完整因子数据')).toBeVisible();
  expect(panel.queryByLabelText('市场与持仓时机')).toBeNull();
});

it('盈利、再入场和动态仓位共用同一收盘日，区分实际仓位、无触发和样本末日', () => {
  const batch = campaign();
  const first = '2026-12-10', last = '2026-12-11';
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .03] };
  const budget = { kind: 'BUDGET', code: '', base: .8, target: .4, scale: .5, newOnly: false } as const;
  const sample: VariantStudy['phases']['holdout'] = {
    start: first, end: last, days: 2, benchmark: .015, flow: { candidates: 600, reported: 599 },
    market: [{ day: first }, { day: last }],
    rows: [row, { ...row, rule: 'REENTRY', label: '回调后二次入场' },
      { ...row, rule: 'CYCLE', label: '三项联合', covered: 400, signals: {
        [first]: [{ ...budget, nextDay: last, nextExposure: .35 },
          { kind: 'DURABLE_PICK', code: '600001', growing: 2, streak: 1, period: '2026-09-30', before: 4,
            after: 1, outcome: 'FILLED', executionDay: last, shares: 100 },
          { kind: 'WAIT', code: '600002', soldAt: '2026-12-08', momentum: .07, index20: .05, reason: '未企稳' }],
        [last]: [budget, { kind: 'REENTER', code: '600002', soldAt: '2026-12-08', momentum: .09, index20: .06,
          pullback: -.02, today: .01, reason: '收涨', outcome: 'SAMPLE_END' },
          { kind: 'DURABLE_PICK', code: '600002', growing: 3, streak: 3, period: '2026-09-30',
            before: 3, after: 1, outcome: 'SAMPLE_END' }] } }],
  };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: last, phases: { holdout: sample, development: sample } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  expect(panel.getByRole('button', { name: '盈利、再入场与仓位' })).toHaveAttribute('aria-pressed', 'true');
  expect(panel.getByText(/三季盈利覆盖 400/)).toBeVisible();
  expect(panel.getByText('第 4 → 1 名')).toBeVisible();
  expect(panel.getByText('2 / 3 季')).toBeVisible();
  expect(panel.getByText('12-11 买入 100 股')).toBeVisible();
  expect(panel.getByText('暂缓买回')).toBeVisible();
  expect(panel.getByText('少配 40.00 个百分点')).toBeVisible();
  expect(panel.getByText('35.00%')).toBeVisible();
  expect(panel.getByText('买回信号 1 · 成交 0')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: '12-11 段末' }));
  expect(panel.getByText('第 3 → 1 名')).toBeVisible();
  expect(panel.getByText('段末无次日')).toBeVisible();
  expect(panel.getByText('段末无次日行情')).toBeVisible();
  expect(panel.getByText('-2.00%')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /回调后二次入场/ }));
  expect(panel.getByText(/本段未出现清仓后/)).toBeVisible();
});

it('估值和集中度按选中日核对真实持仓，保留零仓位、缺估值和未加仓原因', () => {
  const batch = campaign();
  const first = '2026-12-10', last = '2026-12-11';
  const row = { rule: 'ORIGINAL', label: '原策略', description: '按原版运行', net: .03, maximumDrawdown: .01,
    meanExposure: .8, changedDays: 0, fills: 1, requested: 1, fees: 5, staleMarks: 0, unresolvedActionDays: 0,
    series: [0, .03] };
  const book = { count: 2, largest: .4321, name: '甲公司' };
  const leader = { code: '600001', donor: '600002', gain: .15, momentum: .08, original: .3 };
  const sample: VariantStudy['phases']['holdout'] = {
    start: first, end: last, days: 2, benchmark: .015, flow: { candidates: 600, reported: 599 },
    market: [{ day: first }, { day: last }],
    positions: { ORIGINAL: { [first]: book, [last]: book }, FOCUS: { [first]: { count: 0, largest: 0 }, [last]: book },
      TWO: { [first]: null, [last]: book }, WINNER: { [first]: book, [last]: book } },
    rows: [row, { ...row, rule: 'TWO', label: '两只集中持仓', staleMarks: 1 },
      { ...row, rule: 'WINNER', label: '优势持仓加仓', signals: {
        [first]: [{ ...leader, kind: 'WINNER', weight: .4, extra: 100, shares: 100, executionDay: last, outcome: 'FILLED' }],
        [last]: [{ ...leader, kind: 'WINNER_WAIT', reason: '末位持仓未满最低期限' }] } },
      { ...row, rule: 'FOCUS', label: '估值、反弹与加仓', covered: 512, signals: {
        [first]: [{ kind: 'BUDGET', code: '', base: .8, target: .6, additions: .8, scale: .75, newOnly: false },
          { kind: 'VALUE_PICK', code: '600001', before: 5, after: 1, pe: 10, medianPe: 20, industry: '银行',
            growing: 3, period: '2026-09-30', streak: 3, peers: 15, outcome: 'FILLED', executionDay: last, shares: 200 }] } }],
  };
  batch.studies[0].variantStudy = { capital: 10000, asOf: last, created: last, phases: { holdout: sample, development: sample } };
  render(<CrossSectionResearch campaigns={[batch]} />);
  const panel = within(screen.getByLabelText('单项改进对照'));
  expect(panel.getByRole('button', { name: '估值与集中度' })).toHaveAttribute('aria-pressed', 'true');
  expect(panel.getByText(/盈利与估值可比 512/)).toBeVisible();
  expect(panel.getByText('新增预算 × 75%')).toBeVisible();
  expect(panel.getByText('空仓')).toBeVisible();
  expect(panel.getByText('43.21%')).toBeVisible();
  expect(panel.getByText('-50.00%')).toBeVisible();
  expect(panel.getByText('12-11 买入 200 股')).toBeVisible();
  expect(panel.getByText('1.00')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /两只集中持仓/ }));
  fireEvent.click(panel.getByRole('button', { name: /上一交易日/ }));
  expect(panel.getByText('缺收盘估值')).toBeVisible();
  expect(panel.getByText('旧估值 1', { exact: false })).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /优势持仓加仓/ }));
  expect(panel.getByText('12-11 买入 100 股')).toBeVisible();
  fireEvent.click(panel.getByRole('button', { name: /下一信号日/ }));
  expect(panel.getByText('末位持仓未满最低期限')).toBeVisible();
});
