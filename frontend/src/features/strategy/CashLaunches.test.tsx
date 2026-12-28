import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { CandidateValidation, ForwardEvidence } from './CandidateValidation';
import { CashLaunches } from './CashLaunches';
import type { Preflight } from './forwardPreflightReport';
import type { CashStarts, EarningsCheck, ForwardStatus, Launch } from './longHorizonReport';

function sample(): CashStarts {
  const cases = Object.fromEntries(['base', 'friction', 'delay', 'smaller', 'larger'].map(id =>
    [id, { capital: id === 'smaller' ? 100000 : 250000, friction: 1, delay: 1 }]));
  const keys = ['DOWNSIDE', 'L1', 'L4', 'EP_ONLY'];
  const references = { '512890': .10, '510880': .07, '510300': .05, '000300': 0 };
  function book(kind: Launch['kind'], start: string, end: string, result: number): Launch {
    const accounts = Object.fromEntries(keys.map(key => [key, Object.fromEntries(
      Object.keys(cases).map(id => [id, { net: result + (key === 'EP_ONLY' ? .05 : 0) - (id === 'smaller' ? .01 : 0),
        fills: 123, drawdown: -.12, costRate: .02, pending: id === 'smaller' ? 1 : 0 }]))]));
    return { kind, start, end, signal: '2021-12-31', days: 242, accounts, references };
  }
  const stats = { count: 2, losses: 1, wins: { '512890': 1, '510880': 1, '510300': 1, '000300': 1 },
    minimum: -.01, maximum: .23, median: .11, pending: 0, worstDrawdown: -.12 };
  const summary = Object.fromEntries(keys.map(k => [k, Object.fromEntries(Object.keys(cases).map(id => [id, stats]))]));
  return { cases, summary, original: 'original', reviewed: 'reviewed', styles: 'styles', digest: 'digest', launches: [
    book('full', '2022-01-04', '2026-12-25', .18), book('holdout', '2025-01-02', '2026-12-25', .04),
    book('year', '2022-01-04', '2022-12-30', -.01), book('year', '2022-02-07', '2023-01-20', .23),
  ] };
}

