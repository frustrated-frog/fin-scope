import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { QualityGrowthStudy } from './QualityGrowthStudy';
import type { Ready } from './longHorizonReport';
import { allNames, followupNames, gateLabels, qualityNames, stressPairs, supplementCases } from './qualityGrowthReport';

function fixture(): Ready {
  const dates = ['2021-12-31', '2022-12-01', '2022-12-30', '2023-01-03', '2023-02-01'];
  const cases = ['base', 'friction', 'delay', 'smaller', 'larger'];
  const rules = Object.keys(qualityNames);
  const launches = [
    { kind: 'full', days: 4, signal: dates[0], start: dates[1], end: dates[4] },
    { kind: 'holdout', days: 2, signal: dates[2], start: dates[3], end: dates[4] },
    { kind: 'year', days: 2, signal: dates[0], start: dates[1], end: dates[2] },
  ];
  const refs = { '512890': .12, '510880': .07, '510300': .05, '000300': .01 };
  function accounts(keys: string[], origin = false) {
    return Object.fromEntries(keys.map((k, i) => [k, Object.fromEntries(cases.map(id =>
      [id, { net: (origin ? .25 : .1 + i * .01) - (id === 'friction' ? origin ? .1 : .02 : 0),
        costRate: .02, fills: 20, drawdown: -.08, pending: 0, basisGaps: 0 }]))]));
  }
  const stats = { count: 1, losses: 0, median: .1, minimum: .1, maximum: .1, pending: 0,
    wins: { EP_ONLY: 0, '000300': 1, '510300': 1, '510880': 1, '512890': 0 } };
  const base = {
    digest: 'base', cases: Object.fromEntries(cases.map(id => [id, { capital: 250000 }])),
    launches: launches.map(r => ({ ...r, references: refs, accounts: accounts(['EP_ONLY'], true) })),
  };
  const signals = [dates[0], dates[2], dates[3]].map(day => ({
    day, latest: '2021-11-22', period: '2020-09-30', eligible: 120, matched: 100, sufficient: true,
    reasons: { noReport: 20 }, months: ['2021-11-30', '2020-11-30', '2021-10-29', '2020-10-30'],
  }));
  const curves = Object.fromEntries([...rules, 'EP_ONLY'].map((key, i) =>
    [key, [100, 105, 95, 101, key === 'EP_ONLY' ? 125 : 110 + i]]));
  const nets = { ...Object.fromEntries(rules.map(k => [k, .1])), EP_ONLY: .25, '512890': .12 };
  const tests = [...rules.flatMap(k => [k + '-EP_ONLY', k + '-512890']), 'REPORT-NO_CASH', 'RECENT-LAGGED'];
  const qualityGrowth = {
    primary: 'REPORT', version: 'quality-growth-v1', baseline: base.digest, target: '512890',
    digest: 'quality', inputDigest: 'inputs', signals, curves, checks: { accounts: 75, accountDays: 200, fills: 1500 },
    inputs: Object.fromEntries(['cash', 'income', 'ratios'].map(k => [k, { parts: 3, rows: 150 }])),
    launches: launches.map(r => ({ ...r, accounts: accounts(rules) })),
    years: [{ year: '2022', nets, omitted: { ...nets, REPORT: -.43 } }],
    selections: Object.fromEntries([...rules, 'EP_ONLY'].map(k => [k, { total: 60, changed: 20, missing: 1 }])),
    summary: {
      gates: Object.fromEntries(Object.keys(gateLabels).map(id => [id, false])), eligible: false,
      rolling: Object.fromEntries(rules.map(k => [k, Object.fromEntries(cases.map(id => [id, stats]))])),
      coverage: { signals: 3, eligible: 360, matched: 300, poorest: dates[0], minimum: 100/120,
        insufficient: 0, reasons: { noReport: 60 } },
    },
    comparison: {
      months: 2, tests: Object.fromEntries(tests.map(id => [id, { months: 2, mean: null, adjusted: null }])),
      states: { up: { months: 2, means: nets }, down: { months: 0, means: {} } },
    },
  };
  return { qualityGrowth, cashStarts: base, study: { dates, capital: 100 },
    styleFunds: { curves: { '512890': [100, 98, 101, 111, 112] } } } as unknown as Ready;
}

