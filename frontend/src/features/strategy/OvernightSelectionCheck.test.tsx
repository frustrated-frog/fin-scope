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
