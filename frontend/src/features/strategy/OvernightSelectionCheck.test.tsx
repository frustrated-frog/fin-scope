import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { OvernightSelectionCheck } from './OvernightSelectionCheck';
import type { SelectionGroup } from './overnightTailSelectionTypes';
import type { ShadowSummary } from './overnightShadowTypes';

function group(segment: SelectionGroup['segment'], cutoff: string, costBps = 20): SelectionGroup {
  const original = { net: .01, profit: 1 / 3, loss: 1 / 3 };
  const selected = { net: -.01, profit: 2 / 3, loss: 0 };
  const top = { paired: 1, windows: 2, tied: 0, pending: 1, short: 0, original, selected,
    includingTies: { paired: 1, original, selected }, net: { wins: 0, ties: 0, withoutBest: null } };
  const error = { predicted: .3, predictedLoss: .1, mae: .01, profitBrier: .246, lossBrier: .2041 };
  const lists = { original: { c1: 1 / 3 }, selected: { c2: 1 / 3 } };
  return {
    cutoff, costBps, segment, start: '2026-12-17', end: '2026-12-18', top, displayed: top, other: [],
    scores: { days: 1, samples: 7, predictions: 15, actual: .33, actualLoss: .16,
      distribution: error, control: error, selected: { ...error, profitBrier: .21111 } },
    history: [
      { day: '2026-12-17', shared: 7, size: 7, status: 'PAIRED', lists, metrics: { original, selected },
        picks: [{ code: 'c1', name: '原候选', net: .06, difference: -.02 }] },
      { day: '2026-12-18', shared: 6, size: 8, status: 'OPEN', lists, missing: ['c1', 'c2'] },
    ],
    accounts: [{ arm: 'original', capital: 10000, end: '2026-12-18', return: .05, drawdown: -.1, fees: 15,
      fills: 6, unfilled: 1, remaining: 1, warnings: 3 }],
  };
}

function summary(origin: 'REPLAY' | 'FORWARD', groups: SelectionGroup[]): ShadowSummary {
  return { origin, start: null, end: null, through: '2026-12-20T01:40:00', directions: [], groups: [], accounts: [],
    selection: { groups, version: 'v1', target: '10:00', holdoutStart: '2026-12-14', holdoutEnd: '2026-12-18' } };
}

test('keeps forward records separate from the holdout, checks the selected day and discloses missing outcomes', async () => {
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY',
    [group('HOLDOUT', '14:30'), group('DEVELOPMENT', '14:30'), group('HOLDOUT', '14:45')]) };
  render(<OvernightSelectionCheck data={data} />);
  expect(screen.getByRole('button', { name: '留出周' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('完整配对 1 / 2 日')).toBeVisible();
  expect(screen.getByText(/至少 2 个配对日/)).toBeVisible();
  expect(within(screen.getByRole('table', { name: '逐股预测误差' })).getByText('0.2111')).toBeVisible();
  expect(within(screen.getByRole('table', { name: '前三表现' })).getByText('+33.33')).toBeVisible();
  expect(within(screen.getByRole('table', { name: '个股对收益差的贡献' })).getByText('-2.00')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.getByText('缺少可用结算 · c1、c2')).toBeVisible();
  expect(screen.queryByText('原候选')).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('覆盖与并列的影响'));
  expect(screen.getByRole('table', { name: '不同入选范围对照' })).toBeVisible();
  await userEvent.click(screen.getByText(/整手模拟 ·/));
  expect(within(screen.getByRole('table', { name: '两档本金整手模拟' })).getByText('3 项')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/暂无按时冻结/)).toBeVisible();
  expect(screen.queryByText('完整配对 1 / 2 日')).not.toBeInTheDocument();
});

test('prefers frozen results and never pools different cost profiles', async () => {
  const data = { forward: summary('FORWARD', [group('FORWARD', '14:30'), group('FORWARD', '14:30', 35)]),
    replay: summary('REPLAY', [group('HOLDOUT', '14:30')]) };
  render(<OvernightSelectionCheck data={data} />);
  expect(screen.getByRole('button', { name: '前向冻结' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText(/原扫描分时榜对照 · 往返 20/)).toBeVisible();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '成本' }), '35');
  expect(screen.getByText(/原扫描分时榜对照 · 往返 35/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '14:45' }));
  expect(screen.getByText(/14:45 暂无按时冻结/)).toBeVisible();
});


test('compares only complete peer days, marks missing methods and describes fractional ties', async () => {
  const holdout = group('HOLDOUT', '14:30');
  holdout.benchmark = {
    dates: ['2026-12-17'], samples: 7, windows: 2, random: { low: 0, high: 2 / 3 },
    methods: [{ method: 'pool', profit: .4, net: -.025, loss: .3, ic: null, icDays: 0, tied: 0 },
      { method: 'selected', profit: .5, net: -.01, loss: .2, ic: .07, icDays: 1, tied: 1 }],
    unavailable: [{ method: 'direction', available: 0 }],
  };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText('同日排序横评 · 1 种方法 · 完整结算 1 / 2 日'));
  const table = within(screen.getByRole('table', { name: '同日同股排序比较' }));
  expect(table.getByText('+10.00')).toBeVisible();
  expect(table.getByText('+0.070')).toBeVisible();
  expect(table.getByText('1 日')).toBeVisible();
  expect(screen.getByText('0.0% — 66.7%')).toBeVisible();
  expect(screen.getByText(/收盘上涨概率 0\/1 日/)).toBeVisible();
});

