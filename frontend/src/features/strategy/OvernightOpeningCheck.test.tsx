import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { ShadowSummary } from './overnightShadowTypes';
import type { OpeningLocation, OpeningPriceCheck, OpeningReport, OpeningRotation } from './overnightTailSelectionTypes';
import { OvernightOpeningCheck } from './OvernightOpeningCheck';

const through = '2026-12-22T18:56:00';
const forward: ShadowSummary = { origin: 'FORWARD', start: null, end: null, through, directions: [], groups: [], accounts: [] };
const stats = { samples: 1, quotes: 1, candidates: 1, unchecked: 1, correct: 0, called: 0, up: 1, brier: .27,
  coverage: 1, flatMae: .02, mae: .03, tailMae: .05, updatedMae: .03 };
const latest = { ...stats, day: '2026-12-22', signalDate: '2026-12-21', trainingThrough: '2026-12-21', family: 'JOINT' as const,
  rows: [{ code: 'A', name: '样本甲', reportId: 'first', status: 'SETTLED' as const, expected: -.01, first: .02,
    close: 11, expectedMove: -.01, probability: .48, p10: -.03, p90: .04, actualMove: .02, actualNet: .04,
    updatedNet: .01, verified: false }] };
const openingReplay: OpeningReport = { origin: 'REPLAY', through, skipped: [], groups: [
  { ...stats, cutoff: '14:45', costBps: 20, days: 2, windows: [latest,
    { ...latest, day: '2026-12-21', signalDate: '2026-12-18', rows: [{ ...latest.rows[0], name: '样本乙' }] }] },
] };

const rotationSummary = {
  version: 'opening-activity-quota-v1', days: 1, quotes: 4, samples: 2, slots: 2, allUp: 1, allNonUp: 1,
  unanimousLists: 0, tied: 0, primary: { slots: 1, hits: 0, correct: 1, falseAlarms: 0, missing: 1 },
  activity: { hits: 0, correct: 0, falseAlarms: 1, missing: 1 },
  trial: { hits: 1, correct: 2, falseAlarms: 0, missing: 1 },
  vsActivity: { replaced: 1, minCorrectGain: 2, maxCorrectGain: 2 },
};
const rotation: OpeningRotation = { costBps: 20, comparison: rotationSummary, days: [{
  day: latest.day, comparison: rotationSummary, rows: [
    { code: 'A', cutoffs: ['14:30', '14:45'], name: '换入样本', probability: .48, activityShiftProbability: .5,
      rotationSelected: true, status: 'SETTLED', actualMove: .02, verified: true },
    { code: 'B', cutoffs: ['14:30'], name: '换出样本', probability: .49, activityShiftProbability: .50001,
      rotationSelected: false, status: 'SETTLED', actualMove: -.01, verified: false },
    { code: 'C', cutoffs: ['14:30', '14:45'], probability: .52, activityShiftProbability: .53,
      rotationSelected: true, status: 'CONFLICT' },
    { code: 'D', cutoffs: ['14:45'], probability: .5, activityShiftProbability: .49,
      rotationSelected: false, status: 'MISSING_EXIT' },
  ],
}] };

const full = { correct: 2, calls: 2, hits: 1, falseAlarms: 0, missing: 1 };
const locScore = {
  version: 'opening-location-v1', days: 1, samples: 2,
  allUp: { ...full, correct: 1, calls: 4, falseAlarms: 1, missing: 2 },
  allNonUp: { ...full, correct: 1, calls: 0, hits: 0, missing: 0 },
  primary: { ...full, correct: 0, calls: 1, hits: 0, falseAlarms: 1, missing: 0 },
  withoutLocation: { ...full, correct: 1, calls: 0, hits: 0, missing: 0 },
  location: { ...full, vsPrimary: { minCorrectGain: 1, maxCorrectGain: 3 } },
};
const study: OpeningLocation = {
  version: 'opening-location-forward-v1', costBps: 20, comparison: locScore,
  verified: { ...locScore, samples: 1, primary: { ...locScore.primary, missing: 1 },
    allUp: { ...locScore.allUp, falseAlarms: 0, missing: 3 }, allNonUp: { ...locScore.allNonUp, correct: 0 },
    withoutLocation: { ...locScore.withoutLocation, correct: 0 },
    location: { ...full, correct: 1, vsPrimary: { minCorrectGain: -1, maxCorrectGain: 3 } } },
  days: [{
    day: latest.day, frozenAt: latest.day + 'T09:40:28.125', location: { version: locScore.version, training: 87 },
    rows: [
      { code: 'A', cutoffs: ['14:30', '14:45'], name: '样本一', primary: .50, withoutLocationRise: false,
        locationRise: true, status: 'SETTLED', actualMove: .02, verified: true },
      { code: 'B', cutoffs: ['14:30'], name: '样本二', primary: .50001, withoutLocationRise: false,
        locationRise: false, status: 'SETTLED', actualMove: 0, verified: false },
      { code: 'C', cutoffs: ['14:30', '14:45'], primary: .48, withoutLocationRise: false,
        locationRise: true, status: 'CONFLICT', actualMove: null },
      { code: 'D', cutoffs: ['14:45'], primary: .48, withoutLocationRise: false,
        locationRise: false, status: 'MISSING_EXIT', actualMove: null },
    ],
  }],
};

