import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

import { MarketPulseView } from './MarketPulseView';

const workspace = {
  businessDate: '2026-08-21',
  qualityStatus: 'PARTIAL',
  generatedAt: '2026-08-23T18:00:00',
  warnings: ['行业宽度未接入，评分已降低置信度', '当前没有同时通过行业轮动与模型门禁的研究候选'],
  dailyReview: {
    businessDate: '2026-08-21',
    headline: '急跌后缩量修复，反弹持续性仍需量能确认',
    indexOverview: '创业板指领涨（+1.43%），上证指数相对偏弱（+0.04%），指数风格分化明显',
    breadthConclusion: '上涨比例 63%，上涨扩散较强；涨跌中位数 +0.70%',
    leadingSectors: ['创新药：5日+5.80%，轮动分78，阶段持续'],
    weakeningSectors: ['半导体：1日+0.37%，5日-2.10%，阶段弱势'],
    confirmedEvents: ['创新药：mRNA 肿瘤疫苗临床数据更新（事件82 / 行情78）'],
    riskSignals: ['量能偏弱：5日/20日平均成交额比仅 0.81', '没有股票同时通过行业轮动与模型门禁，研究候选保持为空'],
    nextSessionWatchlist: ['两市成交额能否重新放大，并与指数方向形成同向确认'],
    evidence: ['全A上涨比例 63%，涨跌中位数 +0.70%'],
    qualityStatus: 'PARTIAL'
  },
  historyPoints: [
    { businessDate: '2026-08-21', marketStage: 'RANGE_ROTATION', confidenceScore: 72, advanceRatio: 0.63, totalAmount: 2300000000000, medianChangePct: 0.7, leadingSectorName: '创新药', leadingSectorScore: 78, headline: '急跌后缩量修复，反弹持续性仍需量能确认', qualityStatus: 'PARTIAL' },
    { businessDate: '2026-08-20', marketStage: 'POST_SELL_OFF_REPAIR', confidenceScore: 68, advanceRatio: 0.55, totalAmount: 2100000000000, medianChangePct: 0.3, leadingSectorName: '贵金属', leadingSectorScore: 70, headline: '急跌后进入修复', qualityStatus: 'PARTIAL' },
    { businessDate: '2026-08-19', marketStage: 'SELL_OFF', confidenceScore: 83, advanceRatio: 0.18, totalAmount: 2500000000000, medianChangePct: -2.1, leadingSectorName: '银行', leadingSectorScore: 66, headline: '风险偏好快速收缩，市场进入集中调整', qualityStatus: 'PARTIAL' },
    { businessDate: '2026-08-18', marketStage: 'RANGE_ROTATION', confidenceScore: 70, advanceRatio: 0.42, totalAmount: 2200000000000, medianChangePct: -0.2, leadingSectorName: '种植业与林业', leadingSectorScore: 71, headline: '高位分歧加大，防御方向相对占优', qualityStatus: 'PARTIAL' },
    { businessDate: '2026-08-17', marketStage: 'TREND_EXPANSION', confidenceScore: 80, advanceRatio: 0.72, totalAmount: 2300000000000, medianChangePct: 1.2, leadingSectorName: '半导体', leadingSectorScore: 82, headline: '放量上行，科技主线与市场宽度共振', qualityStatus: 'PARTIAL' }
  ],
  breadth: {
    businessDate: '2026-08-21', sourceCode: 'AKSHARE_EASTMONEY_A_SPOT', sourceFamily: 'EASTMONEY',
    qualityStatus: 'FRESH_PRIMARY', advanceCount: 3200, declineCount: 1800, flatCount: 100,
    validCount: 5100, advanceRatio: 3200 / 5100, totalAmount: 2300000000000,
    limitUpCount: 68, limitDownCount: 4, medianChangePct: 0.7,
    returnDistribution: [
      { code: 'DOWN_7', label: '≤ -7%', count: 80, ratio: 80 / 5100 },
      { code: 'DOWN_3_7', label: '-7% ~ -3%', count: 420, ratio: 420 / 5100 },
      { code: 'DOWN_0_3', label: '-3% ~ 0', count: 1300, ratio: 1300 / 5100 },
      { code: 'FLAT', label: '0', count: 100, ratio: 100 / 5100 },
      { code: 'UP_0_3', label: '0 ~ 3%', count: 2480, ratio: 2480 / 5100 },
      { code: 'UP_3_7', label: '3% ~ 7%', count: 320, ratio: 320 / 5100 },
      { code: 'UP_7', label: '≥ 7%', count: 400, ratio: 400 / 5100 }
    ],
    trendBreadth: {
      ma20Ratio: 0.61, ma20ValidCount: 5080, ma60Ratio: 0.56, ma60ValidCount: 5020,
      ma120Ratio: 0.51, ma120ValidCount: 4950, ma250Ratio: 0.47, ma250ValidCount: 4800
    },
    newHighLow: {
      high20Count: 88, low20Count: 23, valid20Count: 5080,
      high60Count: 51, low60Count: 19, valid60Count: 5020,
      high250Count: 32, low250Count: 14, valid250Count: 4800
    },
    netAdvances: 1400,
    advanceDeclineLine: 8600,
    volumePressure: {
      advanceAmount: 1450000000000, declineAmount: 720000000000, flatAmount: 130000000000,
      advanceAmountRatio: 0.6682027649769585, netAdvancingAmount: 730000000000, trin: 0.81
    },
    breadthMomentum: {
      mcclellanOscillator: 42.5, breadthThrustRatio: 0.57, status: 'RECOVERING'
    },
    history: [
      { businessDate: '2026-08-17', advanceRatio: 0.72, totalAmount: 2300000000000, medianChangePct: 1.2, ma20Ratio: 0.62, ma60Ratio: 0.58, ma120Ratio: 0.52, ma250Ratio: 0.46, newHigh20Count: 95, newLow20Count: 18, netAdvances: 2100, advanceDeclineLine: 6500 },
      { businessDate: '2026-08-18', advanceRatio: 0.42, totalAmount: 2200000000000, medianChangePct: -0.2, ma20Ratio: 0.57, ma60Ratio: 0.55, ma120Ratio: 0.51, ma250Ratio: 0.46, newHigh20Count: 54, newLow20Count: 45, netAdvances: -700, advanceDeclineLine: 5800 },
      { businessDate: '2026-08-19', advanceRatio: 0.18, totalAmount: 2500000000000, medianChangePct: -2.1, ma20Ratio: 0.43, ma60Ratio: 0.49, ma120Ratio: 0.49, ma250Ratio: 0.45, newHigh20Count: 21, newLow20Count: 156, netAdvances: -3200, advanceDeclineLine: 2600 },
      { businessDate: '2026-08-20', advanceRatio: 0.55, totalAmount: 2100000000000, medianChangePct: 0.3, ma20Ratio: 0.48, ma60Ratio: 0.51, ma120Ratio: 0.49, ma250Ratio: 0.46, newHigh20Count: 30, newLow20Count: 40, netAdvances: 500, advanceDeclineLine: 3100 },
      { businessDate: '2026-08-21', advanceRatio: 3200 / 5100, totalAmount: 2300000000000, medianChangePct: 0.7, ma20Ratio: 0.61, ma60Ratio: 0.56, ma120Ratio: 0.51, ma250Ratio: 0.47, newHigh20Count: 88, newLow20Count: 23, netAdvances: 1400, advanceDeclineLine: 4500, advanceAmountRatio: 0.6682, netAdvancingAmount: 730000000000, mcclellanOscillator: 42.5, breadthThrustRatio: 0.57 }
    ],
    changeSummary: {
      previousBusinessDate: '2026-08-20', headline: '市场参与快速扩散', advanceRatioChange: 0.08,
      medianChangePctChange: 0.4, totalAmountChangeRatio: 0.095, ma20RatioChange: 0.13,
      newHighLowBalanceChange: 75, netAdvancesChange: 900,
      changes: ['上涨比例提升 8.0 个百分点', 'MA20 趋势宽度提升 13.0 个百分点', '20日新高减新低改善 75 家', '成交额放大 9.5%']
    },
    interpretation: '主要指数与个股宽度共振走强', warnings: [],
    indices: [
      { code: '000001.SH', name: '上证指数', businessDate: '2026-08-21', close: 3905.2, return1d: 0.6, return5d: -0.3, return20d: 2.1, sourceCode: 'EASTMONEY_DIRECT', qualityStatus: 'FRESH_PRIMARY' },
      { code: '399001.SZ', name: '深证成指', businessDate: '2026-08-21', close: 14094.17, return1d: 0.8, return5d: -0.5, return20d: 3.2, sourceCode: 'EASTMONEY_DIRECT', qualityStatus: 'FRESH_PRIMARY' },
      { code: '399006.SZ', name: '创业板指', businessDate: '2026-08-21', close: 3100, return1d: 1.1, return5d: -1.2, return20d: 4.5, sourceCode: 'EASTMONEY_DIRECT', qualityStatus: 'FRESH_PRIMARY' },
      { code: '000300.SH', name: '沪深300', businessDate: '2026-08-21', close: 4618.9, return1d: 0.5, return5d: -0.2, return20d: 2.0, sourceCode: 'EASTMONEY_DIRECT', qualityStatus: 'FRESH_PRIMARY' },
      { code: '000852.SH', name: '中证1000', businessDate: '2026-08-21', close: 7200, return1d: 0.9, return5d: 0.2, return20d: 5.1, sourceCode: 'EASTMONEY_DIRECT', qualityStatus: 'FRESH_PRIMARY' }
    ]
  },
  regime: {
    businessDate: '2026-08-21',
    trendState: 'RANGE',
    liquidityState: 'SHRINKING',
    riskAppetiteState: 'NEUTRAL',
    rotationState: 'FAST',
    marketStage: 'RANGE_ROTATION',
    confidenceScore: 72,
    qualityStatus: 'PARTIAL',
    explanation: '震荡轮动：趋势与流动性尚未形成同向突破',
    evidence: ['20日收益 1.20%，价格相对MA20 0.30%'],
    features: { return1d: 0.006, return5d: -0.012, return20d: 0.012, amountRatio5To20: 0.81, maxDrawdown20: -0.042, volatility20: 0.24, sectorDispersion: 0.028 }
  },
  recentRegimes: [
    { businessDate: '2026-08-21', marketStage: 'RANGE_ROTATION', confidenceScore: 72, features: { return1d: 0.006 } },
    { businessDate: '2026-08-20', marketStage: 'POST_SELL_OFF_REPAIR', confidenceScore: 68, features: { return1d: 0.012 } },
    { businessDate: '2026-08-19', marketStage: 'SELL_OFF', confidenceScore: 83, features: { return1d: -0.034 } }
  ],
  sectors: [
    { sectorCode: 'BK1040', sectorName: '创新药', return1d: 2.1, return5d: 5.8, mainNetInflow: 3200000000, rotationScore: 78, stage: 'PERSISTENT', explanations: ['5日收益 5.80%'], rotationTrail: [
      { businessDate: '2026-08-18', relativeStrength: -0.8, relativeMomentum: 0.3 },
      { businessDate: '2026-08-19', relativeStrength: -0.2, relativeMomentum: 0.7 },
      { businessDate: '2026-08-20', relativeStrength: 0.6, relativeMomentum: 1.0 },
      { businessDate: '2026-08-21', relativeStrength: 1.8, relativeMomentum: 0.6 }
    ] },
    { sectorCode: 'BK0737', sectorName: '贵金属', return1d: 0.8, return5d: 2.2, mainNetInflow: 1100000000, rotationScore: 61, stage: 'EMERGING', explanations: ['资金排名较前次改善'], rotationTrail: [
      { businessDate: '2026-08-20', relativeStrength: 0.4, relativeMomentum: -0.2 },
      { businessDate: '2026-08-21', relativeStrength: 0.1, relativeMomentum: -0.5 }
    ] }
  ],
  eventConfirmations: [
    { radarEventId: 7, title: 'mRNA 肿瘤疫苗临床数据更新', sectorName: '创新药', eventScore: 82, marketReactionScore: 78, confirmationState: 'CONFIRMED', eligibleForRanking: true, evidence: ['事件与市场同向确认'] }
  ],
  candidates: [
    { instrumentCode: '600000.SH', name: '示例医药', researchRank: 1, calibratedProbability: 0.67, healthStatus: 'HEALTHY', sectorName: '创新药', sectorStage: 'PERSISTENT', whyNow: '行业持续且股票模型通过稳健性门禁', reasons: ['模型排名第 1'], risks: ['行业进入拥挤阶段'], invalidationConditions: ['行业轮动阶段转弱'] }
  ]
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input);
    const data = path.endsWith('/dates') ? ['2026-08-21', '2026-08-17']
      : path.endsWith('/refresh') && options?.method === 'POST' ? { status: 'SUCCEEDED' }
        : path.includes('/backfill?') && options?.method === 'POST' ? { status: 'SUCCEEDED', results: workspace.historyPoints }
          : path.endsWith('/2026-08-17') ? { ...workspace, businessDate: '2026-08-17', breadth: { ...workspace.breadth, businessDate: '2026-08-17' }, dailyReview: { ...workspace.dailyReview, businessDate: '2026-08-17', headline: '放量上行，科技主线与市场宽度共振' } }
        : workspace;
    return Promise.resolve({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ success: true, code: 'SUCCESS', message: 'success', traceId: 'trace', timestamp: '2026-08-23T10:00:00Z', data })
    });
  }));
});

