import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { QualityGrowthStudy } from './QualityGrowthStudy';
import type { Ready } from './longHorizonReport';
import { gateLabels, qualityNames } from './qualityGrowthReport';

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