test('checks the dated opening study only on its sealed list, date and cost', async () => {
  const group = openingReplay.groups[0];
  const closed = { ...group, windows: group.windows.map(w => ({ ...w, rankingClosed: true })) };
  const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD',
    groups: [closed, { ...closed, costBps: 35 }], openingLocationByStock: [study] };
  const replay = { ...opening, origin: 'REPLAY' as const };
  render(<OvernightOpeningCheck data={{ forward, opening, openingReplay: replay }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  const title = /合并核验 · 开盘位置/;
  const summary = screen.getByText(title);
  expect(summary).toHaveTextContent('09:40:28 封存 · 当日 4 只 · 改判 3 只 · 主预测 → 双位置判对 0 → 2 / 2');
  await userEvent.click(summary);
  const scores = within(screen.getByRole('table', { name: '开盘位置累计核验' }));
  expect(scores.getByText('2 / 2').closest('tr')).toHaveTextContent('双位置试验');
  const rows = within(screen.getByRole('table', { name: '开盘位置当日明细' }));
  expect(rows.getByText('补回漏涨').closest('tr')).toHaveTextContent('14:30 / 14:45');
  expect(rows.getByText('避免误报').closest('tr')).toHaveTextContent('>50.00%');
  expect(rows.getByText('两档结算冲突').closest('tr')).toHaveTextContent('—');
  expect(screen.getByText(/判对条数变化为 1 至 3/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '除权已核 1' }));
  expect(scores.getByText('1 / 1').closest('tr')).toHaveTextContent('双位置试验');
  expect(screen.getByText(/判对条数变化为 -1 至 3/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '当日全部 4' }));
  expect(rows.getByText('缺结算')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('往返成本'), '35');
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('往返成本'), '20');
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '12-22' }));
  expect(screen.getByText(title)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
});

test('keeps pending and cold opening studies unscored and ignores unknown versions', async () => {
  const day = study.days[0];
  const pending: OpeningLocation = { ...study, comparison: { ...locScore, samples: 0 }, verified: null,
    days: [{ ...day, location: { ...day.location, training: 59 }, rows: [
      { ...day.rows[3], status: 'PENDING' },
    ] }] };
  function panel(closed: boolean, value: OpeningLocation) {
    const group = { ...openingReplay.groups[0], windows: [{ ...latest, rankingClosed: closed }] };
    const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD', groups: [group], openingLocationByStock: [value] };
    return <OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />;
  }
  const title = /合并核验 · 开盘位置/;
  const { rerender } = render(panel(false, pending));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  rerender(panel(true, { ...pending, version: 'unknown' }));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  rerender(panel(true, pending));
  await userEvent.click(screen.getByText(title));
  expect(screen.getByText(/训练 59 日，/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '开盘位置累计核验' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '除权已核 0' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '当日改判 0' })).toBeDisabled();
  expect(screen.getByText('等待十点')).toBeVisible();
});

test('only exposes a paired interval after twenty sealed opening lists', async () => {
  const group = { ...openingReplay.groups[0], windows: [{ ...latest, rankingClosed: true }] };
  const vsPrimary = { ...locScore.location.vsPrimary, directionInterval95: [-.02, .04] as [number, number] };
  function panel(days: number) {
    const comparison = { ...locScore, days, location: { ...locScore.location, vsPrimary } };
    const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD', groups: [group],
      openingLocationByStock: [{ ...study, comparison }] };
    return <OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />;
  }
  const { rerender } = render(panel(19));
  await userEvent.click(screen.getByText(/合并核验 · 开盘位置/));
  expect(screen.queryByText(/五日分块/)).not.toBeInTheDocument();
  rerender(panel(20));
  expect(screen.getByText(/五日分块 95% 区间为 -2.00 至 \+4.00 个百分点/)).toBeVisible();
});