test('keeps market pulse at sector level and hands stock selection to stock discovery', async () => {
  const onOpenStockDiscovery = vi.fn();
  render(<MarketPulseView addToast={vi.fn()} setMessage={vi.fn()} onOpenStockDiscovery={onOpenStockDiscovery} />);

  fireEvent.click(await screen.findByRole('tab', { name: '今日雷达' }));
  expect(await screen.findByRole('heading', { name: '震荡轮动' })).toBeInTheDocument();
  expect(screen.getByText('交易日 15:30')).toBeInTheDocument();
  expect(screen.getByText('错过后每小时补跑')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '急跌后缩量修复，反弹持续性仍需量能确认' })).toBeInTheDocument();
  expect(screen.queryByText('指数全景')).not.toBeInTheDocument();
  expect(screen.queryByText(/创业板指领涨/)).not.toBeInTheDocument();
  expect(screen.queryByText('量化证据')).not.toBeInTheDocument();
  expect(screen.queryByText(/模型门禁/)).not.toBeInTheDocument();
  expect(screen.getAllByText(/上涨比例 63%/)).toHaveLength(1);
  expect(screen.getByRole('heading', { name: '今日结构变化' })).toBeInTheDocument();
  expect(screen.getByText('市场参与快速扩散')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('tab', { name: '市场宽度' }));

  expect(screen.queryByText('市场节奏轨')).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: '震荡轮动' })).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '市场宽度' })).toBeInTheDocument();
  expect(screen.getByLabelText('宽度对照指数')).toHaveValue('000300.SH');
  expect(screen.getByText('3,200 上涨')).toBeInTheDocument();
  expect(screen.getByRole('region', { name: '指数与个股温差' })).toHaveTextContent('2.30 万亿');
  expect(screen.getByRole('heading', { name: '涨跌幅分布' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '趋势宽度' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '新高 / 新低' })).toBeInTheDocument();
  expect(screen.getByText('A-D Line')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '参与与成交配合' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '宽度动量' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '结构变化排序' })).toBeInTheDocument();
  expect(screen.getByText('66.8%')).toBeInTheDocument();
  expect(screen.getByText('7300 亿')).toBeInTheDocument();
  expect(screen.getByText('0.81')).toBeInTheDocument();
  expect(screen.getByText('42.5')).toBeInTheDocument();
  expect(screen.getByText('参与修复')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('tab', { name: '历史演变' }));
  expect(screen.getByRole('region', { name: '市场节奏轨' })).toBeInTheDocument();

  fireEvent.click(screen.getByRole('tab', { name: '市场全景' }));

  expect(screen.queryByRole('tab', { name: '行业轮动' })).not.toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /全行业强弱地图/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '选择行业创新药' }));
  expect(screen.getByRole('heading', { name: '创新药' })).toBeInTheDocument();
  expect(screen.getByRole('img', { name: '行业相对强度与动量轮动尾迹' })).toBeInTheDocument();
  expect(document.querySelectorAll('.mpa-rotation-point')).toHaveLength(2);
  expect(screen.getByText('领先 · 轮动加速')).toBeInTheDocument();
  expect(screen.getByRole('region', { name: '行业催化' })).toHaveTextContent('mRNA 肿瘤疫苗临床数据更新');
  expect(screen.queryByRole('heading', { name: '示例医药' })).not.toBeInTheDocument();
  expect(screen.queryByText('股票研究候选')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '进入行业研究 →' }));
  expect(onOpenStockDiscovery).toHaveBeenCalledWith(expect.objectContaining({ businessDate: '2026-08-21', preferredSectors: ['创新药'] }));
  expect(screen.queryByText('研究边界')).not.toBeInTheDocument();
  expect(screen.queryByText('数据说明')).not.toBeInTheDocument();
});