function withSupplement() {
  const report = fixture();
  const q = report.qualityGrowth!;
  const keys = Object.keys(followupNames);
  const raw = Object.fromEntries(['EP_ONLY', 'REPORT', ...keys].map(k => [k, { top20: 1, top40: 2 }]));
  const toSupplement = <T,>(rows: Record<string, T>) =>
    Object.fromEntries(keys.map((key, i) => [key, rows[Object.keys(qualityNames)[i]]]));
  const nets = q.years[0].nets;
  const common = { ...nets, ...toSupplement(nets) };
  q.reviewOf = 'initial';
  q.cashReview = {
    original: q.reviewOf, changed: 2, pendingBefore: 2, pendingAfter: 0, before: { full: nets, holdout: nets },
    notices: ['000685', '000958'].map(code => ({ code, name: code, ex: '2025-01-15',
      cash: .35, url: 'https://static.cninfo.com.cn/' + code + '.PDF' })),
  };
  q.followup = {
    version: 'quality-order-v1', parent: q.digest, digest: 'supplement', checks: { accounts: 45, accountDays: 500, fills: 35 },
    signals: q.signals.map(({ day }) => ({ day, raw: structuredClone(raw), vetoed: 9 })),
    selections: { ...q.selections, ...toSupplement(q.selections) },
    excluded: Object.fromEntries(Object.keys(raw).map(k => [k, { scope: 1 }])),
    curves: toSupplement(q.curves), rolling: toSupplement(q.summary.rolling),
    launches: q.launches.map(r => ({ ...r, accounts: toSupplement(r.accounts) })),
    years: [{ ...q.years[0], nets: common, omitted: common }],
    comparison: { ...q.comparison, tests: Object.fromEntries(supplementCases.map(([key]) =>
      [key, q.comparison.tests['REPORT-EP_ONLY']])) },
  };
  const paths = { ...q.curves, ...q.followup.curves };
  q.attribution = {
    digest: 'audit', parent: q.digest, followup: q.followup.digest,
    rows: Object.fromEntries(Object.keys(allNames).map(key => {
      const net = (paths[key][4] - paths.EP_ONLY[4]) / 100;
      const full = { net, added: net, omitted: 0, shared: 0 };
      return [key, { full, annual: { '2022': { ...full } }, costSaving: 0, distribution: 0,
        positive: [{ code: '600000', name: null, at: '2022-12-01', pnl: 2, contribution: .02 }], negative: [] }];
    })),
  };
  return report;
}

test('links rule, curve, year and cash launches with the exact same friction in both arms', async () => {
  const user = userEvent.setup();
  render(<QualityGrowthStudy report={fixture()} />);
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', expect.stringContaining('财报质量成长 +10.00%'));
  await user.click(screen.getByRole('button', { name: '剔除该年' }));
  expect(screen.getByRole('table', { name: '年度依赖复核' })).toHaveTextContent('-43.00%');
  await user.click(screen.getByRole('button', { name: '替换盈价比' }));
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', expect.stringContaining('替换盈价比 +12.00%'));
  await user.click(screen.getByRole('button', { name: '起点与成本' }));
  expect(screen.getByLabelText('多起点规则')).toHaveValue('DIRECT');
  expect(screen.getByLabelText('多起点参照')).toHaveValue('EP_ONLY');
  const scenarios = screen.getByRole('table', { name: '同一起点的压力对照' });
  const friction = within(scenarios).getByRole('row', { name: /双倍摩擦/ });
  expect(friction).toHaveTextContent('-5.00');
  await user.click(within(friction).getByRole('button'));
  expect(screen.getByRole('table', { name: '现金启动区间' })).toHaveTextContent('+15.00%');
  await user.selectOptions(screen.getByLabelText('多起点规则'), 'RECENT');
  await user.click(screen.getByRole('button', { name: '统计与财报' }));
  expect(screen.getByLabelText('质量成长检验规则')).toHaveValue('RECENT');
  expect(screen.getByRole('table', { name: '质量成长月收益差检验' })).toHaveTextContent('不足 18 个');
  expect(screen.getByRole('table', { name: '市场状态与次月表现' })).toHaveTextContent('无样本');
  await user.selectOptions(screen.getByLabelText('财报信号日'), '2022-12-30');
  expect(screen.getByLabelText('财报信号日')).toHaveValue('2022-12-30');
});