test('keeps a deduplicated rotation on the correct fee, day and frozen source', async () => {
  const group = openingReplay.groups[0];
  const closed = { ...group, windows: group.windows.map(w => ({ ...w, rankingClosed: true })) };
  const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD',
    groups: [closed, { ...closed, costBps: 35 }], activityQuotaByStock: [rotation] };
  const replay = { ...opening, origin: 'REPLAY' as const };
  render(<OvernightOpeningCheck data={{ forward, opening, openingReplay: replay }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  const title = /合并核验 · 同名额重排/;
  const summary = screen.getByText(title);
  expect(summary).toHaveTextContent('14:30 + 14:45 · 去重后 4 只 · 判涨 2 只 · 换股 1 次');
  await userEvent.click(summary);
  const table = screen.getByRole('table', { name: '合并名单当日方向核验' });
  expect(within(table).getByText('100.0%').closest('tr')).toHaveTextContent('同名额重排');
  const changes = screen.getByRole('table', { name: '合并名单换股明细' });
  expect(within(changes).getAllByRole('row')).toHaveLength(3);
  expect(within(changes).getByText('补回漏涨').closest('tr')).toHaveTextContent('14:30 / 14:45');
  expect(within(changes).getByText('避免误报').closest('tr')).toHaveTextContent('>50.00%');
  await userEvent.click(screen.getByRole('button', { name: '全部 4' }));
  expect(within(changes).getAllByRole('row')).toHaveLength(5);
  expect(within(changes).getByText('两档结算冲突').closest('tr')).toHaveTextContent('保留');
  expect(within(changes).getByText('缺结算')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('往返成本'), '35');
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('往返成本'), '20');
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '12-22' }));
  expect(screen.getByText(title)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  expect(screen.queryByText(title)).not.toBeInTheDocument();
});

test('waits for ranking closure and keeps pending zero-quota lists out of hit rates', async () => {
  const empty = { correct: 0, hits: 0, falseAlarms: 0, missing: 0 };
  const comparison = { ...rotationSummary, samples: 0, slots: 0, quotes: 1, allUp: 0, allNonUp: 0,
    activity: empty, trial: empty, primary: { ...empty, slots: 0 },
    vsActivity: { replaced: 0, minCorrectGain: 0, maxCorrectGain: 0 } };
  const pending: OpeningRotation = { costBps: 20, comparison, days: [{ day: latest.day, comparison, rows: [
    { code: 'D', cutoffs: ['14:45'], probability: .5, activityShiftProbability: .49,
      rotationSelected: false, status: 'PENDING' },
  ] }] };
  const display = (rankingClosed: boolean) => {
    const group = { ...openingReplay.groups[0], windows: [{ ...latest, rankingClosed }] };
    const opening: OpeningReport = {
      ...openingReplay, origin: 'FORWARD', groups: [group], activityQuotaByStock: [pending],
    };
    return <OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />;
  };
  const { rerender } = render(display(false));
  expect(screen.queryByText(/合并核验 · 同名额重排/)).not.toBeInTheDocument();
  rerender(display(true));
  await userEvent.click(screen.getByText(/没有判涨名额 · 暂无有效结算/));
  expect(screen.queryByRole('table', { name: '合并名单当日方向核验' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '只看换股 0' })).toBeDisabled();
  expect(screen.getByText('等待十点')).toBeVisible();
});

