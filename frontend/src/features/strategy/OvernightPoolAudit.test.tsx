import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { OvernightPoolAudit } from './OvernightPoolAudit';
import { LivePoolRisk } from './OvernightPoolRisk';
import type { AdaptiveDay, AdaptiveSummary, FusionDay, FusionGroup, FusionSummary, PoolAudit, PoolGroup, RiskSummary } from './overnightPoolTypes';

const counts = { count: 10, settled: 9, strong: 3, weak: 2, up: 6, mean: .012 };
const stock = { name: '观察甲', code: '600001.SH', reasons: ['ACQUISITION_LIMIT'], eligible: true, qualified: true,
  changePct: 1.23, close: 10, nextClose: 10.31, return: .031, alternate: true };
const first = { day: '2026-12-07', target: '2026-12-08', snapshotAt: '2026-12-07T14:20:01', source: 'EASTMONEY_LIVE',
  selected: counts, outside: counts, qualified: { ...counts, strong: 1 }, missing: { NO_TRADE: 1 },
  qualifiedExamples: [stock], examples: [{ ...stock, name: '观察乙', reasons: ['LOW_LIQUIDITY'], qualified: false }] };
const latest = { ...first, day: '2026-12-08', target: '2026-12-09', snapshotAt: '2026-12-08T14:20:03',
  qualified: { ...counts, strong: 2 }, qualifiedExamples: [{ ...stock, name: '观察丙' }] };
const group: PoolGroup = {
  origin: 'REPLAY', cutoff: '14:30', size: 18, start: first.day, end: latest.day, days: [latest, first],
  selected: counts, outside: { ...counts, strong: 6 }, qualified: counts, eligible: counts, unknownEligibility: 5,
  reasons: [{ ...counts, name: 'MULTIPLE' }], missing: { NO_TRADE: 1 },
  matched: { days: 2, inside: { mean: .01, upRate: .6, weakRate: .12, strongRate: .23 },
    outside: { mean: .02, upRate: .5, weakRate: .18, strongRate: .21 } },
  comparison: { days: 1, windows: 2, changed: 1, better: 1, withoutBest: null,
    base: { mean: .01, upRate: .55, strong: 5, weak: 2 }, alternate: { mean: .02, upRate: .61, strong: 6, weak: 1 } },
};
const data: PoolAudit = {
  through: '2026-12-12T16:00:00', version: 'test', skipped: { NO_SCAN: 1 }, strongThreshold: .03,
  groups: [group, { ...group, size: 6, end: first.day, days: [first] }],
};
const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }));

test('keeps missed stock examples tied to day, eligibility scope, size and evidence origin', async () => {
  render(<OvernightPoolAudit data={data} />);
  expect(screen.getByText('观察丙')).toBeVisible();
  expect(screen.getByText(/峰值日 12-08 · 占本组 66.7%/)).toBeVisible();
  expect(screen.getByText('+1.23%')).toBeVisible();
  expect(screen.getByText('+3.10%')).toBeVisible();
  await click(/2026-12-07 · 1 条/);
  expect(screen.getByText('观察甲')).toBeVisible();
  await click('全部未入选');
  expect(screen.getByText('观察乙')).toBeVisible();
  await click('6 个名额');
  expect(screen.getByText('观察甲')).toBeVisible();
  await click('前向冻结');
  expect(screen.getByText(/等待 14:30 按时冻结/)).toBeVisible();
  expect(screen.queryByText('观察甲')).toBeNull();
  await click('14:45');
  await click('历史回放');
  expect(screen.getByText(/14:45 暂无可核对/)).toBeVisible();
});

test('separates comparable days, all rejection reasons and full list comparisons', async () => {
  render(<OvernightPoolAudit data={data} />);
  const table = screen.getByRole('table', { name: '同条件涨跌对照' });
  expect(within(table).getByText('12.0%')).toBeVisible();
  expect(within(table).getByText('23.0%')).toBeVisible();
  await click('落选原因');
  expect(screen.getByText('多项条件')).toBeVisible();
  await click('同名额实验');
  expect(screen.getByText('完整核验 1 / 2 日')).toBeVisible();
  expect(screen.getByText('成交额优先')).toBeVisible();
  expect(screen.getByText('样本不足')).toBeVisible();
});