test('opens daily reading by default and switches to historical evolution', async () => {
  render(<MarketPulseView addToast={vi.fn()} setMessage={vi.fn()} />);

  expect(await screen.findByRole('tab', { name: '今日速读' })).toHaveAttribute('aria-selected', 'true');
  fireEvent.click(screen.getByRole('tab', { name: '历史演变' }));

  expect(screen.getByRole('heading', { name: '近 20 日市场演变' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '60 日市场内部轨迹' })).toBeInTheDocument();
  expect(screen.getByText('60D INTERNALS')).toBeInTheDocument();
  expect(screen.getByText('贵金属')).toBeInTheDocument();
  expect(screen.getByText('2.10 万亿')).toBeInTheDocument();
});

test('opens the market transition cockpit from the dedicated tab', async () => {
  render(<MarketPulseView addToast={vi.fn()} setMessage={vi.fn()} />);

  fireEvent.click(await screen.findByRole('tab', { name: '转折与情景' }));

  expect(screen.getByRole('heading', { name: '市场转折雷达' })).toBeInTheDocument();
  expect(screen.getByRole('img', { name: '十日市场状态迁移轨迹' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '下一交易日情景' })).toBeInTheDocument();
});

test('keeps a manual recovery action beside the automatic schedule', async () => {
  const addToast = vi.fn();
  render(<MarketPulseView addToast={addToast} setMessage={vi.fn()} />);

  fireEvent.click(await screen.findByRole('button', { name: '立即补刷新' }));

  await waitFor(() => expect(addToast).toHaveBeenCalledWith('2026-08-21 市场机会判断已补刷新', 'success'));
  expect(fetch).toHaveBeenCalledWith('/api/market-pulse/refresh', expect.objectContaining({ method: 'POST' }));
  expect(fetch).toHaveBeenCalledWith('/api/market-pulse/2026-08-21', expect.any(Object));
});