test('keeps the flat benchmark, the prior net estimate and the selected day distinct', async () => {
  const change = vi.fn();
  const opening: OpeningReport = { origin: 'FORWARD', through, groups: [], skipped: [{ day: '2026-12-22', reason: 'NO_TAIL' }] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay, opening }} cutoff="14:45" onCutoffChange={change} />);
  expect(screen.getByText(/事后回放 · 不计前向成绩/)).toBeVisible();
  expect(screen.queryByRole('button', { name: '上涨识别' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '强涨检验' })).not.toBeInTheDocument();
  const metrics = screen.getByRole('table', { name: '十点预测误差' });
  expect(within(metrics).getByText('价格不变').closest('tr')).toHaveTextContent('2.0003.000');
  expect(within(metrics).getByText('原分时榜').closest('tr')).toHaveTextContent('5.0003.000');
  expect(screen.getByRole('img', { name: '80% 区间 -3.00% 至 +4.00%，实际 +2.00%' })).toBeVisible();
  expect(screen.getByText(/样本甲/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.getByText(/样本乙/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '14:30' }));
  expect(change).toHaveBeenCalledWith('14:30');
  await userEvent.click(screen.getByRole('button', { name: '前向冻结' }));
  expect(screen.queryByText(/样本乙/)).not.toBeInTheDocument();
  expect(screen.getByText(/前一交易日无准时原榜/)).toBeVisible();
});

test('isolates first-observed prices by day and from replay and trade settlement', async () => {
  const score = { samples: 2, correct: 1, up: 1, hits: 0, falseAlarms: 0, brier: .25 };
  const check: OpeningPriceCheck = {
    samples: 2, quotes: 3, missing: 1, verified: 1, invalid: 0, exDates: 0, onePrice: 1, withoutTradeLabel: 1,
    directionChanges: 1, scores: { probability: score, ceilingBlendProbability: score, resolutionProbability: score,
      flatHistoryProbability: score },
    verifiedScores: { probability: { ...score, samples: 1, up: 0 } },
    rows: [
      { code: 'B', status: 'PRICED', end: 10.1, up: true, verified: false, source: 'SINA_5M_RAW',
        frozenAt: '2026-12-22T10:01:37', onePrice: true },
      { code: 'A', status: 'PRICED', end: 11, up: false, verified: true, source: 'EASTMONEY_5M_RAW',
        frozenAt: '2026-12-22T10:01:42', onePrice: false, directionChanged: true },
      { code: 'C', status: 'NO_MARK' },
    ],
  };
  const day = { ...latest, priceCheck: check, rows: [
    { ...latest.rows[0], resolutionProbability: .50002 },
    { code: 'B', name: '补充', reportId: 'b', probability: .5, close: 10, expected: 0, status: 'MISSING_EXIT' as const },
    { code: 'C', reportId: 'c', probability: .4, close: 9, expected: 0, status: 'MISSING_EXIT' as const },
  ] };
  const group = openingReplay.groups[0];
  const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD',
    groups: [{ ...group, windows: [day, group.windows[1]] }] };
  render(<OvernightOpeningCheck data={{ forward, opening, openingReplay: { ...opening, origin: 'REPLAY' } }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  expect(screen.getByText(/十点实价核对/)).toHaveTextContent('主预测命中 1 / 2 · 漏涨 1 · 误报 0');
  expect(screen.getByText(/按交易结算命中 0 \/ 1/)).toBeVisible();
  const stocks = screen.getByRole('table', { name: '开盘后逐股修正' });
  expect(within(stocks).getByText('试验上涨概率')).toBeVisible();
  expect(within(stocks).getByText('>50.0%')).toBeVisible();
  expect(within(stocks).getByText('48.0%')).toBeVisible();
  await userEvent.click(screen.getByText(/十点实价核对/));
  const prices = screen.getByRole('table', { name: '逐股十点实价' });
  expect(within(prices).getByText(/补充/).closest('tr')).toHaveTextContent(/10.0010.10 单一价\+1.00%漏涨新浪 · 10:01:37待核缺交易结算/);
  expect(within(prices).getByText(/样本甲/).closest('tr')).toHaveTextContent('方向不同');
  expect(within(prices).getByText('缺十点价')).toBeVisible();
  const summary = screen.getByRole('table', { name: '当日十点实价方向' });
  expect(within(summary).getByText('主预测').closest('tr')).toHaveTextContent('0.25001 / 1');
  expect(within(summary).getByText('上限校正')).toBeVisible();
  expect(within(summary).getByText('量价校准 · 试验')).toBeVisible();
  expect(within(summary).getByText('个股平盘修正 · 试验')).toBeVisible();
  expect(within(summary).queryByText('原融合')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByText(/十点实价核对/)).not.toBeInTheDocument();
  expect(screen.queryByText('试验上涨概率')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '12-22' }));
  await userEvent.click(screen.getByRole('button', { name: '历史回放' }));
  expect(screen.queryByText(/十点实价核对/)).not.toBeInTheDocument();
});

