import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { ShadowPerformance, ShadowRanking } from './OvernightShadow';
import type { ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const forward: ShadowSummary = {
  origin: 'FORWARD', start: null, end: null, through: '2026-12-12T20:00', groups: [], directions: [], accounts: [],
};
const replay: ShadowSummary = {
  ...forward, origin: 'REPLAY', start: '2026-11-10', end: '2026-12-10',
  directions: [{ cutoff: '15:00', days: 8, count: 32, original: .25, shadow: .26,
    originalHit: .5, shadowHit: .44, actualUp: .6 }],
  groups: [{ cutoff: '14:30', target: 'OPEN', method: 'selected', k: 3, windows: 10, paired: 8,
    original: -.03, shadow: -.01, winRate: .3, originalWinRate: .4 }],
  accounts: [{ cutoff: '14:30', capital: 10000, end: '2026-12-11', method: 'selected',
    windows: 10, return: -.1, drawdown: -.12, fees: 51, fills: 10, unfilled: 3, remaining: 1, warnings: 0 }],
};

test('separates replay, frozen observations, holding errors and independent budgets', async () => {
  const data = { start: '', end: '', groups: [], shadow: { forward, replay } };
  const view = render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  expect(screen.getByText('8 / 10')).toBeVisible();
  expect(screen.getByText('+2.00')).toBeVisible();
  expect(screen.getByText('-10.00%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '10 万元' }));
  expect(screen.queryByText('-10.00%')).toBeNull();
  expect(screen.getByText('所选本金暂无账户记录。')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '1 万元' }));
  expect(screen.getByText('-10.00%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '前 5 名' }));
  expect(screen.queryByText('8 / 10')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/等待首个窗口/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  view.rerender(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByText('0.2600')).toBeVisible();
  expect(screen.queryByText('前 5 名')).toBeNull();
});

test('keeps the frozen score order, switches the 10:00 comparator and opens the correct code', async () => {
  const pick = vi.fn();
  const training = { days: 10, samples: 128, minimumDays: 8, through: '2026-12-09T15:10', pairedDays: 0 };
  const job: OvernightAutomationJob = {
    key: 'test', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:30', shadowStudy: {
      origin: 'LATE', computedAt: '2026-12-10T14:36:03', costBps: 20, count: 3,
      targets: { OPEN: training, '10:00': { ...training, rows: [
        { code: 'A', reportId: '1', score: 1, expected: -.012, riskScore: .4, lossProbability: .2 },
        { code: 'B', reportId: '2', score: 0, expected: .01, riskScore: .6, lossProbability: null },
      ] } },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  expect(screen.getByText(/超时，仅供回看/)).toBeVisible();
  expect(screen.getByRole('button', { name: /1\s+A/ })).toBeVisible();
  await userEvent.click(screen.getByText('10:00 涨跌风险对照'));
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
  await userEvent.click(screen.getByText('开盘'));
  expect(screen.getByText(/收益无区分度/)).toBeVisible();
});

test('keeps the staged comparison, recall, same-day benchmarks and original experiments distinct', async () => {
  const data = { start: '', end: '', groups: [], shadow: { forward, replay: { ...replay,
    stagedVersion: 'overnight-staged-v3',
    stagedDirections: [{ ...replay.directions[0], cutoff: '14:30', fallback: 4, recallDays: 7, originalRecall: .3,
      shadowRecall: .1, topDays: 6, topWindows: 8, originalTop: .44, shadowTop: .47 }],
    groups: [...replay.groups, { ...replay.groups[0], method: 'staged' as const, betterDays: 4, worstLeaveOneOut: -.002 }],
    accounts: [...replay.accounts, { ...replay.accounts[0], method: 'staged' as const, return: -.05 }],
  } } };
  render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  expect(screen.getByText('4 / 32 条')).toBeVisible();
  expect(screen.getByText('全判不涨命中率')).toHaveTextContent('40.0%');
  expect(screen.getByText('30.0% → 10.0%')).toBeVisible();
  expect(screen.getByText('44.0% → 47.0%')).toBeVisible();
  expect(screen.getByText('-0.200')).toBeVisible();
  expect(screen.getByText('-5.00%')).toBeVisible();
  expect(screen.queryByText('-10.00%')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '原 V2 实验' }));
  expect(screen.getByText('-10.00%')).toBeVisible();
  expect(screen.queryByText('-0.200')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.queryByText('-5.00%')).toBeNull();
  expect(screen.getByText(/等待首个窗口/)).toBeVisible();
});

test('shows both return legs and keeps fallback votes out of the blended direction order', async () => {
  const pick = vi.fn();
  const training = { days: 10, samples: 104, minimumDays: 8, through: '2026-12-09T15:10' };
  const job: OvernightAutomationJob = {
    key: 'tail', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:30', shadowStudy: {
      origin: 'FORWARD', computedAt: '2026-12-10T14:31:00', costBps: 20, count: 3,
      targets: { '10:00': { ...training, pairedDays: 0 } },
      staged: { version: 'v3', marketCount: 2,
        direction: { ...training, rows: [
          { code: 'A', reportId: '1', calibrated: .9, fallback: true, sources: ['index'] },
          { code: 'B', reportId: '2', calibrated: .51, sources: ['index', 'context'] },
        ] },
        targets: { OPEN: training, '10:00': { ...training, rows: [
          { code: 'A', reportId: '1', opening: -.01, increment: .03, expected: .02 },
          { code: 'B', reportId: '2', opening: .02, increment: -.04, expected: -.02 },
        ] } },
      },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  await userEvent.click(screen.getByRole('button', { name: '分段与融合' }));
  expect(screen.getByText('+3.00%')).toBeVisible();
  expect(screen.getByRole('button', { name: /1\s+A/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收盘上涨概率' }));
  expect(screen.getByRole('button', { name: /—\s+A/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
  await userEvent.click(screen.getByRole('button', { name: '仅按开盘' }));
  expect(screen.getByRole('button', { name: /1\s+B/ })).toBeVisible();
});

const audit = {
  start: '2026-11-30', end: '2026-12-10', createdAt: '2026-12-06T22:15', labelsThrough: '2026-12-04T15:00',
  trainingDays: 180, samples: 20667, rankSamples: 20154, calibrationDays: 35, threshold: .47,
  holdout: { start: '2026-10-23', end: '2026-12-03', days: 30, samples: 3534, threshold: .48,
    brier: .24, precision: .45, recall: .23, falsePositive: .18, upRate: .4, rankDays: 26, topExcess: -.001 },
};

test('shows additive calls, actual coverage and only matched accounts for the selected experiment', async () => {
  const data = { start: '', end: '', groups: [], shadow: {
    forward: { ...forward, continuationVersion: 'v3' }, replay: { ...replay,
      continuationVersion: 'v3', continuationAudits: { '14:30': audit },
      continuationDirections: [{ ...replay.directions[0], cutoff: '14:30', fallback: 4, recallDays: 7, addedUp: 1, added: 2,
        originalRecall: .3, fixedRecall: .15, shadowRecall: .33, originalCallRate: .2, fixedCallRate: .1, shadowCallRate: .25,
        originalPrecision: .48, fixedPrecision: .57, shadowPrecision: .49, originalPrecisionDays: 7, fixedPrecisionDays: 5,
        shadowPrecisionDays: 8, originalFalsePositive: .12, fixedFalsePositive: .05, shadowFalsePositive: .14 }],
      groups: [...replay.groups, { ...replay.groups[0], method: 'continuation' as const, target: '10:00' as const }],
      accounts: [...replay.accounts, { ...replay.accounts[0], method: 'continuation' as const, return: -.02 }],
    },
  } };
  render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  expect(screen.queryByText('-2.00%')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '上涨识别' }));
  expect(screen.getByText(/2026-11-30 — 2026-12-10/)).toBeVisible();
  expect(screen.getByText('28 / 32 条')).toBeVisible();
  expect(screen.getByText('1 / 2 条')).toBeVisible();
  expect(screen.getByText('57.0% · 5 日')).toBeVisible();
  expect(screen.getByText('-2.00%')).toBeVisible();
  expect(screen.queryByText('-10.00%')).toBeNull();
  await userEvent.click(screen.getByText(/查看研究池留出检验/));
  expect(screen.getByText(/2026-10-23 — 2026-12-03/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '14:45' }));
  expect(screen.queryByText('28 / 32 条')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/暂无可核验/)).toBeVisible();
});

test('keeps the frozen relative return ranking separate from the direction watch list', async () => {
  const pick = vi.fn();
  const rows = [
    { code: 'A', reportId: '1', fallback: true, calibrated: .32, watch: false },
    { code: 'B', reportId: '2', fallback: false, calibrated: .49, watch: true, supplement: true,
      last15: .01, drawdown: -.02, relativeAmount: 2.1 },
  ];
  const job: OvernightAutomationJob = {
    key: 'job', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:45', shadowStudy: {
      origin: 'FORWARD', computedAt: '2026-12-10T14:46', costBps: 20, count: 2,
      targets: { '10:00': { days: 0, samples: 0, minimumDays: 8, through: null, pairedDays: 0 } },
      continuation: { ...audit, direction: { rows }, ranking: rows },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  await userEvent.click(screen.getByRole('button', { name: '上涨识别' }));
  expect(screen.getByText('32.0% · 原值')).toBeVisible();
  expect(screen.getByText('补充关注')).toBeVisible();
  expect(screen.getByRole('button', { name: /1\s+A/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收盘上涨概率' }));
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
});

test('isolates the 14:45 scan comparison, its evaluation dates, exclusions and books', async () => {
  const scan = { version: 'v2', windows: 0, groups: [] };
  const metrics = { ...replay.directions[0], cutoff: '14:45', recallDays: 8, addedUp: 1, added: 3,
    originalRecall: .2, fixedRecall: .15, shadowRecall: .15, originalCallRate: .18, fixedCallRate: .17, shadowCallRate: .17,
    originalPrecision: .48, fixedPrecision: .34, shadowPrecision: .34, originalPrecisionDays: 6, fixedPrecisionDays: 5,
    shadowPrecisionDays: 5, originalFalsePositive: .14, fixedFalsePositive: .16, shadowFalsePositive: .16 };
  const data = { start: '', end: '', groups: [], shadow: {
    forward: { ...forward, scanPath: scan }, replay: { ...replay, scanPath: {
      ...scan, windows: 8, count: 32, verified: 29, mixedSources: 15, dropped: 2, droppedUp: 2,
      start: '2026-11-24', end: '2026-12-10', reasons: { UNPAIRED_QUOTE: 3 }, scanControl: metrics, scanPath: metrics,
      groups: [{ k: 3, paired: 7, windows: 8, original: -.002, single: -.0025, shadow: -.008,
        beatOriginal: 2, withoutBestOriginal: -.0078 }],
    }, accounts: [{ ...replay.accounts[0], method: 'scanPath' as const, cutoff: '14:45', return: -.11 }] },
  } };
  render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  expect(screen.queryByText('尾盘变化')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '14:45' }));
  await userEvent.click(screen.getByRole('button', { name: '尾盘变化' }));
  expect(screen.getByText(/2026-11-24 — 2026-12-10/)).toBeVisible();
  expect(screen.getByText('29 / 32 条')).toBeVisible();
  expect(screen.getByText('-0.780')).toBeVisible();
  expect(screen.getByText('-11.00%')).toBeVisible();
  await userEvent.click(screen.getByText(/扫描口径与回退/));
  expect(screen.getByText(/报价或成交额无法配对 3 条/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/等待 14:45/)).toBeVisible();
  expect(screen.queryByText('-11.00%')).toBeNull();
});

test('opens the correct stock when reordering the frozen scan corrections', async () => {
  const pick = vi.fn();
  const rows = [
    { code: 'A', reportId: 'a', original: .39, calibrated: .39, fallback: true, reason: 'NO_MIDPOINT' },
    { code: 'B', reportId: 'b', original: .48, calibrated: .51, fallback: false,
      sameSource: { move: -.015, turnoverShare: .04, start: '2026-12-10T14:35:25', end: '2026-12-10T14:44:05' },
      path: {
      move: .011, lastMove: -.004, vsEarlierHigh: -.025, turnoverRatio: 1.61, sources: ['x', 'y'], observed: [],
    } },
  ];
  const fit = { days: 8, samples: 130, through: '2026-12-08T15:01' };
  const job: OvernightAutomationJob = {
    key: 'job', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:45', shadowStudy: {
      origin: 'FORWARD', computedAt: '2026-12-10T14:46', costBps: 20, count: 2,
      targets: { '10:00': { ...fit, minimumDays: 8, pairedDays: 0 } },
      scanPath: { scanPath: { ranking: rows, direction: { rows } }, scanControl: { ranking: rows, direction: { rows } },
        directionFit: fit, rankFit: fit },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  await userEvent.click(screen.getByRole('button', { name: '尾盘变化' }));
  expect(screen.getByText(/缺少有效中间报价/)).toBeVisible();
  expect(screen.getByText('跨源')).toBeVisible();
  expect(screen.getByText('14:35:25 — 14:44:05')).toBeVisible();
  expect(screen.getByText('未取得同源报价')).toBeVisible();
  expect(screen.getByText('1.61 倍')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收盘上涨概率' }));
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
});

const market = { regime: 'BROAD_UP', breadth: .708, quotes: 3010, receivedAt: '2026-12-10T14:23:30', mean: .012 };
const directionFit = { days: 9, samples: 160, through: '2026-12-09T15:01' };

test('keeps market evidence, lane results and books scoped to the active origin, cutoff and mode', async () => {
  const metric = { ...replay.directions[0], originalFalsePositive: .12, shadowFalsePositive: .15,
    originalFalsePositiveDays: 4, shadowFalsePositiveDays: 4, recallDays: 3 };
  const bucket = { count: 4, windows: 3, actualUp: .45, actualUpDays: 2, original: .243, shadow: .25,
    net: .03, netDays: 1, relativeNet: null, relativeNetDays: 0 };
  const env = { start: '2026-12-07', end: '2026-12-10', windows: 4, count: 30, covered: 22, latest: market,
    marketUp: metric, industryUp: metric, calibrated: metric, directionFit, rankFit: directionFit,
    groups: [{ k: 3, paired: 2, windows: 4, original: -.003, single: -.005, shadow: .01 }],
    regimes: [{ ...bucket, name: 'BROAD_UP' }], industries: [{ ...bucket, name: 'UNKNOWN' }],
    lanes: [{ ...bucket, name: 'BROAD_RESEARCH' }] };
  const data = { start: '', end: '', groups: [], shadow: {
    forward: { ...forward, environmentVersion: 'v1', environments: {} },
    replay: { ...replay, environmentVersion: 'v1', environments: { '14:30': env, '15:00': { ...env, groups: [], lanes: [] } },
      accounts: [...replay.accounts, { ...replay.accounts[0], method: 'envPool' as const, return: -.031 }] },
  } };
  const view = render(<ShadowPerformance mode="TAIL_ENTRY" data={data} />);
  await userEvent.click(screen.getByRole('button', { name: '市场与行业' }));
  expect(screen.getByText(/2026-12-07 — 2026-12-10/)).toBeVisible();
  expect(screen.getByText('22 / 30 条')).toBeVisible();
  expect(screen.getByText('-3.10%')).toBeVisible();
  expect(screen.queryByText('-10.00%')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '行业联动' }));
  expect(screen.getByText('同行覆盖不足')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '候选来源' }));
  expect(screen.getByText('分散观察')).toBeVisible();
  expect(screen.getByText('无完整日')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '14:45' }));
  expect(screen.getByText(/等待 14:45 的市场/)).toBeVisible();
  expect(screen.queryByText('-3.10%')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '14:30' }));
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/等待 14:30 的市场/)).toBeVisible();
  expect(screen.queryByText('22 / 30 条')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  view.rerender(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByText('再加行业')).toBeVisible();
  expect(screen.queryByRole('button', { name: '候选来源' })).toBeNull();
  expect(screen.queryByRole('group', { name: '模拟本金' })).toBeNull();
  expect(screen.queryByText('再加来源')).toBeNull();
});

test('switches from industry-adjusted ranks to frozen close probability without losing the selected stock', async () => {
  const pick = vi.fn();
  const row = { code: 'A', reportId: 'r1', industry: null, lane: null, original: .3, marketUp: .4, industryUp: .4, calibrated: .4 };
  const rows = [row, { ...row, code: 'B', reportId: 'r2', calibrated: .52, lane: 'PRICE_STRENGTH',
    industry: { tone: 'LEADING', industries: ['881111'], peers: 12, universe: 14, mean: .02, breadth: .9 } }];
  const job: OvernightAutomationJob = {
    key: 'job', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '', attempts: 1,
    signalDate: '2026-12-10', cutoff: '14:30', shadowStudy: {
      origin: 'FORWARD', computedAt: '2026-12-10T14:31', costBps: 20, count: 2,
      targets: { '10:00': { ...directionFit, minimumDays: 8, pairedDays: 0 } },
      environment: { market, rows, directionFit, peerRanking: rows, ranking: rows },
    },
  };
  render(<ShadowRanking job={job} onSelect={pick} />);
  await userEvent.click(screen.getByRole('button', { name: '市场与行业' }));
  expect(screen.getByRole('button', { name: /1\s+A/ })).toBeVisible();
  expect(screen.getByText('行业领先 · 12 / 14')).toBeVisible();
  expect(screen.getByText('同行覆盖不足')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收盘上涨概率' }));
  await userEvent.click(screen.getByRole('button', { name: /1\s+B/ }));
  expect(pick).toHaveBeenCalledWith('B');
});

test('separates binary outcomes from the displayed stock calls and excludes replay', async () => {
  const recentHoldings = [{ day: '2026-12-18', target: '2026-12-21', baseline: 1, exDate: 0, pending: 1, unchecked: 2,
    observations: [.45, .5, .55, .47].map(probability => ({ probability, actualUp: true })) }];
  const data = { start: '', end: '', groups: [], shadow: {
    forward: { ...forward, start: '2026-12-18', stagedVersion: 'v3', recentHoldings },
    replay: { ...replay, stagedVersion: 'v3', recentHoldings },
  } };
  render(<ShadowPerformance mode="AFTER_CLOSE_HOLDING" data={data} />);
  expect(screen.getByRole('row', { name: '12-18 → 12-21 2 / 4 4 1 2 1' })).toBeVisible();
  expect(screen.getByText(/排除仅历史比例/)).toHaveTextContent('待结算 1 只次');
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  expect(screen.queryByRole('region', { name: '盘后上涨漏判复核' })).not.toBeInTheDocument();
});