test('backfills the selected historical date and stays on that date after refresh', async () => {
  const addToast = vi.fn();
  render(<MarketPulseView addToast={addToast} setMessage={vi.fn()} />);
  fireEvent.click(await screen.findByRole('tab', { name: '今日雷达' }));
  await screen.findByRole('button', { name: '立即补刷新' });
  fireEvent.change(screen.getByLabelText('历史截面'), { target: { value: '2026-08-17' } });
  await screen.findByRole('heading', { name: '放量上行，科技主线与市场宽度共振' });
  vi.mocked(fetch).mockClear();

  fireEvent.click(screen.getByRole('button', { name: '立即补刷新' }));

  await waitFor(() => expect(addToast).toHaveBeenCalledWith('2026-08-17 市场机会判断已补刷新', 'success'));
  expect(fetch).toHaveBeenCalledWith(
    '/api/market-pulse/backfill?startDate=2026-08-17&endDate=2026-08-17',
    expect.objectContaining({ method: 'POST' })
  );
  expect(fetch).toHaveBeenCalledWith('/api/market-pulse/2026-08-17', expect.any(Object));
  expect(fetch).not.toHaveBeenCalledWith('/api/market-pulse/refresh', expect.any(Object));
  expect(fetch).not.toHaveBeenCalledWith('/api/market-pulse/latest', expect.any(Object));
  expect(screen.getByLabelText('历史截面')).toHaveValue('2026-08-17');
});