test('shows the cost of flat-history changes on the selected list and keeps missing exits out of the score', async () => {
  const base = { ...latest.rows[0], resolutionProbability: .500001, flatHistoryProbability: .5,
    flatHistorySamples: 18, flatHistoryFlats: 2, verified: true };
  const day = { ...latest, rows: [
    base,
    { ...base, reportId: 'b', code: 'B', name: '未涨股', actualMove: 0 },
    { ...base, reportId: 'c', code: 'C', name: '待核股', status: 'MISSING_EXIT' as const, actualMove: undefined },
    { ...base, reportId: 'd', code: 'D', name: '短记录', flatHistorySamples: 8,
      flatHistoryProbability: base.resolutionProbability, flatHistoryReason: 'SHORT_HISTORY' as const },
    { ...base, reportId: 'e', code: 'E', name: '剔除股', status: 'EX_DATE' as const, flatHistoryProbability: .51 },
    { ...latest.rows[0], code: 'F', name: '旧记录', reportId: 'f', resolutionProbability: .51 },
  ] };
  const group = openingReplay.groups[0];
  const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD',
    groups: [{ ...group, windows: [day, group.windows[1]] }] };
  render(<OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />);
  const summary = screen.getByText('个股平盘修正 · 试验');
  expect(summary).toHaveTextContent('改判 3 / 5 只（1 只未计分） · 量价命中 2 / 3 → 修正后 2 / 3 · 避免误报 1 · 新增漏涨 1');
  await userEvent.click(summary);
  const table = within(screen.getByRole('table', { name: '个股平盘修正明细' }));
  expect(table.getByText('样本甲').closest('tr')).toHaveTextContent('2 / 18>50.00%50.00%涨 → 未涨+2.00%新增漏涨');
  expect(table.getByText('未涨股').closest('tr')).toHaveTextContent('避免误报');
  expect(table.getByText('待核股').closest('tr')).toHaveTextContent('缺结算');
  expect(table.queryByText('短记录')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '全部配对' }));
  expect(table.getByText('短记录').closest('tr')).toHaveTextContent('有效记录不足 10 日');
  expect(table.getByText('剔除股').closest('tr')).toHaveTextContent('—除权剔除');
  expect(table.queryByText('旧记录')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByRole('group', { name: '平盘修正范围' })).not.toBeInTheDocument();
  expect(screen.queryByText('个股平盘修正 · 试验')).not.toBeInTheDocument();
});

test('flat-history pairs with no changes or settlement stay inspectable without an accuracy claim', async () => {
  const day = { ...latest, samples: 0, rows: [{ ...latest.rows[0], resolutionProbability: .47,
    flatHistoryProbability: .45, status: 'PENDING' as const, actualMove: undefined }] };
  const group = { ...openingReplay.groups[0], windows: [day] };
  const data = { forward, openingReplay: { ...openingReplay, groups: [group] } };
  render(<OvernightOpeningCheck data={data} cutoff="14:45" onCutoffChange={vi.fn()} />);
  const summary = screen.getByText('个股平盘修正 · 试验');
  expect(summary).toHaveTextContent('改判 0 / 1 只 · 暂无有效结算');
  await userEvent.click(summary);
  expect(screen.getByRole('button', { name: '只看改判' })).toBeDisabled();
  const table = within(screen.getByRole('table', { name: '个股平盘修正明细' }));
  expect(table.getByText('样本甲').closest('tr')).toHaveTextContent('方向不变—等待十点');
});