test('links cash start, reference, rule and charge selection without mixing partial-year and complete accounts', async () => {
  render(<CashLaunches data={sample()} initial="L2" />);
  const user = userEvent.setup();
  const heatmap = within(screen.getByRole('table', { name: '各月从现金启动的十二个月回报' }));
  const pressure = screen.getByRole('table', { name: '同一起点的压力对照' });
  const calendar = screen.getByRole('table', { name: '现金启动区间' });
  expect(screen.getByLabelText('多起点规则')).toHaveValue('L4');
  expect(pressure).toHaveTextContent('+4.00%');
  expect(heatmap.getAllByText('未满期')).toHaveLength(10);
  await user.click(heatmap.getByRole('button', { name: '2022-02 起步 +23.0%' }));
  expect(pressure).toHaveTextContent('+23.00%');
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2022-02-07 至 2023-01-20');
  await user.selectOptions(screen.getByLabelText('多起点参照'), '510880');
  await user.click(screen.getByRole('button', { name: '较参照 / 百分点' }));
  expect(heatmap.getByRole('button', { name: '2022-02 起步 +16.0' })).toHaveAttribute('aria-pressed', 'true');
  await user.selectOptions(screen.getByLabelText('多起点规则'), 'EP_ONLY');
  await user.click(within(pressure).getByRole('button', { name: '10 万元' }));
  expect(screen.getByText(/现金 100,000 元/)).toBeInTheDocument();
  expect(screen.getByText(/所选账本有待核/)).toBeInTheDocument();
  expect(heatmap.getByRole('button', { name: '2022-02 起步 +20.0' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(within(calendar).getByRole('button', { name: '2022' }));
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2022-01-04 至 2022-12-30');
});

function sampleForward(): ForwardStatus {
  return {
    registered: '2026-12-27T01:00:00+08:00', digest: 'valid', captured: 0, missed: [], latest: null,
    rules: { primary: 'EP_ONLY', secondary: 'L4', minMonths: 18, target: '512890', start: '2026-12-31T15:00:00+08:00' },
    upcoming: { day: '2026-12-31', start: '2026-12-31T15:00:00+08:00', cutoff: '2027-01-04T09:15:00+08:00' },
  };
}

function checks(cash: CashStarts): EarningsCheck {
  function interval(row: Launch) {
    const net = row.accounts.EP_ONLY.base.net;
    const item = { net, pending: 0, basisGaps: 4, drawdown: -.08, costRate: .012, exposure: .80, fills: 13, months: 12,
      withoutLeaders: net - .05, missingSelections: 5 };
    const keys = ['L1', 'W25', 'EP_ONLY', 'W75', 'VALUE', 'LOW', 'HIGH', 'ALIGNED', 'LAG'];
    return { ...row, fund: .10, pairedStart: row.start, pairedFund: .10, rows: Object.fromEntries(keys.map(k => [k, item])) };
  }
  return { baseline: cash.digest, target: '512890', digest: 'checked',
    intervals: { full: interval(cash.launches[0]), holdout: interval(cash.launches[1]) } };
}

test('separates the prospective clock from the historical period and links both candidate ledgers', async () => {
  const user = userEvent.setup();
  const cashStarts = sample();
  const forward = sampleForward();
  const report = { forward, cashStarts, earningsCheck: checks(cashStarts) };
  const open = vi.fn();
  const { rerender } = render(<CandidateValidation report={report} open={open} />);
  const table = screen.getByRole('table', { name: '盈价比权重与缺失敏感性' });
  expect(table).toHaveTextContent('+23.00%');
  expect(screen.getByText('0 / 18')).toBeInTheDocument();
  expect(screen.getByText(/2027-01-04 09:15 前/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '留出起点' }));
  expect(table).toHaveTextContent('+9.00%');
  expect(table).not.toHaveTextContent('+23.00%');
  expect(screen.getByText('尚无完整月')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'L1 加盈价比 →' }));
  expect(open).toHaveBeenCalledWith('EP_ONLY', 'holdout');
  report.earningsCheck.baseline = 'other';
  rerender(<CandidateValidation report={report} open={open} />);
  expect(screen.getByRole('alert')).toHaveTextContent('多起点账本不符');
  expect(screen.queryByRole('table', { name: '盈价比权重与缺失敏感性' })).not.toBeInTheDocument();
});

function preview(): Preflight {
  const dates = ['11-30', '12-01', '12-02', '12-03', '12-04', '12-07', '12-08', '12-09', '12-10', '12-11',
    '12-14', '12-15', '12-16', '12-17', '12-18', '12-21', '12-22', '12-23', '12-24', '12-25', '12-28'];
  const session = sampleForward().upcoming!;
  return {
    version: 'forward-preflight-v1', registration: 'valid', checkedAt: '2026-12-28T10:59:33.728790+08:00',
    first: '2026-10-08', day: session.day,
    quotes: { archived: 55, waiting: ['2026-12-28', '2026-12-29', '2026-12-30', session.day],
      missing: ['2026-10-09'], cached: ['2026-10-12'], invalid: [] },
    valuation: { day: session.day, cutoff: session.cutoff, state: 'WAIT_CLOSE', source: null, rows: 0, fetched: null },
    recent: dates.slice(0, 20).map((d, i) => ({
      day: '2026-' + d, cutoff: '2026-' + dates[i + 1] + 'T09:15:00+08:00', rows: 5224,
      state: i === 0 ? 'LATE' : 'ON_TIME', fetched: '2026-' + dates[i || 1] + 'T16:30:00+08:00',
    })),
  };
}