test('separates unverified exits from a future settlement date', async () => {
  const holdout = group('HOLDOUT', '14:30');
  holdout.scores.missing = { NOT_DUE: 6, EXIT_UNVERIFIED: 2 };
  holdout.history[1].issues = { c1: 'EXIT_UNVERIFIED', c2: 'EXIT_UNVERIFIED', c3: 'NOT_DUE' };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  render(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText('未到期 6 只次 · 退出无法核验 2 只次')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.getByText('退出无法核验 · c1、c2')).toBeVisible();
  expect(screen.queryByText('等待完整结算')).not.toBeInTheDocument();
});

test('shows the precise exclusion when the original ranking cannot be verified', async () => {
  const holdout = group('HOLDOUT', '14:30');
  holdout.top.pending = 0;
  holdout.top.unverified = 1;
  holdout.history[1] = { ...holdout.history[1], status: 'UNVERIFIED', lists: undefined, missing: undefined };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.getByText(/分时榜无法核验 1 日/)).toBeVisible();
  expect(screen.getByText(/保留联合预测误差/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '个股对收益差的贡献' })).not.toBeInTheDocument();
});

test('uses the board cutoff and distinguishes the displayed source from the common-source check', async () => {
  const late = group('HOLDOUT', '14:45');
  late.history[0].family = 'JOINT';
  late.history[1].family = 'DAILY_MINUTE';
  const estimates = { profit: .25, net: -.01, loss: .25, ic: .1, icDays: 1, tied: 0 };
  late.commonSources = {
    dates: ['2026-12-17'], samples: 6, windows: 2, random: { low: 0, high: 1 },
    methods: ['pool', 'JOINT', 'DAILY_MINUTE', 'selected'].map(method => ({ method, ...estimates })), unavailable: [],
  };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [group('HOLDOUT', '14:30'), late]) };
  let cutoff = '14:45';
  const { rerender } = render(<OvernightSelectionCheck data={data} cutoff={cutoff} onCutoffChange={t => { cutoff = t; }} />);
  expect(screen.getByRole('button', { name: '14:45' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('原榜配对 联合分时 1/1 日 · 日线＋分钟 0/1 日')).toBeVisible();
  await userEvent.click(screen.getByText('固定分时来源复核 · 完整结算 1 / 2 日'));
  const same = within(screen.getByRole('table', { name: '固定分时来源对照' }));
  expect(same.getByText('分时 · 联合分时')).toBeVisible();
  expect(same.getByText('分时 · 日线＋分钟')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '14:30' }));
  expect(cutoff).toBe('14:30');
  rerender(<OvernightSelectionCheck data={data} cutoff={cutoff} />);
  expect(screen.queryByText(/固定分时来源复核/)).not.toBeInTheDocument();
});

test('keeps the random best of all lists separate from the range for one random list', async () => {
  const holdout = group('HOLDOUT', '14:30');
  const base = { profit: 1., net: .01, loss: 0., ic: .1, icDays: 1, tied: 0 };
  holdout.benchmark = {
    dates: ['2026-12-17'], samples: 6, windows: 2, random: { low: 0, high: 1 },
    methods: ['pool', 'selected', 'original'].map(method => ({ method, ...base })), unavailable: [],
    bestOfMany: { observed: 1., methods: 2, distinct: 1, exact: true, draws: 20, atLeast: 1, seed: null },
  };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/同日排序横评/));
  expect(screen.getByText(/2 种排序产生 1 组不同的前三组合/)).toBeVisible();
  expect(screen.getByText('5.0%')).toBeVisible();
  expect(screen.getByText(/遍历全部 20 种分配，其中 1 次/)).toBeVisible();
  holdout.benchmark.bestOfMany = { observed: .7, methods: 2, distinct: 2, exact: false, draws: 20000, atLeast: 4567, seed: 42 };
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText(/模拟 20,000 次，其中 4,567 次/)).toBeVisible();
  expect(screen.getByText('22.8%')).toBeVisible();
});

test('keeps the price comparison visible and checks only verified exits without filling gaps', async () => {
  const holdout = group('HOLDOUT', '14:30');
  holdout.history[0].uncheckedActions = ['c1', 'c5'];
  holdout.actionReview = {
    dates: [], top: { paired: 0 }, scores: { ...holdout.scores, samples: 5, predictions: 5,
      selected: { ...holdout.scores.selected!, profitBrier: .1901 } },
  };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText('上表含未核验的价格收益')).toBeVisible();
  expect(screen.getByText(/当日 2 只已结算股票缺少除权核验/)).toBeVisible();
  expect(within(screen.getByRole('table', { name: '个股对收益差的贡献' })).getByText('＊')).toBeVisible();
  await userEvent.click(screen.getByText(/除权核验 · 个股 5 \/ 7 只次 · 两榜前三 0 \/ 1 日/));
  expect(screen.getByText(/尚无两榜前三都通过除权核验/)).toBeVisible();
  expect(within(screen.getByRole('table', { name: '逐股预测误差' })).getByText('0.2111')).toBeVisible();
  expect(within(screen.getByRole('table', { name: '除权核验后的逐股预测误差' })).getByText('0.1901')).toBeVisible();
  holdout.actionReview.dates = ['2026-12-17'];
  holdout.actionReview.top = holdout.top;
  holdout.history[0].uncheckedActions = ['c5', 'c6'];
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText('核验通过的信号日 · 2026-12-17')).toBeVisible();
  expect(screen.getByRole('table', { name: '除权核验后的前三表现' })).toBeVisible();
  expect(screen.queryByText('＊')).not.toBeInTheDocument();
  holdout.actionReview.scores = holdout.scores;
  holdout.history[0].uncheckedActions = [];
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText(/已结算样本全部通过/)).toBeVisible();
  expect(screen.queryByText('上表含未核验的价格收益')).not.toBeInTheDocument();
});