test('pending forward scans have no spurious zero returns and never show replay examples', async () => {
  const pending = { ...counts, mean: null, settled: 0, strong: 0, weak: 0, up: 0 };
  const day = { ...latest, qualified: pending, qualifiedExamples: [], missing: { PENDING: 10 } };
  render(<OvernightPoolAudit data={{ ...data, groups: [group, { ...group, origin: 'FORWARD', days: [day],
    qualified: pending, matched: { days: 0 }, comparison: { days: 0, windows: 1, changed: 0 } }] }} />);
  expect(screen.getByText(/等待入选与未入选/)).toBeVisible();
  expect(screen.getByText(/当日还没有可核验/)).toBeVisible();
  expect(screen.queryByText('观察丙')).toBeNull();
  await click('同名额实验');
  expect(screen.getByText(/等待两份名单/)).toBeVisible();
});

const signals = { change: .086, overheated: true, fade: true, stall: null, drawdown: .028,
  volumeRatio: null, multiple: null, move: null };
const prediction = { code: stock.code, name: '强势甲', up: .3, down: .14, fixed: false, signals, return: .031 };
const forecast = { day: latest.day, target: latest.target, asOf: '2026-12-08T14:27:00', marketAt: null, trainingDays: 10,
  trainingThrough: '2026-12-04', samples: 192, rows: [{ ...prediction, balanced: 1 },
    { ...prediction, base: 1, name: '原选乙', code: '600002.SH' }, { ...prediction, upOnly: 1, name: '上行丙', code: '600003.SH' }] };
const arm = { up: 1, down: 0, mean: .031, changed: 1, lostUp: 1, addedUp: 1, avoidedDown: 0, addedDown: 0 };
const study: RiskSummary = {
  version: 'test', minimumDays: 8, minimumNames: 18, status: { READY: 2 },
  errors: { days: 1, count: 3, up: .21, down: .13, upPrior: .22, downPrior: .14 },
  comparison: { windows: 2, paired: 1, base: arm, upOnly: arm, balanced: arm, withoutBest: null },
  signals: [{ name: 'fade', known: 7, positive: 2, unknown: 1, days: 2,
    hit: { up: .38, down: .46 }, other: { up: .24, down: .23 } }],
  days: [forecast, { ...forecast, day: first.day, target: first.target, asOf: '2026-12-07T14:27:00',
    rows: [{ ...prediction, base: 1, upOnly: 1, balanced: 1, name: '前日丁', fixed: true, return: null, missing: 'REFERENCE_CHANGED' }] }],
};

test('separates probability error, complete list comparisons and stock outcomes for the selected day and arm', async () => {
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk: study }, data.groups[1]] }} />);
  await click('涨跌风险');
  expect(screen.getByText('1 / 2 日')).toBeVisible();
  expect(screen.getByText('0.1300')).toBeVisible();
  expect(screen.getByText(/剩余样本不足/)).toBeVisible();
  expect(screen.queryByText('观察丙')).toBeNull();
  const table = within(screen.getByRole('table', { name: '逐股大涨与大跌概率' }));
  expect(table.getByText(/强势甲/)).toBeVisible();
  expect(table.getByText('14.0%')).toBeVisible();
  expect(table.getByText('涨幅偏高 · 冲高回落')).toBeVisible();
  expect(table.getByText('+3.10%')).toBeVisible();
  await click('仅看大涨');
  expect(table.getByText(/上行丙/)).toBeVisible();
  expect(table.queryByText(/强势甲/)).toBeNull();
  await click('原名单');
  expect(table.getByText(/原选乙/)).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('风险预测日期'), first.day);
  expect(table.getByText(/前日丁/)).toBeVisible();
  expect(table.getByText('固定观察')).toBeVisible();
  expect(table.getByText('前收不符')).toBeVisible();
  expect(table.queryByText('+3.10%')).toBeNull();
  await click('6 个名额');
  expect(screen.queryByRole('button', { name: '涨跌风险' })).toBeNull();
  expect(screen.getByRole('button', { name: '同条件对照', pressed: true })).toBeVisible();
});