test('reports a historical backfill failure even when the HTTP request succeeds', async () => {
  const addToast = vi.fn();
  render(<MarketPulseView addToast={addToast} setMessage={vi.fn()} />);
  fireEvent.click(await screen.findByRole('tab', { name: '今日雷达' }));
  await screen.findByRole('button', { name: '立即补刷新' });
  fireEvent.change(screen.getByLabelText('历史截面'), { target: { value: '2026-08-17' } });
  await screen.findByRole('heading', { name: '放量上行，科技主线与市场宽度共振' });
  vi.mocked(fetch).mockResolvedValueOnce({
    ok: true, status: 200,
    text: async () => JSON.stringify({ success: true, code: 'SUCCESS', message: 'success', traceId: 'trace', timestamp: '2026-08-23T10:00:00Z', data: {
      status: 'FAILED', results: [], failures: { '2026-08-17': '行情历史获取失败' }
    } })
  } as Response);

  fireEvent.click(screen.getByRole('button', { name: '立即补刷新' }));

  await waitFor(() => expect(addToast).toHaveBeenCalledWith('行情历史获取失败', 'error'));
  expect(addToast).not.toHaveBeenCalledWith(expect.any(String), 'success');
  expect(screen.getByLabelText('历史截面')).toHaveValue('2026-08-17');
});