test('labels the first settlement and audits later revisions on the same picks and dates', async () => {
  const holdout = group('HOLDOUT', '14:45');
  holdout.revisionReview = { changed: 1, unavailable: 1, changedPicks: 1, maxChange: .01234,
    profitFlips: 1, lossFlips: 0, first: { paired: 0 }, latest: { paired: 0 } };
  holdout.history[0].revisions = {
    c1: { first: .06, latest: null, firstAt: '2026-12-18T10:07', latestAt: '2026-12-18T16:51' },
    c2: { first: -.011, latest: .00134, firstAt: '2026-12-18T10:09', latestAt: '2026-12-18T16:51' },
  };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout]) };
  render(<OvernightSelectionCheck data={data} cutoff="14:45" />);
  expect(screen.getByText(/退出 · 首次有效结算/)).toBeVisible();
  await userEvent.click(screen.getByText(/当日结算变化 · 2 只/));
  const table = within(screen.getByRole('table', { name: '当日首次与末次结算' }));
  expect(table.getByText('12-18 10:07')).toBeVisible();
  expect(table.getByText('缺结算')).toBeVisible();
  expect(table.getByText('+0.134%')).toBeVisible();
  expect(within(screen.getByRole('table', { name: '个股对收益差的贡献' })).getByText('+6.00%')).toBeVisible();
  await userEvent.click(screen.getByText(/结算修订 1 \/ 7 只次 · 末次缺失 1 只次/));
  expect(screen.getByText('同日前三 · 末次结算')).toBeVisible();
  expect(screen.getByText(/净收益最大变化 1.234 个百分点/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/当日结算变化/)).not.toBeInTheDocument();
});

test('shows the later settlement clock only for a rechecked replay and keeps the archive on failure', async () => {
  const holdout = group('HOLDOUT', '14:30');
  holdout.settledThrough = '2026-12-21T10:12:30';
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [holdout, group('DEVELOPMENT', '14:30')]) };
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText('历史回放 · 试算 2026-12-20 01:40 · 结算截至 2026-12-21 10:12')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.getByText(/暂无按时冻结/)).toBeVisible();
  expect(screen.queryByText(/结算截至/)).not.toBeInTheDocument();
  delete holdout.settledThrough;
  data.replay.selection!.refreshError = 'ValueError';
  rerender(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByRole('button', { name: '留出周' }));
  expect(screen.getByRole('alert')).toHaveTextContent('当前保留原试算时点的结果');
  expect(screen.getByText('历史回放 · 截至 2026-12-20 01:40')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '开发段' }));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('separates same-stock calibration from the published ranking and follows the selected day', async () => {
  const g = group('HOLDOUT', '14:30');
  g.calibration = { days: 5, samples: 79, legSamples: 76, errors: 0, top: g.top,
    control: .02165, joint: .02151, original: .02497, expected: .02194, opening: .013, increment: .02114 };
  g.history[0].calibration = { status: 'PAIRED', metrics: g.history[0].metrics,
    miss: { code: 'c7', name: '漏选样本', originalRank: 8, original: -.01, expected: .002, actual: .05, inCalibrated: true } };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [g]) };
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/分段校准对照/));
  expect(screen.getByRole('table', { name: '同股分段校准误差' })).toHaveTextContent('2.194');
  expect(screen.getByText(/两段入场价一致 76/)).toHaveTextContent('2.114');
  expect(screen.getByText(/漏选样本/)).toHaveTextContent('进入校准试排前三');
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/漏选样本/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.queryByText(/分段校准对照/)).not.toBeInTheDocument();
});

test('compares half-hour forecasts on paired labels and does not score pending forecasts', async () => {
  const g = group('HOLDOUT', '14:30');
  const morning = { errors: 0, windows: 5, covered: 5, days: 5, candidates: 80, forecasts: 80, samples: 79,
    missing: 1, unchecked: 0, up: 36, called: 25, correct: 36, oldCorrect: 36, coverage: .74255, width: .0541,
    mae: .02123, oldMae: .02114, flatMae: .0212, totalMae: .02154, oldTotalMae: .02194,
    brier: .25135, baseBrier: .24933, intervalScore: .09835, controlScore: .11226 };
  g.calibration = { days: 5, samples: 79, legSamples: 79, errors: 0, top: g.top, morning };
  g.history[0].calibration = { status: 'PAIRED', morning: { ...morning, samples: 15, correct: 7 } };
  const data = { forward: summary('FORWARD', []), replay: summary('REPLAY', [g]) };
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  expect(screen.getByText(/方向命中 36 \/ 79/)).toHaveTextContent('74.3%');
  expect(screen.getByRole('table', { name: '半小时方向与幅度' })).toHaveTextContent('2.123');
  expect(screen.getByRole('table', { name: '半小时概率与区间' })).toHaveTextContent('9.835');
  expect(screen.getByText(/当日早盘半小时/)).toHaveTextContent('7 / 15');
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/当日早盘半小时/)).not.toBeInTheDocument();
  g.calibration.morning = { ...morning, samples: 0, days: 0, missing: 80 };
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText(/暂无有效配对/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '半小时方向与幅度' })).not.toBeInTheDocument();
});