test('displays descriptive signals without inventing fitted probabilities or settled lists', async () => {
  const risk = { ...study, days: [], errors: null, status: { INSUFFICIENT: 2 }, comparison: { paired: 0, windows: 0 } };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk }] }} />);
  await click('涨跌风险');
  expect(screen.getByText(/未达训练条件 2 日/)).toBeVisible();
  expect(screen.getByText('46.0% / 23.0%')).toBeVisible();
  expect(screen.getByText(/本组尚无有效预测/)).toBeVisible();
  expect(screen.queryByRole('table', { name: '逐股大涨与大跌概率' })).toBeNull();
  expect(screen.queryByRole('table', { name: '三组名单换股得失' })).toBeNull();
});

test('risk calculation errors leave the original pool review usable', () => {
  render(<OvernightPoolAudit data={{ ...data, riskError: 'ValueError' }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('涨跌风险统计读取失败');
  expect(screen.getByText('观察丙')).toBeVisible();
});

const environment: AdaptiveDay = {
  regime: 'BROAD_DOWN', mean: -.02, breadth: .21, quotes: 5400, marketAt: latest.snapshotAt,
  previous: first.day, flowAt: '2026-12-07T16:21:00', flowReceivedAt: data.through, industries: 90,
  stages: ['balanced', 'market', 'industry', 'flow'], coverage: { market: { days: 12, count: 84 }, flow: { days: 9, count: 74 } },
  rows: [{ ...prediction, peer: { industries: ['881001'], peers: 19, universe: 20, mean: .01, breadth: .6, netInflow: -3e8 },
    estimates: { balanced: { rank: 1, up: .32, down: .27 }, flow: { rank: 1, up: .33, down: .21 } } }],
};
const stats = { ...arm, upBrier: .1567, downBrier: .2345, withoutBest: -.0015 };
const groups: AdaptiveSummary['groups'] = ['ALL', 'BROAD_UP', 'BROAD_DOWN'].map((_, i) => ({
  regime: i === 0 ? 'ALL' : i === 1 ? 'BROAD_UP' : 'BROAD_DOWN',
  windows: i === 0 ? 2 : 1, paired: i === 0 ? 2 : 1, count: i === 0 ? 168 : 84, evaluated: i === 0 ? 2 : 1, importedLater: i === 0 ? 2 : 1,
  arms: { balanced: stats, market: stats, industry: stats, flow: stats },
}));

test('keeps regime, date, probabilities and prior close flows together and separates late imports', async () => {
  const earlier: AdaptiveDay = { ...environment, regime: 'BROAD_UP', previous: null, flowAt: null,
    rows: [{ ...environment.rows[0], peer: null, name: '前日样本' }] };
  const risk: RiskSummary = { ...study, adaptive: { version: 'test', incomplete: 0, groups },
    days: [{ ...forecast, adaptive: environment }, { ...study.days[1], adaptive: earlier }] };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk }] }} />);
  await click('环境对照');
  expect(screen.getByText('2 日 / 168 条')).toBeVisible();
  expect(screen.getByText(/2 日的资金档案在决策后才同步/)).toBeVisible();
  expect(screen.getByText(/2026-12-07 行业净流入/)).toBeVisible();
  const rows = within(screen.getByRole('table', { name: '环境模型逐股概率' }));
  expect(rows.getByText('-3.00')).toBeVisible();
  expect(rows.getByText('33.0%')).toBeVisible();
  await click('原风险模型');
  expect(rows.getByText('32.0%')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('环境预测日期'), first.day);
  expect(rows.getByText(/前日样本/)).toBeVisible();
  expect(screen.getByText(/缺上一交易日行业资金/)).toBeVisible();
  await click('普跌 · 1 日');
  expect(screen.getByLabelText('环境预测日期')).toHaveValue(latest.day);
  expect(screen.getByText('1 日 / 84 条')).toBeVisible();
  expect(rows.queryByText(/前日样本/)).toBeNull();
  await click('涨跌风险');
  expect(screen.queryByRole('group', { name: '市场强弱' })).toBeNull();
});