test('does not write automatically from the page when market breadth is unavailable', async () => {
  let latestCalls = 0;
  vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input);
    let data: unknown;
    if (path.endsWith('/dates')) {
      data = ['2026-08-21'];
    } else if (path.endsWith('/refresh') && options?.method === 'POST') {
      data = { status: 'SUCCEEDED' };
    } else {
      if (path === '/api/market-pulse/latest') {
        latestCalls += 1;
      }
      data = latestCalls === 1
        ? { ...workspace, breadth: { businessDate: '2026-08-21', qualityStatus: 'UNAVAILABLE' } }
        : workspace;
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        success: true, code: 'SUCCESS', message: 'success', traceId: 'trace',
        timestamp: '2026-08-23T10:00:00Z', data
      })
    });
  }));

  render(<MarketPulseView addToast={vi.fn()} setMessage={vi.fn()} />);

  fireEvent.click(await screen.findByRole('tab', { name: '今日雷达' }));
  expect(await screen.findByRole('heading', { name: '震荡轮动' })).toBeInTheDocument();
  await waitFor(() => expect(latestCalls).toBe(1));
  expect(fetch).not.toHaveBeenCalledWith(
    '/api/market-pulse/refresh',
    expect.objectContaining({ method: 'POST' })
  );
});

test('does not write automatically from the page when historical breadth is incomplete', async () => {
  let latestCalls = 0;
  vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input);
    let data: unknown;
    if (path.endsWith('/dates')) {
      data = ['2026-08-21'];
    } else if (path.endsWith('/refresh') && options?.method === 'POST') {
      data = { status: 'SUCCEEDED' };
    } else {
      if (path === '/api/market-pulse/latest') {
        latestCalls += 1;
      }
      data = latestCalls === 1
        ? {
            ...workspace,
            historyPoints: [{ ...workspace.historyPoints[0], advanceRatio: undefined, totalAmount: undefined }]
          }
        : workspace;
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        success: true, code: 'SUCCESS', message: 'success', traceId: 'trace',
        timestamp: '2026-08-23T10:00:00Z', data
      })
    });
  }));

  render(<MarketPulseView addToast={vi.fn()} setMessage={vi.fn()} />);

  fireEvent.click(await screen.findByRole('tab', { name: '今日雷达' }));
  expect(await screen.findByRole('heading', { name: '震荡轮动' })).toBeInTheDocument();
  await waitFor(() => expect(latestCalls).toBe(1));
  expect(fetch).not.toHaveBeenCalledWith(
    '/api/market-pulse/refresh',
    expect.objectContaining({ method: 'POST' })
  );
});

test('backfills the five requested days and opens one historical review', async () => {
  const addToast = vi.fn();
  render(<MarketPulseView addToast={addToast} setMessage={vi.fn()} />);

  fireEvent.click(await screen.findByRole('tab', { name: '历史演变' }));
  expect(screen.getByLabelText('结束日')).toHaveValue('2026-08-21');
  fireEvent.change(screen.getByLabelText('起始日'), { target: { value: '2026-08-11' } });
  expect(screen.getByRole('button', { name: '重算区间快照' })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('起始日'), { target: { value: '2026-08-17' } });
  fireEvent.click(screen.getByRole('button', { name: '重算区间快照' }));

  await waitFor(() => expect(fetch).toHaveBeenCalledWith(
    '/api/market-pulse/backfill?startDate=2026-08-17&endDate=2026-08-21',
    expect.objectContaining({ method: 'POST' })
  ));
  expect(screen.getAllByRole('button', { name: '查看当日复盘' })).toHaveLength(5);

  fireEvent.click(screen.getAllByRole('button', { name: '查看当日复盘' })[4]);

  await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/market-pulse/2026-08-17', expect.any(Object)));
  expect(await screen.findByRole('heading', { name: '放量上行，科技主线与市场宽度共振' })).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: '今日雷达' })).toHaveAttribute('aria-selected', 'true');
});