function forwardPool() {
  const g = group('FORWARD', '14:30');
  g.calibration = { days: 1, samples: 6, legSamples: 6, errors: 0, top: g.top, morning: {
    errors: 0, windows: 2, covered: 2, days: 1, candidates: 12, forecasts: 12, samples: 6,
    missing: 6, unchecked: 0, up: 2, called: 3, correct: 3, oldCorrect: 2, brier: .26101, coverage: .7,
  } };
  const base = { correct: 4, called: 4, hits: 2, falseCalls: 2, brier: .25115 };
  const trial = { correct: 5, called: 5, hits: 3, falseCalls: 2, brier: .24989 };
  const stats = { days: 1, samples: 8, forecasts: 14, missing: 4, unchecked: 1, outsideOriginal: 1, up: 4,
    fixed: 2, broken: 1, unscoredChanges: 3, base, trial, history: [
      { day: '2026-12-17', samples: 8, base, trial, changes: [
        { code: '600001.SH', cutoff: '14:45', base: .49, trial: .500001, status: 'PAIRED' as const, up: true },
        { code: '600002.SH', cutoff: '14:30', base: .51, trial: .49, status: 'PAIRED' as const, up: false },
        { code: '600003.SH', cutoff: '14:45', base: .45, trial: .53, status: 'PAIRED' as const, up: false },
        { code: '600004.SH', cutoff: '14:30', base: .48, trial: .51, status: 'UNCHECKED' as const },
        { code: '600005.SH', cutoff: '14:45', base: .5, trial: .51, status: 'OUTSIDE_ORIGINAL' as const },
        { code: '600006.SH', cutoff: '14:45', base: .49, trial: .51, status: 'MISSING' as const },
      ] },
    ] };
  const pool = { ...stats, costBps: 20, version: 'overnight-morning-pool-v1', errors: 0,
    cutoffs: { '14:30': { ...stats, samples: 6, up: 2, base: { ...base, correct: 3, called: 3, hits: 1 },
      trial: { ...trial, correct: 4, called: 2, hits: 1, falseCalls: 1 } } } };
  const forward = summary('FORWARD', [g, { ...g, costBps: 30 }]);
  forward.selection!.morningPoolByStock = [pool];
  return { forward, replay: summary('REPLAY', [{ ...g, segment: 'HOLDOUT' }]) };
}

function forwardPrices() {
  const data = forwardPool();
  const pool = data.forward.selection!.morningPoolByStock![0];
  const info = { day: '2026-12-17', targetDay: '2026-12-18', cutoff: '14:45', base: .49, trial: .51,
    tradeLabel: true };
  const priced = { ...info, status: 'PRICED' as const, open: 10, end: 10.15, up: true, onePrice: false,
    verified: true, source: 'SINA_5M_RAW' as const, frozenAt: '2026-12-18T10:00:26.321' };
  const all = { samples: 3, up: 1, hits: 1, falseAlarms: 1, correct: 2, brier: .246 };
  const verified = { samples: 1, up: 1, hits: 1, falseAlarms: 0, correct: 1, brier: .2401 };
  pool.priceCheck = {
    version: 'overnight-morning-prices-v1', target: '10:00', days: 1, forecasts: 6, samples: 3, verified: 1,
    missing: 1, invalid: 1, exDates: 1, onePrice: 1, withoutTradeLabel: 1, directionChanges: 1,
    scores: { base: { ...all, correct: 1, hits: 0 }, trial: all },
    verifiedScores: { base: { ...verified, correct: 0, hits: 0 }, trial: verified },
    rows: [
      { ...priced, code: '600001.SH' },
      { ...priced, code: '600002.SH', base: .51, trial: .49, end: 10, up: false, onePrice: true,
        verified: false, cutoff: '14:30', tradeLabel: false },
      { ...priced, code: '600003.SH', end: 9.88, up: false, verified: false, directionChanged: true },
      { ...info, code: '600004.SH', status: 'NO_MARK' },
      { ...info, code: '600005.SH', status: 'EX_DATE' },
      { ...info, code: '600006.SH', status: 'INVALID_MARK' },
    ],
  };
  return data;
}