test('empty adaptive results never display a zero error or a list from another experiment', async () => {
  const risk = { ...study, days: [], adaptive: { version: 'test', incomplete: 0,
    groups: [{ ...groups[0], paired: 0, windows: 0, importedLater: 0, count: 0 }] } };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk }] }} />);
  await click('环境对照');
  expect(screen.getByText(/本组尚无有效风险预测/)).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.queryByLabelText('环境预测日期')).toBeNull();
});

test('live partial experiments expose only available stages and hide all realized prices', async () => {
  const adaptive: AdaptiveDay = { ...environment, stages: ['balanced', 'market'], previous: null, flowAt: null,
    flowReceivedAt: null, coverage: { market: { days: 10, count: 83 } },
    rows: [{ ...environment.rows[0], peer: null, estimates: { market: { rank: 1, up: .29, down: .25 } } }] };
  render(<LivePoolRisk day={{ ...forecast, adaptive }} cutoff="14:30" />);
  await userEvent.click(screen.getByText(/前向冻结名单/));
  await userEvent.click(screen.getByText(/查看市场、行业与上一交易日资金对照/));
  expect(screen.getByRole('button', { name: '加入市场', pressed: true })).toBeVisible();
  expect(screen.queryByRole('button', { name: '再加资金' })).toBeNull();
  expect(screen.getByText('29.0%')).toBeVisible();
  expect(screen.queryByText('次日实际')).toBeNull();
  expect(screen.queryByText('+3.10%')).toBeNull();
});

const fusion: FusionDay = {
  regime: 'BROAD_DOWN', weights: { balanced: .55, market: .45 }, shifts: { up: .01, down: -.01, middle: 0 },
  days: 1, sameDays: 0, through: first.day, samples: 25,
  rows: [{ ...prediction, models: ['balanced', 'market'], flags: ['LIMITED', 'SPLIT', 'WIDE'],
    base: { up: .3, down: .14 }, equal: { up: .2, down: .17 }, weighted: { up: .21, down: .167 },
    calibrated: { up: .22, down: .157 }, range: .26, deviation: .13,
    ranks: { base: 1, equal: 1, weighted: 1, calibrated: 1, guarded: 1 } }],
};
const feedback: FusionGroup = {
  scope: 'UPDATED', windows: 1, updated: 1, paired: 1, evaluated: 1, count: 25, importedLater: 0,
  arms: { base: stats, equal: stats, weighted: stats, calibrated: { ...stats, upBias: .045, downBias: -.1 }, guarded: stats },
  confidence: { days: 1, flagged: { count: 14, error: .13, up: .25, down: .12 }, other: { count: 11, error: .11, up: .2, down: .1 } },
};
const mixture: FusionSummary = {
  version: 'test', minNames: 18, priorDays: 12, smallMargin: .02, wideRange: .1,
  groups: [{ ...feedback, scope: 'ALL', windows: 2, importedLater: 1 }, feedback,
    { ...feedback, scope: 'COLD', updated: 0, paired: 0, evaluated: 0, count: 0, confidence: { days: 0 },
      arms: { base: {}, equal: {}, weighted: {}, calibrated: {}, guarded: {} } }],
};