test('declines missing releases, unpaired dates, changed curves, and late statements locally', () => {
  const report = fixture();
  const { rerender } = render(<QualityGrowthStudy report={{ ...report, qualityGrowth: undefined }} />);
  expect(screen.getByRole('status')).toHaveTextContent('没有已核验');
  for (const field of ['day', 'latest', 'equity', 'paired', 'cash', 'observations']) {
    const copy = fixture();
    const q = copy.qualityGrowth!;
    switch (field) {
      case 'day': q.signals[1].day = '2022-12-31'; break;
      case 'latest': q.signals[0].latest = q.signals[0].day; break;
      case 'equity': q.curves.LAGGED[4] = 99999; break;
      case 'paired': q.launches[1].start = q.launches[2].start; break;
      case 'cash': q.reviewOf = 'wrong'; break;
      case 'observations': q.summary.coverage.matched -= 1; break;
    }
    rerender(<QualityGrowthStudy report={copy} />);
    expect(screen.getByRole('alert')).toHaveTextContent('不一致');
  }
});

test('keeps the same supplemental strategy across returns, contributors, starts and six tests', async () => {
  const user = userEvent.setup();
  render(<QualityGrowthStudy report={withSupplement()} />);
  await user.click(screen.getByRole('button', { name: '补充三组' }));
  await user.click(screen.getByRole('button', { name: '现金流筛查' }));
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', expect.stringContaining('现金流筛查 +12.00%'));
  expect(screen.getByRole('table', { name: '排序与最终目标中的缺数席次' })).toHaveTextContent('原组合');
  await user.click(screen.getByRole('button', { name: '换股归因' }));
  expect(screen.getByRole('table', { name: '逐年损益差归因' })).toHaveTextContent('-13.00');
  expect(screen.getByText('-15.00 个百分点')).toBeInTheDocument();
  expect(screen.getByRole('table', { name: '正贡献最大' })).toHaveTextContent('当日缺名称');
  await user.click(screen.getByRole('button', { name: '起点与成本' }));
  expect(screen.getByLabelText('多起点规则')).toHaveValue('CASH_VETO');
  await user.click(screen.getByRole('button', { name: '统计与财报' }));
  expect(screen.getByLabelText('质量成长检验规则')).toHaveValue('CASH_VETO');
  const table = screen.getByRole('table', { name: '质量成长月收益差检验' });
  expect(within(table).getAllByRole('row')).toHaveLength(7);
  await user.selectOptions(screen.getByLabelText('质量成长检验规则'), 'LOCK_NO_CASH');
  expect(within(table).getByRole('row', { name: /保留名次对去现金流/ })).toHaveAttribute('data-active', 'true');
  await user.click(screen.getByRole('button', { name: '首轮五组' }));
  expect(screen.getByLabelText('质量成长检验规则')).toHaveValue('REPORT');
  expect(screen.getByText(/初算/, { selector: 'p' })).toHaveTextContent('收益有变');
});