function forwardRank() {
  const data = forwardPrices();
  const pool = data.forward.selection!.morningPoolByStock![0];
  const info = { cutoff: '14:45', base: false, pooled: true, ranked: false, verifiedPrice: null };
  const changes = [
    { ...info, code: '600001.SH', price: true, verifiedPrice: true, trade: false },
    { ...info, code: '600002.SH', cutoff: '14:30', base: true, pooled: false, ranked: true, price: false, trade: true },
    { ...info, code: '600004.SH', price: null, trade: true },
    { ...info, code: '600005.SH', pooled: false, ranked: true, price: null, trade: null },
  ];
  const price = { days: 1, samples: 3, up: 1, removedMissing: 1, addedMissing: 1, hitLower: -2, hitUpper: 0,
    base: { correct: 1, hits: 0, errors: 1 }, pooled: { correct: 2, hits: 1, errors: 1 },
    ranked: { correct: 0, hits: 0, errors: 2 } };
  const zero = { correct: 0, hits: 0, errors: 0 };
  const verifiedPrice = { ...price, samples: 1, addedMissing: 2, hitUpper: 1,
    base: zero, pooled: { correct: 1, hits: 1, errors: 0 }, ranked: zero };
  const trade = { ...price, up: 2, removedMissing: 0, hitLower: 0, hitUpper: 1,
    base: { correct: 2, hits: 1, errors: 0 }, pooled: { correct: 1, hits: 1, errors: 1 },
    ranked: { correct: 2, hits: 1, errors: 0 } };
  pool.pairwise = {
    version: 'overnight-morning-rank-forward-v1', eligible: false, invalid: 0, forecasts: 6, slots: 3, replaced: 2,
    history: [{ day: '2026-12-17', sealedAt: '2026-12-17T14:45:35.576', status: 'RANKED', modelId: 'study-model',
      trainingDays: 209, trainedThrough: '2026-12-11', forecasts: 6, slots: 3, changes }],
    summary: { price, verifiedPrice, trade },
  };
  return data;
}

test('compares only the current forward cost and keeps merged changes on the selected day', async () => {
  const data = forwardPool();
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  const table = screen.getByRole('table', { name: '半小时同档收缩对照' });
  expect(table).toHaveTextContent('4 → 5 / 8');
  expect(table).toHaveTextContent('50.00% → 62.50%');
  expect(table).toHaveTextContent('3 → 4 / 6');
  expect(table).toHaveTextContent('0.25115 → 0.24989');
  expect(screen.getByText(/纠正 2 次/)).toHaveTextContent('改错 1 次');
  await userEvent.click(screen.getByText(/半小时改判 · 两档去重/));
  const detail = screen.getByRole('table', { name: '半小时逐股改判' });
  expect(detail).toHaveTextContent('略高于 50%');
  for (const status of ['补回上涨', '消除误报', '新增误报', '除权待核验', '未进共同原榜', '缺两段结算']) {
    expect(within(detail).getByText(status)).toBeVisible();
  }
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/半小时改判 · 两档去重/)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '30');
  expect(screen.queryByText(/同档收缩 · 前向对照/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '留出周' }));
  expect(screen.queryByText(/同档收缩 · 前向对照/)).not.toBeInTheDocument();
});

test('pending trials do not claim a zero hit rate or display an unavailable comparison', async () => {
  const data = forwardPool();
  const pool = data.forward.selection!.morningPoolByStock![0];
  Object.assign(pool, { days: 0, samples: 0, errors: 1, history: [] });
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  expect(screen.getByText(/1 档未通过核验/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '半小时同档收缩对照' })).not.toBeInTheDocument();
  expect(screen.queryByText(/纠正 2 次/)).not.toBeInTheDocument();
});

test('shows the independently priced morning direction for just the selected day and fee', async () => {
  render(<OvernightSelectionCheck data={forwardPrices()} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/开盘至十点实价 · 两档去重/));
  const summaryTable = screen.getByRole('table', { name: '半小时实价方向核验' });
  expect(summaryTable).toHaveTextContent('1 → 2 / 3');
  expect(summaryTable).toHaveTextContent('33.33% → 66.67%');
  expect(summaryTable).toHaveTextContent('0 → 1 / 1');
  expect(screen.getByText(/与交易结算方向不同 1 只次/)).toBeVisible();
  await userEvent.click(screen.getByText(/次日实价 · 2026-12-18/));
  const table = screen.getByRole('table', { name: '半小时逐股实价' });
  expect(table).toHaveTextContent('10.00 → 10.15');
  expect(table).toHaveTextContent('新浪 10:00:26');
  for (const status of ['含一字线', '无交易配对', '方向不一致', '缺同批行情', '价格核验失败', '除权日']) {
    expect(within(table).getByText(status)).toBeVisible();
  }
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/次日实价 ·/)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '30');
  expect(screen.queryByText(/开盘至十点实价/)).not.toBeInTheDocument();
});

function forwardMarket() {
  const data = forwardPool();
  const pool = data.forward.selection!.morningPoolByStock![0];
  const counts = { samples: 5, baseCorrect: 2, trialCorrect: 4, gain: 2 };
  const score = { ...counts, days: 1, up: 2, hitGain: 1, falseCallGain: -1, worst: 1, brierChange: -.000192,
    gainWithoutBest: null, gainBlockInterval95: null };
  pool.marketShift = {
    version: 'overnight-morning-market-forward-v1', eligible: false, invalid: 0, forecasts: 8, applied: 1,
    sourceGroups: { mixed: { ...counts, days: 1, pricedDays: 1, changedDays: 1, changedCalls: 3,
      unpricedChanges: 1, hitGain: 1, falseCallGain: -1 } },
    missingContext: 1, limited: 0, summary: { price: score, verifiedPrice: null, trade: null,
      vsPool: { ...score, baseCorrect: 3, gain: 1, hitGain: 0, worst: 0, brierChange: .000071 } },
    history: [
      { day: '2026-12-17', sealedAt: '2026-12-17T14:45:21', status: 'APPLIED', forecasts: 6,
        scanSources: { '14:30': 'TENCENT_LIVE', '14:45': 'EASTMONEY_LIVE' }, mixedCutoffs: ['14:45'],
        difference: 1, breadth: .6, activity: { '14:30': .8, '14:45': .4 }, gaps: [], price: counts, changes: [
          { code: '600001.SH', cutoff: '14:30', base: .4999999, market: .505, price: true },
          { code: '600002.SH', cutoff: '14:45', base: .51, market: .5, price: false },
          { code: '600003.SH', cutoff: '14:30', base: .48, market: .500001, price: null },
        ] },
      { day: '2026-12-18', sealedAt: '2026-12-18T14:45:19', status: 'MISSING_CONTEXT', forecasts: 2,
        difference: 1, breadth: null, activity: { '14:30': null, '14:45': .4 },
        gaps: ['2026-12-16|SCAN|14:30', '2026-12-17|DAILY'], changes: [],
        price: { samples: 0, baseCorrect: 0, trialCorrect: 0, gain: 0 } },
    ],
  };
  return data;
}