test('fusion ties weights, score, confidence checks and outcomes to the chosen list and feedback dates', async () => {
  const cold: FusionDay = { ...fusion, days: 0, samples: 0, through: null, weights: { balanced: .5, market: .5 },
    shifts: { up: 0, middle: 0, down: 0 }, rows: [{ ...fusion.rows[0], name: '起步样本', return: null, missing: 'NO_TRADE' }] };
  const risk = { ...study, fusion: mixture, days: [{ ...forecast, fusion }, { ...study.days[1], fusion: cold }] };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk }, data.groups[1]] }} />);
  await click('模型融合');
  const rows = within(screen.getByRole('table', { name: '融合逐股概率' }));
  const date = screen.getByLabelText('融合预测日期');
  expect(screen.getByText(/1 日使用后来同步/)).toBeVisible();
  expect(screen.getByText('+4.50 / -10.00')).toBeVisible();
  expect(screen.getByText('55.0%')).toBeVisible();
  expect(rows.getByText('模型不足 · 方向分歧 · 差距大')).toBeVisible();
  expect(rows.getByText('+6.30')).toBeVisible();
  await click('分歧扣分');
  expect(rows.getByText('-6.70')).toBeVisible();
  expect(rows.getByText('22.0%')).toBeVisible();
  await click('原风险模型');
  expect(screen.queryByLabelText('当日模型权重')).toBeNull();
  expect(rows.getByText('30.0%')).toBeVisible();
  await click('等权融合');
  expect(screen.getAllByText('50.0%')).toHaveLength(2);
  await click('动态权重');
  expect(screen.getByText(/概率未校准/)).toBeVisible();
  expect(rows.getByText('21.0%')).toBeVisible();
  await userEvent.selectOptions(date, first.day);
  expect(rows.getByText('缺价或无成交')).toBeVisible();
  expect(screen.getByText(/尚无可用反馈/)).toBeVisible();
  await click('已有反馈 · 1 日');
  expect(date).toHaveValue(latest.day);
  expect(rows.getByText('+3.10%')).toBeVisible();
  await userEvent.click(screen.getByText(/低置信提示是否有效/));
  expect(screen.getByText('0.13000')).toBeVisible();
  await click('等权起步 · 1 日');
  expect(date).toHaveValue(first.day);
  expect(screen.getByText(/等待同一天/)).toBeVisible();
  expect(screen.queryByText('0.00000')).toBeNull();
  expect(rows.queryByText('+3.10%')).toBeNull();
  await click('6 个名额');
  expect(screen.queryByRole('button', { name: '模型融合' })).toBeNull();
});

test('unavailable fusion does not substitute other forecasts or empty metrics', async () => {
  const risk = { ...study, fusion: { ...mixture, groups: [{ ...mixture.groups[0], windows: 0 }] } };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, risk }] }} />);
  await click('模型融合');
  expect(screen.getByText(/暂无可核验的融合预测/)).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  expect(screen.queryByLabelText('融合预测日期')).toBeNull();
});

test('frozen lists show model disagreement and never render next-day outcomes', async () => {
  render(<LivePoolRisk day={{ ...forecast, fusion }} cutoff="14:45" />);
  await userEvent.click(screen.getByText(/前向冻结名单/));
  await userEvent.click(screen.getByText(/查看模型融合/));
  await click('分歧扣分');
  expect(screen.getByText('-6.70')).toBeVisible();
  expect(screen.queryByText('次日实际')).toBeNull();
  expect(screen.queryByText('+3.10%')).toBeNull();
});

test('separates missed scans from ranked candidates and clears comparisons when coverage changes', async () => {
  const stages = { rejected: counts, outside: counts, unscored: { ...counts, settled: 0, mean: null }, lower: counts, top: counts };
  const attribution = { statusCounts: { MISMATCH: 1, SCORED: 1 }, limits: [
    { k: 3, stages, paired: 1, wins: 1, lift: .003, withoutBest: null },
    { k: 6, stages, paired: 0, wins: 0, lift: null, withoutBest: null },
  ] };
  render(<OvernightPoolAudit data={{ ...data, groups: [{ ...group, attribution }, data.groups[1]] }} />);
  await click('选股环节');
  expect(screen.getByText(/名单或快照不符 1 日/)).toBeVisible();
  expect(screen.getByText('+0.300 个百分点')).toBeVisible();
  const table = screen.getByRole('table', { name: '选股各环节涨跌分布' });
  expect(within(table).getAllByRole('row')).toHaveLength(6);
  expect(within(table).getByText('入池 · 无可核对评分')).toBeVisible();
  expect(screen.queryByText('观察丙')).toBeNull();
  await click('前 6 名');
  expect(screen.queryByText('+0.300 个百分点')).toBeNull();
  expect(screen.getByText('无配对')).toBeVisible();
  await click('6 个名额');
  expect(screen.queryByText('选股环节')).toBeNull();
  expect(screen.getByText('观察甲')).toBeVisible();
});