test('keeps swaps at the original quota distinct from direction changes and missing exits', async () => {
  const base = { ...latest.rows[0], resolutionProbability: .55, flatHistoryProbability: .41, verified: true };
  const day = { ...latest, flatHistoryQuota: { status: 'READY' as const, slots: 2, added: ['B'], removed: ['A'],
    baseUp: 1, trialUp: 2, baseMissing: 1, trialMissing: 0, minGain: 0, maxGain: 1 }, rows: [
    { ...base, status: 'MISSING_EXIT' as const, actualMove: undefined },
    { ...base, code: 'B', reportId: 'b', name: '替换股', resolutionProbability: .48, flatHistoryProbability: .47 },
    { ...base, code: 'C', reportId: 'c', name: '保留股', flatHistoryProbability: .54 },
  ] };
  const group = openingReplay.groups[0];
  const data = { forward, openingReplay: { ...openingReplay, groups: [{ ...group, windows: [day, group.windows[1]] }] } };
  render(<OvernightOpeningCheck data={data} cutoff="14:45" onCutoffChange={vi.fn()} />);
  await userEvent.click(screen.getByText('个股平盘修正 · 试验'));
  expect(screen.getByText(/锁定 2 个名额，换股 1 只/)).toHaveTextContent('确认上涨 1 → 2 只 · 未计分 1 → 0 只 · 上涨只数差 0 至 +1');
  const table = within(screen.getByRole('table', { name: '个股平盘修正明细' }));
  expect(table.queryByText('替换股')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '只看换股' }));
  expect(screen.getByText(/换入表示进入固定名额/)).toBeVisible();
  expect(table.getByText('样本甲').closest('tr')).toHaveTextContent('涨 → 未涨换出—缺结算');
  expect(table.getByText('替换股').closest('tr')).toHaveTextContent('方向不变换入+2.00%漏涨');
  expect(table.queryByText('保留股')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '全部配对' }));
  expect(table.getByText('保留股').closest('tr')).toHaveTextContent('方向不变保留+2.00%判涨命中');
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByText('同名额核对')).not.toBeInTheDocument();
});

test('skips tied lists and avoids scoring an entirely unsettled quota', async () => {
  const base = { ...latest, samples: 0, rows: [{ ...latest.rows[0], resolutionProbability: .55,
    flatHistoryProbability: .51, status: 'PENDING' as const, actualMove: undefined }] };
  const pending = { ...base, flatHistoryQuota: { status: 'READY' as const, slots: 1, added: [], removed: [],
    baseUp: 0, trialUp: 0, baseMissing: 1, trialMissing: 1, minGain: 0, maxGain: 0 } };
  const tied = { ...base, day: '2026-12-21', flatHistoryQuota: { status: 'TIED' as const } };
  const group = { ...openingReplay.groups[0], windows: [pending, tied] };
  const opening: OpeningReport = { ...openingReplay, origin: 'FORWARD', groups: [group] };
  render(<OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />);
  await userEvent.click(screen.getByText('个股平盘修正 · 试验'));
  expect(screen.getByText(/锁定 1 个名额，换股 0 只/)).toHaveTextContent('暂无有效结算');
  expect(screen.queryByText(/确认上涨 0 → 0/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '只看换股' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  await userEvent.click(screen.getByText('个股平盘修正 · 试验'));
  expect(screen.getByText(/名额边界有并列/)).toBeVisible();
  expect(screen.queryByRole('button', { name: '只看换股' })).not.toBeInTheDocument();
  expect(screen.queryByText('同名额重排')).not.toBeInTheDocument();
});

test('shows frozen time while withholding realized metrics before settlement', () => {
  const base = { samples: 0, candidates: 2, quotes: 1, unchecked: 0 };
  const pending = { ...latest, ...base, rows: [
    { code: 'X', reportId: 'live', status: 'PENDING' as const, frozenAt: '2026-12-22T09:35:45',
      probability: .51, cohortProbability: .50003, expectedMove: -.000036, expected: .011 },
    { code: 'Y', reportId: 'missing', status: 'NO_QUOTE' as const, expected: -.004 },
  ] };
  const opening: OpeningReport = { origin: 'FORWARD', through, skipped: [], groups: [
    { ...base, cutoff: '14:30', costBps: 10, days: 0, windows: [pending] },
  ] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay, opening }} cutoff="14:30" onCutoffChange={() => undefined} />);
  expect(screen.getByText('09:35:45')).toBeVisible();
  expect(screen.getByText('>50.0%')).toBeVisible();
  expect(screen.getByText('-0.004%')).toBeVisible();
  expect(screen.getByText('等待十点')).toBeVisible();
  expect(screen.getByText('无有效首根线')).toBeVisible();
  expect(screen.getByText(/尚无可配对/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '十点预测误差' })).not.toBeInTheDocument();
});