test('compares frozen market calls with base and shrinkage, and follows the shared selection', async () => {
  render(<OvernightSelectionCheck data={forwardMarket()} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/市场调整 · 14:45 前向对照/));
  expect(screen.getByText(/已应用 1 \/ 2 日/)).toHaveTextContent('实价判对 2 → 4 / 5');
  expect(screen.getByText(/改判缺价全错时/)).toHaveTextContent('+1 次');
  expect(screen.getByText(/同批实价全判涨 40.00%，全判不涨 60.00%/)).toHaveTextContent('满 20 个有效日');
  const evidence = screen.getByRole('group', { name: '实价改判核验' });
  expect(evidence).toHaveTextContent('实价有效 1 日，其中 1 日可核对改判');
  expect(evidence).toHaveTextContent('改对 2 次改错 0 次改判缺价 1 次');
  const table = screen.getByRole('table', { name: '市场调整准确率核验' });
  expect(within(table).getByRole('row', { name: /全部实价/ })).toHaveTextContent('40.00% → 80.00%+2+1-1-0.000192');
  expect(within(table).getByRole('row', { name: /对照收缩/ })).toHaveTextContent('60.00% → 80.00%+10-1+0.000071');
  expect(within(table).getAllByText('暂缺有效配对')).toHaveLength(2);
  await userEvent.click(screen.getByText('同档行情源核验'));
  const bySource = screen.getByRole('table', { name: '按扫描来源核验实价改判' });
  expect(within(bySource).getByRole('row', { name: /出现换源/ })).toHaveTextContent('1 / 32 → 4 / 5+2+1-1');
  expect(within(bySource).queryByText('来源稳定')).not.toBeInTheDocument();
  await userEvent.click(screen.getByText(/市场调整 · 已应用/));
  expect(screen.getByText(/本日扫描/)).toHaveTextContent('14:30 腾讯 · 14:45 东方财富');
  expect(screen.getByText(/档与此前五日相比出现换源/)).toHaveTextContent('14:45 档');
  const picks = screen.getByRole('table', { name: '市场调整逐股改判' });
  expect(within(picks).getByRole('row', { name: /600001.SH/ })).toHaveTextContent('略低于 50% → 50.50%补回上涨');
  expect(within(picks).getByRole('row', { name: /600002.SH/ })).toHaveTextContent('50.00%减少误报');
  expect(within(picks).getByRole('row', { name: /600003.SH/ })).toHaveTextContent('略高于 50%缺实价');
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  await userEvent.click(screen.getByText(/市场调整 · 缺行情，保留原值/));
  expect(screen.queryByText(/档与此前五日相比出现换源/)).not.toBeInTheDocument();
  expect(screen.getByText(/缺少可核验的输入/)).toHaveTextContent('12-16 14:30 档扫描、12-17 前一交易日日线');
  expect(screen.queryByRole('table', { name: '市场调整逐股改判' })).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '30');
  expect(screen.queryByText(/市场调整 ·/)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '20');
  await userEvent.click(screen.getByRole('button', { name: '留出周' }));
  expect(screen.queryByText(/市场调整 ·/)).not.toBeInTheDocument();
});

test('separates pending market calls from unavailable prices without reducing the conservative bound', async () => {
  const data = forwardMarket();
  const market = data.forward.selection!.morningPoolByStock![0].marketShift!;
  const change = market.history[0].changes[2];
  change.priceStatus = 'COLLECTING';
  market.sourceGroups!.mixed!.pendingChanges = 1;
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/市场调整 · 14:45 前向对照/));
  const evidence = screen.getByRole('group', { name: '实价改判核验' });
  expect(evidence).toHaveTextContent('改对 2 次改错 0 次待结算 1 次');
  expect(evidence).not.toHaveTextContent('改判缺价');
  expect(screen.getByText(/未核验改判全错时/)).toHaveTextContent('+1 次');
  await userEvent.click(screen.getByText('同档行情源核验'));
  const bySource = screen.getByRole('table', { name: '按扫描来源核验实价改判' });
  expect(bySource).toHaveTextContent('1 / 3其中待结算 1');
  await userEvent.click(screen.getByText(/市场调整 · 已应用/));
  const picks = screen.getByRole('table', { name: '市场调整逐股改判' });
  expect(picks).toHaveTextContent('等待同批行情');
  change.priceStatus = 'INVALID_MARK';
  market.sourceGroups!.mixed!.pendingChanges = 0;
  rerender(<OvernightSelectionCheck data={data} />);
  expect(picks).toHaveTextContent('价格核验失败');
  expect(evidence).toHaveTextContent('无法核验 1 次');
  expect(evidence).not.toHaveTextContent('待结算');
  change.priceStatus = 'NO_MARK';
  rerender(<OvernightSelectionCheck data={data} />);
  expect(picks).toHaveTextContent('缺同批行情');
  expect(evidence).toHaveTextContent('改判缺价 1 次');
});

