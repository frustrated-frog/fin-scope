import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { EarlierStudy } from './EarlierStudy';
import { segments, validEarlier, type EarlierReport, type Segment } from './earlierReport';
import type { Ready } from './longHorizonReport';

const scenarios = ['base', 'friction', 'delay', 'smaller', 'larger'];

function fixture() {
  function part(name: Segment) {
    const { months, rules, tests, start } = segments[name];
    const dates = [name === 'quality' ? '2019-03-29' : '2018-01-31'];
    for (let i = 0; i < months; i++) {
      const next = new Date(start + 'T00:00:00Z');
      next.setUTCMonth(next.getUTCMonth() + i);
      dates.push(next.toISOString().slice(0, 10));
    }
    dates.push('2021-12-31');
    const funds = ['000300', '510300', '510880', ...(name === 'value' ? [] : ['512890'])];
    const nav = Object.fromEntries([...funds, ...rules].map(k => [k, dates.map(() => 250000)]));
    const summary = { count: months - 11, median: 0, minimum: 0, losses: 0, pending: 0,
      wins: Object.fromEntries([...funds, 'EP_ONLY'].map(k => [k, 0])) };
    const outcome = { net: 0, drawdown: 0, costRate: .01, fills: 10, pending: 0 };
    const series = (v: object) => Object.fromEntries(rules.map(k =>
      [k, Object.fromEntries(scenarios.map(s => [s, structuredClone(v)]))]));
    const numbers = Object.fromEntries(Object.keys(nav).map(k => [k, 0]));
    const launches = Array.from({ length: months - 10 }, (_, i) => {
      const a = i ? i - 1 : 0;
      const b = !i || i === months - 11 ? dates.length - 1 : i + 11;
      return { kind: i ? 'year' : 'full', signal: dates[a], start: dates[a + 1], end: dates[b],
        days: b - a, references: Object.fromEntries(funds.map(k => [k, 0])), accounts: series(outcome) };
    });
    const comparison = { months, tests: Object.fromEntries(tests.map(k =>
      [k, { months, block: 3, iterations: 10000, mean: .02, lower: -.1, upper: .1, adjusted: .3456 }])) };
    const checks = { accounts: rules.length * 5 * launches.length, fills: 1300, priceChecks: 1300, accountDays: 6400 };
    return { dates, nav, comparison, launches, checks, events: {}, selections: {},
      summary: { rolling: series(summary), count: summary.count },
      years: [{ year: start.slice(0, 4), start, nets: numbers }] };
  }
  const rules = segments.quality.rules;
  const values = Object.fromEntries(rules.map(k => [k, 0]));
  const changes = Object.fromEntries(rules.map(k => [k, { targets: 1, days: 8 }]));
  const effects = Object.fromEntries(rules.slice(1).map(k => [k, { full: { added: 0, omitted: 0, shared: 0, net: 0 } }]));
  return {
    digest: 'current', reviewOf: 'prior', version: 'early-cn-v1',
    cases: Object.fromEntries(scenarios.map(k => [k, { capital: 250000 }])),
    parts: { quality: part('quality'), value: part('value') },
    repair: { patch: { days: 12, codes: 3 }, overlap: { minimum: 1, sessions: 81 } },
    bounds: { paired: 930, changes: 4 }, coverage: { eligible: 100, matched: 82, minimum: .82, signals: 33, insufficient: 0 },
    audit: { digest: 'audit', parts: { value: { changes, effects }, quality: { changes, effects } },
      outcomes: { changed: 20, pendingBefore: 70, pendingAfter: 15, original: { value: values, quality: values } },
      prefixes: [2018, 2019, 2020].map(y => ({ through: String(y), paths: 35, signals: 12 })) },
  } as unknown as EarlierReport;
}

test('two vintage pages retain the selected strategy, retire unavailable funds and open actual cash starts', async () => {
  const user = userEvent.setup();
  render(<EarlierStudy report={{ earlier: fixture() } as Ready} />);
  const matrix = screen.getByRole('table', { name: '两期独立账户表现' });
  expect(within(matrix).getByRole('button', { name: '现金流筛查' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(within(matrix).getByRole('button', { name: '财报质量成长' }));
  expect(screen.getByRole('heading', { name: '财报质量成长 · 早期累计收益' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '统计与核验' }));
  expect(within(screen.getByRole('table', { name: '早期配对比较' })).getAllByText('0.3456')).toHaveLength(6);
  await user.click(screen.getByRole('button', { name: '起点与成本' }));
  expect(screen.getByLabelText('多起点规则')).toHaveValue('REPORT');
  expect(screen.getByLabelText('多起点参照')).toHaveValue('512890');
  await user.click(screen.getByRole('button', { name: '2018 起 · 盈价比' }));
  expect(screen.getByLabelText('多起点参照')).toHaveValue('510880');
  expect(screen.queryByRole('option', { name: /512890/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('option', { name: /原组合/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /2018-03 起步/ }));
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2018-03-01');
  await user.selectOptions(screen.getByLabelText('多起点规则'), 'L4');
  await user.click(screen.getByRole('button', { name: '两期表现' }));
  expect(screen.getByLabelText('早期研究规则')).toHaveValue('L4');
});

test('a corrupt earlier date, missing scenario, miscounted win or wrong attribution fails closed', () => {
  const data = fixture();
  expect(validEarlier(data)).toBe(true);
  const changes: ((v: EarlierReport) => void)[] = [
    v => { v.parts.value.launches[1].end = '2024-01-01'; },
    v => { delete v.parts.quality.launches[0].accounts.L4.friction; },
    v => { v.parts.quality.summary.rolling.CASH_VETO.base.wins['512890']++; },
    v => { v.parts.quality.nav.REPORT.pop(); },
    v => { v.audit.parts.value.effects.L4.full.added = 1; },
  ];
  for (const change of changes) {
    const changed = structuredClone(data);
    change(changed);
    expect(validEarlier(changed)).toBe(false);
  }
  data.parts.value.launches.pop();
  render(<EarlierStudy report={{ earlier: data } as Ready} />);
  expect(screen.getByRole('alert')).toHaveTextContent('暂停展示跨期');
});