test('compares paired calls and fixed-size ranks without changing original rows or counting missing exits', async () => {
  const base = { hits: 0, falseAlarms: 0, missed: 1, correct: 0, verifiedCorrect: 0, strongHits: 0,
    brier: .27, selected: 1, settled: 0, winners: 0, strong: 0, drops: 0 };
  const direction = { version: 'trial', quotes: 6, days: 1, samples: 1, up: 1, verified: 0,
    strong: 1, recovered: 1, lost: 0, base, cohort: { ...base, hits: 1, correct: 1, missed: 0,
      strongHits: 1, brier: .23, settled: 1, winners: 1, strong: 1 } };
  const trial = { ...latest, rows: [{ ...latest.rows[0], cohortProbability: .52, cohortRank: 1 }] };
  const report = { ...openingReplay, groups: [{ ...openingReplay.groups[0], direction, windows: [trial] }] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay: report }} cutoff="14:45" onCutoffChange={vi.fn()} />);
  const comparison = screen.getByRole('table', { name: '同股上涨识别' });
  expect(within(comparison).getByText('原榜方向').closest('tr')).toHaveTextContent('1001 / 1—0.2300');
  expect(screen.getByText(/原榜方向找回主预测的 1 次漏报/)).toBeVisible();
  const rows = screen.getByRole('table', { name: '开盘后逐股修正' });
  expect(within(rows).getByText('48.0%')).toBeVisible();
  expect(within(rows).getByText('52.0%')).toBeVisible();
  expect(within(rows).getByLabelText('入选第 1 名')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '概率前 25%' }));
  const rank = screen.getByRole('table', { name: '上涨概率前四分之一' });
  expect(within(rank).getByText('主预测').closest('tr')).toHaveTextContent('10———');
  expect(within(rank).getByText('原榜方向').closest('tr')).toHaveTextContent('11110');
  expect(within(rows).getByText(/样本甲/)).toBeVisible();
});

test('keeps trial ranks separate from probabilities and counts only settled picks in the rise rate', async () => {
  const base = { hits: 0, falseAlarms: 0, missed: 1, correct: 0, verifiedCorrect: 0, strongHits: 0,
    brier: .27, selected: 1, settled: 0, winners: 0, strong: 0, drops: 0 };
  const direction = { version: 'trial', quotes: 13, days: 1, samples: 1, up: 1, verified: 0,
    strong: 1, recovered: 0, lost: 0, base, cohort: base };
  const counts = { selected: 3, settled: 2, up: 1, verified: 1, verifiedUp: 1 };
  const shapeRanking = { days: 1, quotes: 13, paired: 12, shape: counts, typical: { ...counts, settled: 3 },
    cohort: { ...counts, settled: 0, up: 0, verified: 0, verifiedUp: 0 } };
  const trial = { ...latest, rows: [{ ...latest.rows[0], cohortProbability: .48, shapeScore: 1.35, shapeRank: 1 }] };
  const report = { ...openingReplay, groups: [{ ...openingReplay.groups[0], direction, shapeRanking, windows: [trial] }] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay: report }} cutoff="14:45" onCutoffChange={vi.fn()} />);
  expect(screen.getByLabelText('量价试排第 1 名')).toBeVisible();
  expect(screen.queryByText('135.0%')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '量价试排' }));
  const table = within(screen.getByRole('table', { name: '同股同量试排' }));
  expect(table.getByText('量价试排').closest('tr')).toHaveTextContent('32150.0%1 / 1');
  expect(table.getByText('十日走势与量能').closest('tr')).toHaveTextContent('33133.3%1 / 1');
  expect(table.getByText('原榜方向').closest('tr')).toHaveTextContent('30———');
  expect(screen.getByText('1 日配对 12 / 13 只次')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '上涨识别' }));
  expect(screen.getByRole('table', { name: '同股上涨识别' })).toBeVisible();
});