test('shows pending changes before the first price and never scores a zero-sample day', async () => {
  const data = forwardMarket();
  const market = data.forward.selection!.morningPoolByStock![0].marketShift!;
  market.summary.price = null;
  market.summary.vsPool = null;
  delete market.sourceGroups;
  const day = market.history[0];
  day.price = { samples: 0, baseCorrect: 0, trialCorrect: 0, gain: 0 };
  for (const change of day.changes) {
    change.price = null;
    change.priceStatus = 'NOT_DUE';
  }
  render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/市场调整 · 14:45 前向对照/));
  const evidence = screen.getByRole('group', { name: '实价改判核验' });
  expect(evidence).toHaveTextContent('待结算 3 次');
  expect(evidence).not.toHaveTextContent(/改判缺价|改对|改错/);
  expect(screen.queryByText(/同批实价全判涨/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByText(/市场调整 · 已应用/));
  const picks = screen.getByRole('table', { name: '市场调整逐股改判' });
  expect(within(picks).getAllByText('待十点结算')).toHaveLength(3);
});

test('distinguishes pending market marks from failed checks and hides unsupported market protocols', async () => {
  const data = forwardMarket();
  const market = data.forward.selection!.morningPoolByStock![0].marketShift!;
  const score = market.summary.price!;
  market.invalid = 1;
  market.summary.price = null;
  market.summary.vsPool = null;
  market.sourceGroups = { consistent: { days: 1, pricedDays: 0, changedDays: 1, changedCalls: 3, unpricedChanges: 3,
    baseCorrect: 0, trialCorrect: 0, samples: 0, gain: 0, hitGain: 0, falseCallGain: 0 } };
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/市场调整 · 14:45 前向对照/));
  expect(screen.getByText(/已封存 8 只次，暂无可核对/)).toBeVisible();
  expect(screen.getByText(/1 日的对照记录未通过核验/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '市场调整准确率核验' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('同档行情源核验'));
  const bySource = screen.getByRole('table', { name: '按扫描来源核验实价改判' });
  expect(within(bySource).getByRole('row', { name: /来源稳定/ })).toHaveTextContent('3 / 3暂缺有效实价');
  delete market.sourceGroups;
  market.summary.price = { ...score, days: 20, gainBlockInterval95: [-.0024, .0082], gainWithoutBest: 0 };
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.queryByText('同档行情源核验')).not.toBeInTheDocument();
  expect(screen.getByText(/准确率差 95% 区间/)).toHaveTextContent('-0.24 至 +0.82 个百分点');
  expect(screen.getByText('去最佳日 0 次')).toBeVisible();
  market.version = 'unknown';
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.queryByText(/市场调整 ·/)).not.toBeInTheDocument();
});

test('distinguishes absent and unpriced changes from a measured zero gain', async () => {
  const data = forwardMarket();
  const market = data.forward.selection!.morningPoolByStock![0].marketShift!;
  delete market.sourceGroups;
  market.summary.price = { ...market.summary.price!, days: 21, samples: 21, up: 10,
    baseCorrect: 12, trialCorrect: 12, gain: 0, hitGain: 0, falseCallGain: 0,
    worst: 0, brierChange: 0, gainBlockInterval95: [0, 0] };
  market.history = Array.from({ length: 21 }, (_, i) => ({
    ...market.history[0], day: `2026-12-${String(i + 1).padStart(2, '0')}`, changes: [],
  }));
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/市场调整 · 14:45 前向对照/));
  const evidence = screen.getByRole('group', { name: '实价改判核验' });
  expect(evidence).toHaveTextContent('实价有效 21 日，其中 0 日可核对改判');
  expect(screen.getByText(/未改变涨跌判断/)).toBeVisible();
  expect(screen.queryByText(/准确率差 95% 区间/)).not.toBeInTheDocument();

  market.history[2].changes = [{ code: '600003.SH', cutoff: '14:45', base: .48, market: .52, price: null }];
  rerender(<OvernightSelectionCheck data={data} />);
  expect(evidence).toHaveTextContent('改判缺价 1 次');
  expect(screen.getByText(/发生改判的股票均缺实价/)).toBeVisible();
  expect(screen.queryByText(/准确率差 95% 区间/)).not.toBeInTheDocument();

  market.history[3].changes = [
    { code: '600001.SH', cutoff: '14:30', base: .48, market: .51, price: false },
    { code: '600002.SH', cutoff: '14:45', base: .52, market: .5, price: false },
  ];
  rerender(<OvernightSelectionCheck data={data} />);
  expect(evidence).toHaveTextContent('实价有效 21 日，其中 1 日可核对改判');
  expect(evidence).toHaveTextContent('改对 1 次改错 1 次改判缺价 1 次');
  expect(screen.getByText(/分块重抽的区间上下限相同/)).toBeVisible();
  expect(screen.queryByText(/准确率差 95% 区间/)).not.toBeInTheDocument();
});