test('an import timing preview cannot count as a forward receipt or a completed month', async () => {
  const user = userEvent.setup();
  const data = sampleForward();
  data.preflight = preview();
  render(<ForwardEvidence data={data} />);
  const panel = screen.getByRole('region', { name: '下次留样输入检查' });
  expect(screen.getByText('0 / 18')).toBeInTheDocument();
  expect(panel).toHaveTextContent('55 / 61');
  expect(panel).toHaveTextContent('等待收盘');
  expect(panel).toHaveTextContent('缺少日包 2026-10-09');
  expect(panel).toHaveTextContent('待归档 2026-10-12');
  await user.click(within(panel).getByText(/最近 20 个已收盘交易日中 19 个按时入库/));
  const table = within(panel).getByRole('table');
  expect(within(table).getAllByRole('row')).toHaveLength(21);
  expect(within(table).getByRole('row', { name: /2026-11-30/ })).toHaveTextContent('超过期限');
});

test('a malformed input snapshot is isolated from the original forward view', () => {
  const data = sampleForward();
  const { rerender } = render(<ForwardEvidence data={data} />);
  for (const corrupt of [
    (p: Preflight) => { p.registration = 'other'; },
    (p: Preflight) => { p.quotes.archived = 61; },
    (p: Preflight) => { p.quotes.cached = p.quotes.missing; },
    (p: Preflight) => { p.recent[0].state = 'ON_TIME'; },
    (p: Preflight) => { p.recent[1].rows = 3499; },
    (p: Preflight) => { p.checkedAt = p.valuation.cutoff; },
    (p: Preflight) => { p.recent.pop(); },
    (p: Preflight) => { p.valuation.source = 'archive'; },
  ]) {
    const value = preview();
    corrupt(value);
    rerender(<ForwardEvidence data={{ ...data, preflight: value }} />);
    expect(screen.getByRole('alert')).toHaveTextContent('输入检查暂不可用');
    expect(screen.queryByLabelText('下次留样输入检查')).toBeNull();
    expect(screen.getByText('0 / 18')).toBeInTheDocument();
  }
  rerender(<ForwardEvidence data={{ ...data, preflightError: 'source' }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('前向登记与留样记录保留');
});

test('a missing pre-open score invalidates the whole path and cannot be displayed as verified', () => {
  const data = sampleForward();
  const row = sample().launches[0];
  data.missed = ['2026-12-31'];
  data.upcoming = null;
  data.latest = { start: '2027-01-04', through: '2027-01-29', months: 1, mode: 'REPLAY_ONLY',
    checks: [{ day: '2026-12-31', state: 'MISSING' }], accounts: row.accounts, references: row.references,
    firstReview: null, pending: false };
  const { rerender } = render(<ForwardEvidence data={data} />);
  expect(screen.getByText('仅历史回放')).toBeInTheDocument();
  expect(screen.getByText('0 / 18')).toBeInTheDocument();
  data.latest.mode = 'SCORES_VERIFIED';
  rerender(<ForwardEvidence data={data} />);
  expect(screen.getByRole('alert')).toHaveTextContent('暂停展示');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  data.latest.checks[0].state = 'MATCH';
  data.captured = 1;
  data.missed = [];
  rerender(<ForwardEvidence data={data} />);
  expect(screen.getByText('1 / 18')).toBeInTheDocument();
  expect(screen.getByText('事前评分已核验 · 成交为模拟')).toBeInTheDocument();
});

test('keeps a full-period candidate on the corresponding independent cash book', () => {
  render(<CashLaunches data={sample()} initial="EP_ONLY" initialKind="full" />);
  expect(screen.getByLabelText('多起点规则')).toHaveValue('EP_ONLY');
  expect(screen.getByText(/空仓启动/)).toHaveTextContent('2022-01-04 至 2026-12-25');
  expect(screen.getByRole('table', { name: '同一起点的压力对照' })).toHaveTextContent('+23.00%');
});