test('compares one-percent events with both volume of alerts and two-sided volatility held visible', async () => {
  const miss = { alerts: 1, settled: 1, hits: 0, missed: 1, falseAlarms: 1, nonUp: 0, drops: 0,
    verified: 1, verifiedHits: 0 };
  const hit = { ...miss, hits: 1, missed: 0, falseAlarms: 0, verifiedHits: 1 };
  const pending = { ...miss, settled: 0, falseAlarms: 0, verified: 0 };
  const extremes = { version: 'trial', days: 1, quotes: 8, samples: 7, strong: 1, brier: .14, priorBrier: .18,
    direction: miss, trial: pending, quarter: { direction: miss, swing: hit, trial: hit } };
  const window = { ...latest, rows: [{ ...latest.rows[0], actualMove: .009999, cohortProbability: .49,
    strongProbability: .25, dropProbability: .31, strongPrior: .2, strongRank: 1, strongAlert: false }] };
  const group = { ...openingReplay.groups[0], extremes, windows: [window, openingReplay.groups[0].windows[1]] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay: { ...openingReplay, groups: [group] } }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  await userEvent.click(screen.getByRole('button', { name: '强涨检验' }));
  const fixed = screen.getByRole('table', { name: '强涨与波动排序对照' });
  expect(within(fixed).getByText('双向波动').closest('tr')).toHaveTextContent('1110001 / 1');
  const strict = screen.getByRole('table', { name: '强涨严格条件同量对照' });
  expect(within(strict).getByText('严格条件').closest('tr')).toHaveTextContent('10—————');
  expect(screen.getByText(/历史频率 0.1800 · 模型 0.1400/)).toBeVisible();
  const table = screen.getByRole('table', { name: '逐股强涨检验' });
  expect(within(table).getByText('56.0%')).toBeVisible();
  expect(within(table).getByText('未达')).toBeVisible();
  expect(within(table).getByText('<+1.00%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.getByText(/所选日没有可核验的强涨预测/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '走势修正' }));
  expect(screen.getByText(/样本乙/)).toBeVisible();
});

test('does not assign a rank or a hit before the collection window closes', async () => {
  const row = { ...latest.rows[0], status: 'PENDING' as const, actualMove: undefined, verified: undefined,
    strongProbability: .31, dropProbability: .23, strongPrior: .2 };
  const group = { ...openingReplay.groups[0], samples: 0, windows: [{ ...latest, samples: 0, rows: [row] }] };
  const opening: OpeningReport = { origin: 'FORWARD', through: '2026-12-22T09:37:00', skipped: [], groups: [group] };
  render(<OvernightOpeningCheck data={{ forward, opening }} cutoff="14:45" onCutoffChange={vi.fn()} />);
  await userEvent.click(screen.getByRole('button', { name: '强涨检验' }));
  expect(screen.getByText(/取价中/)).toBeVisible();
  expect(screen.getByText('等待十点')).toBeVisible();
  expect(screen.queryByText('符合')).not.toBeInTheDocument();
  expect(screen.queryByText(/强涨 Brier/)).not.toBeInTheDocument();
});

test('explains a constant primary forecast only for the corresponding day', async () => {
  const group = openingReplay.groups[0];
  const windows = [{ ...latest, levelOnly: true }, group.windows[1]];
  render(<OvernightOpeningCheck data={{ forward, openingReplay: { ...openingReplay, groups: [{ ...group, windows }] } }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  expect(screen.getByText(/主预测不排前 25%/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.queryByText(/主预测不排前 25%/)).not.toBeInTheDocument();
});

test.each([
  ['activityProbability', '开盘量价'],
  ['moveBlendProbability', '方向与涨跌幅融合'],
  ['ceilingBlendProbability', '融合预测与价格上限校正'],
  ['typicalProbability', '十日走势与量能'],
  ['balancedProbability', '开盘与十点预期差'],
  ['confirmedProbability', '尾盘三时点确认'],
  ['fusedProbability', '双模型三时点确认'],
  ['reboundProbability', '开盘低位反弹'],
  ['persistenceProbability', '个股早盘双周期确认'],
  ['gapProbability', '低开缺口反弹'],
  ['flatAdjustedProbability', '窄幅平盘校正'],
] as const)('reports the chosen %s model and preserves the archived probability', async (field, name) => {
  const directionSelection = { field, days: 9, samples: 152, through: '2026-12-18' };
  const window = { ...latest, directionSelection, rows: [{ ...latest.rows[0], probability: .53, cohortProbability: .47 }] };
  const group = { ...openingReplay.groups[0], windows: [window, openingReplay.groups[0].windows[1]] };
  render(<OvernightOpeningCheck data={{ forward, openingReplay: { ...openingReplay, groups: [group] } }}
    cutoff="14:45" onCutoffChange={vi.fn()} />);
  expect(screen.getByText(new RegExp(`主预测 · ${name}`))).toHaveAttribute('title', expect.stringContaining('9 个有效前向日'));
  const table = screen.getByRole('table', { name: '开盘后逐股修正' });
  expect(within(table).getByText('53.0%')).toBeVisible();
  expect(within(table).getByText('47.0%')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '12-21' }));
  expect(screen.getByText(/主预测 · 基础版/)).toBeVisible();
});