test('compares sealed swaps on identical forecasts and scopes changes by day, cost and origin', async () => {
  render(<OvernightSelectionCheck data={forwardRank()} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/固定判涨名额 · 14:45 换股核验/));
  const table = screen.getByRole('table', { name: '半小时换股对照' });
  expect(table).toHaveTextContent('33.33% → 66.67% → 0.00%');
  expect(table).toHaveTextContent('0 → 1 → 0 / 1');
  expect(table).toHaveTextContent('1 → 1 → 2');
  expect(table).toHaveTextContent('-2 至 0 次');
  expect(table).toHaveTextContent('换出缺 1 · 换入缺 2');
  expect(table).not.toHaveTextContent('95% 区间');
  await userEvent.click(screen.getByText(/换入与换出 · 2 对/));
  const changes = screen.getByRole('table', { name: '半小时逐股换入换出' });
  expect(screen.getByText(/14:45:35 封存/)).toHaveTextContent('最后结算 2026-12-11');
  expect(within(changes).getByRole('row', { name: /600001.SH/ })).toHaveTextContent('换出漏掉上涨减少误报');
  expect(within(changes).getByRole('row', { name: /600002.SH/ })).toHaveTextContent('换入新增误报除权待核验补回上涨');
  expect(within(changes).getByRole('row', { name: /600005.SH/ })).toHaveTextContent('换入无有效实价无有效配对');
  await userEvent.click(screen.getByRole('button', { name: '12-18' }));
  expect(screen.queryByText(/换入与换出/)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '30');
  expect(screen.queryByText(/固定判涨名额/)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole('combobox'), '20');
  await userEvent.click(screen.getByRole('button', { name: '留出周' }));
  expect(screen.queryByText(/固定判涨名额/)).not.toBeInTheDocument();
});

test('waits for the same quote batch across independent prices and swaps, then marks the gap', async () => {
  const data = forwardRank();
  const pool = data.forward.selection!.morningPoolByStock![0];
  const check = pool.priceCheck!;
  const changes = pool.pairwise!.history[0].changes;
  check.collecting = 1;
  check.rows[3].collecting = true;
  changes[2].priceStatus = 'COLLECTING';
  changes[3].priceStatus = 'EX_DATE';
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/开盘至十点实价 · 两档去重/));
  await userEvent.click(screen.getByText(/次日实价 · 2026-12-18/));
  await userEvent.click(screen.getByText(/换入与换出 · 2 对/));
  expect(screen.getByText(/采集中 1 只次/)).not.toHaveTextContent('缺同批行情 1');
  const prices = screen.getByRole('table', { name: '半小时逐股实价' });
  const swaps = screen.getByRole('table', { name: '半小时逐股换入换出' });
  expect(prices).toHaveTextContent('等待同批行情');
  expect(swaps).toHaveTextContent('换出等待同批行情漏掉上涨');
  expect(swaps).toHaveTextContent('换入除权日无有效配对');
  check.collecting = 0;
  check.rows[3].collecting = false;
  changes[2].priceStatus = 'NO_MARK';
  changes[3].priceStatus = 'NOT_TRACKED';
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByText(/未计分 · 缺同批行情 1/)).toBeVisible();
  expect(prices).toHaveTextContent('缺同批行情');
  expect(swaps).toHaveTextContent('换出缺同批行情漏掉上涨');
  expect(swaps).toHaveTextContent('换入未跟踪实价');
});

test('hides unknown protocols and distinguishes pending results, ties and excluded days from misses', async () => {
  const data = forwardRank();
  const rank = data.forward.selection!.morningPoolByStock![0].pairwise!;
  rank.invalid = 1;
  rank.replaced = 0;
  Object.assign(rank.history[0], { status: 'TIED', changes: [] });
  for (const stats of Object.values(rank.summary)) {
    Object.assign(stats, { samples: 0, days: 0 });
  }
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  await userEvent.click(screen.getByText(/固定判涨名额/));
  expect(screen.getByText(/已封存 6 只次，等待次日核验/)).toBeVisible();
  expect(screen.getByText(/1 个信号日未通过封存核验/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '半小时换股对照' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText(/换入与换出 · 0 对/));
  expect(screen.getByText(/入选边界并列/)).toBeVisible();
  rank.forecasts = 30;
  Object.assign(rank.summary.price, { days: 19, samples: 23, gainBlockInterval95: [-.0123, .0321] });
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByRole('table', { name: '半小时换股对照' })).not.toHaveTextContent('95% 区间');
  rank.summary.price.days = 20;
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.getByRole('table', { name: '半小时换股对照' })).toHaveTextContent('95% 区间 -1.23 至 +3.21 个百分点');
  rank.version = 'unknown';
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.queryByText(/固定判涨名额|换入与换出/)).not.toBeInTheDocument();
});

test('does not report a success rate for missing prices or a different price protocol', async () => {
  const data = forwardPrices();
  const check = data.forward.selection!.morningPoolByStock![0].priceCheck!;
  Object.assign(check, { samples: 0, verified: 0, scores: {}, verifiedScores: {}, rows: [], missing: 4 });
  const { rerender } = render(<OvernightSelectionCheck data={data} />);
  await userEvent.click(screen.getByText(/开盘至 10:00 · 半小时走势/));
  expect(screen.getByText(/取得 0 \/ 6 只次/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '半小时实价方向核验' })).not.toBeInTheDocument();
  check.version = 'unknown';
  rerender(<OvernightSelectionCheck data={data} />);
  expect(screen.queryByText(/开盘至十点实价/)).not.toBeInTheDocument();
});