test('isolates damaged contributor totals, rank counts and supplemental pairings from the primary results', () => {
  const { rerender } = render(<QualityGrowthStudy report={withSupplement()} />);
  for (const field of ['annual', 'parent', 'coverage', 'comparison', 'validDay']) {
    const report = withSupplement();
    const q = report.qualityGrowth!;
    switch (field) {
      case 'annual': q.attribution!.rows.CASH_VETO.annual['2022'].net -= .1; break;
      case 'parent': q.attribution!.followup = 'other'; break;
      case 'coverage': q.followup!.signals[1].raw.LOCK.top20 = 0; break;
      case 'comparison': delete q.followup!.comparison.tests['LOCK-REPORT']; break;
      case 'validDay': q.followup!.launches[0].signal = '2009-01-01'; break;
    }
    rerender(<QualityGrowthStudy report={report} />);
    expect(screen.getByRole('alert')).toHaveTextContent('已隐藏');
    expect(screen.queryByRole('button', { name: '换股归因' })).toBeNull();
    expect(!!screen.queryByRole('button', { name: '补充三组' })).toBe(['annual', 'parent'].includes(field));
    expect(screen.getByRole('button', { name: '财报质量成长' })).toBeInTheDocument();
  }
});

test('uses the matching rerun for both accounts and hides only the stress panel on code drift', async () => {
  const user = userEvent.setup();
  const report = withSupplement();
  const q = report.qualityGrowth!;
  const row = q.attribution!.rows.CASH_VETO;
  const excluded = { positive: ['600001', '600002', '600003'], negative: ['600004', '600005', '600006'] };
  for (const group of ['positive', 'negative'] as const) {
    const pnl = group === 'positive' ? 1 : -1;
    row[group] = excluded[group].map(code => ({ code, name: '历史名称', at: '2022-12-01', pnl, contribution: pnl / 100 }));
  }
  const keys = Object.values(stressPairs).flat().filter(k => k !== 'EP_ONLY');
  const stats = Object.fromEntries(Object.keys(report.cashStarts!.cases).map(id =>
    [id, { count: 1, wins: 0, pending: 0, losses: 0, peerLosses: 0 }]));
  q.cashStress = {
    digest: 'stress', attribution: q.attribution!.digest, version: 'cash-stress-v1',
    launches: q.launches.slice(0, 2).map(r => ({ ...r, accounts: Object.fromEntries(
      keys.map((k, i) => [k, r.accounts[Object.keys(qualityNames)[i]]])) })),
    summary: { positive: stats, negative: stats, statements: stats }, more: 0, vetoed: 0,
    excluded, checks: { accounts: 75, accountDays: 150, fills: 120 }, changed: Object.fromEntries(keys.map(k => [k, 5])),
  };
  const { rerender } = render(<QualityGrowthStudy report={report} />);
  await user.click(screen.getByRole('button', { name: '补充三组' }));
  await user.click(screen.getByRole('button', { name: '现金流筛查' }));
  await user.click(screen.getByRole('button', { name: /查看剔除前三/ }));
  const study = screen.getByRole('table', { name: '双边剔除与取消估算要求' });
  expect(within(study).getByRole('row', { name: /剔除正贡献/ })).toHaveTextContent('+10.00%+11.00%-1.00');
  await user.selectOptions(screen.getByLabelText('现金流重跑条件'), 'friction');
  expect(within(study).getByRole('row', { name: /剔除正贡献/ })).toHaveTextContent('+8.00%+9.00%-1.00');
  await user.click(within(study).getByRole('button', { name: /取消估算门槛/ }));
  expect(within(study).getByRole('row', { name: /取消估算门槛/ })).toHaveTextContent('+12.00%+15.00%-3.00');
  expect(screen.getByText(/筛查目标改变 5 席/)).toBeInTheDocument();
  q.cashStress.excluded.positive[0] = '000000';
  rerender(<QualityGrowthStudy report={{ ...report }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('已隐藏');
  expect(screen.queryByLabelText('现金流重跑条件')).toBeNull();
  expect(screen.getByRole('table', { name: '逐年损益差归因' })).toBeInTheDocument();
});
