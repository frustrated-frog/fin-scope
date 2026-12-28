import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import { readAlphaReport } from './alphaReportRead';
import { EarningsStudy } from './EarningsStudy';
import { earningsCsv, limitsCsv } from './earningsCsv';
import { validCalendar, type LimitCalendar } from './earningsLimitCalendar';
import { arms, limits, testPairs, variants, type Edition, type LimitStudy } from './earningsLimitReport';
import { validLimits } from './earningsLimitsValidation';
import {
  eras, gateList, modeList, peers, refs, rules, scenarios, tests, type EarningsReport, type Era,
} from './earningsReport';
import { validEarnings } from './earningsValidation';
import type { Ready } from './longHorizonReport';

vi.mock('./alphaReportRead', () => ({ readAlphaReport: vi.fn() }));
beforeEach(() => vi.mocked(readAlphaReport).mockReset());

const digest = '2'.repeat(64);
const map = <T,>(keys: readonly string[], make: (k: string) => T) => Object.fromEntries(keys.map(k => [k, make(k)]));

function period(era: Era) {
  const latest = era === 'latest';
  const signal = latest ? '2021-12-31' : '2019-03-29';
  const start = latest ? '2022-01-04' : '2019-04-01';
  const end = latest ? '2026-12-25' : '2021-12-31';
  const n = latest ? 59 : 33;
  const count = n - 11;
  function day(offset: number, d = 0) {
    return new Date(Date.UTC(latest ? 2022 : 2019, (latest ? 0 : 3) + offset, d)).toISOString().slice(0, 10);
  }
  const seat = {
    size: 20, common: 20, valued: 20, rising: 10, losses: 0, fast: 15, fallingFast: 1,
    peers: 20, meanPeer: .54, industries: 6, largest: 4,
  };
  const months = Array.from({ length: n + Number(latest) }, (_, i) => ({
    day: i ? day(i) : signal, start: i ? day(i, 1) : start, end: i === n ? end : day(i + 1),
    complete: i < n, dates: [day(i - 1), day(i - 4), day(i - 7)], vintage: day(i - 3), stale: false,
    count: 250, common: 150, matched: 210, peers: 150, valued: 240, flat: 5, overlap: 6,
    DUAL: { ...seat }, BALANCED: { ...seat }, nets: map([...rules, ...refs], () => 0),
  }));
  const windows = Array.from({ length: count }, (_, i) => ({
    start: months[i].start, end: months[i + 11].end, references: map(refs, () => 0),
  }));
  const prefixes = (latest ? [12, 24, 36, 48] : [9, 21]).map(i => ({
    through: months[i].day, paths: 50, signals: i, digest,
  }));
  const checks = { accounts: 50 * (count + 1), controls: 5 * (count + 1), fills: 500, priceChecks: 500, accountDays: 10000 };
  const zeros = () => Array(count).fill(0);
  return {
    signal, start, end, days: latest ? 1207 : 672, months, windows, prefixes, checks,
    references: map(refs, () => ({ net: 0, drawdown: -.1 })),
    full: map(rules, () => map(scenarios, () => ({
      net: 0, drawdown: -.1, fills: 10, pending: 0, basisGaps: 0, costRate: .03, exposure: .9,
    }))),
    paths: map(scenarios, () => map(modeList, () => map(rules, () => ({
      net: zeros(), drawdown: zeros(), flagged: zeros(),
    })))),
    annual: map(modeList, () => ({ count, losses: 0, wins: map(peers, () => 0), flagged: 0, low: 0, best: 0, goals: 0 })),
    risk: map(rules, () => ({ pending: 0, basisGaps: 0, rights: {}, endStale: 0, marks: [] })),
    relative: [['DUAL', 'BALANCED'], ['FRESH', 'DUAL']].map(([left, right]) => ({
      left, right, count: 0, cents: 0, gain: [], loss: [],
    })),
    gates: map(gateList, k => ['drawdown', 'coverage', 'clear'].includes(k)),
    tests: map(tests, () => ({ months: n, block: 3, iterations: 10000, mean: 0, lower: 0, upper: 0, p: null, adjusted: null })),
  };
}

function fixture() {
  return {
    version: 'earnings-summary-v1', plan: '11f33574', parent: 'd68009da5d15' + '3'.repeat(52), study: digest,
    ledger: digest, seats: digest, digest, primary: 'DUAL', advance: false, family: 22,
    parts: map(eras, k => period(k as Era)),
  } as unknown as EarningsReport;
}

const report = (data?: EarningsReport) => ({
  status: 'READY', digest: 'original', through: '2026-12-25', styleFunds: { digest: 'style' },
  earningsBreadth: data, earningsBreadthDeferred: !data,
}) as Ready;

function limitsFixture() {
  const data = fixture();
  function part(era: Era) {
    const p = data.parts[era];
    const count = p.windows.length;
    const n = 40 * (count + 1);
    const seats = { size: 20 * p.months.length, peak: 3, rising: 20 * p.months.length,
      largest: p.months.length * 3, missing: 0, months: p.months.length };
    const risk = { pending: 0, conflicts: 0, exchanges: 0, rights: 0, writeDowns: 0, longGaps: 0, endStale: 0, basisGaps: 0 };
    function board(edition: Edition) {
      const changed = edition === 'raw' ? { controls: n / 4 } :
        { changed: 78, unchanged: n - 78, conflicts: 52, deliveries: 30, losses: 20 };
      return {
        full: map(arms, () => map(scenarios, () => ({ ...p.full.DUAL.base }))),
        paths: map(scenarios, () => map(modeList, () => map(arms, () => ({
          net: Array(count).fill(0), drawdown: Array(count).fill(0), flagged: Array(count).fill(0),
        })))),
        checks: { accounts: n, fills: 1000, priceChecks: 1000, ...changed },
        seats: map(arms, () => ({ ...seats })), risk: map(arms, () => ({ ...risk })),
        annual: map(modeList, () => map(arms, () => ({ ...p.annual.cash }))),
        interaction: { DUAL: 0, BALANCED: 0 },
        details: edition === 'raw' ? [] : limits.slice(2).flatMap(({ main }) => scenarios.map(c => ({
          rule: main, case: c, surrendered: 1300, issued: edition === 'whole' ? 568 : 569,
          writtenDown: true, carriedCents: 1697800, sales: [],
        }))),
      };
    }
    return {
      tests: testPairs.map(([left, right]) => ({ ...p.tests.BALANCED, left, right })),
      prefixes: p.prefixes.map(row => ({ ...row, paths: 40 })),
      boards: map(variants(era), k => board(k as Edition)),
    };
  }
  const study = { version: 'matched-limits-summary-v1', plan: '9b46e61c', review: '691166d1',
    parent: data.digest, revision: digest, digest, replay: digest, family: 40, advance: false,
    parts: map(eras, k => part(k as Era)) } as unknown as LimitStudy;
  return Object.assign(data, { limitsStudy: study });
}

test('yearly controls keep the same scenario and rule, use both starting modes and reset the end date', async () => {
  const user = userEvent.setup();
  const data = fixture();
  const part = data.parts.latest;
  part.paths.smaller.cash.ACCEL.net[47] = .26;
  part.paths.smaller.carry.ACCEL.net[47] = .27;
  render(<EarningsStudy report={report(data)} />);
  await user.click(screen.getByRole('button', { name: '只加个股加速' }));
  await user.selectOptions(screen.getByLabelText('盈利交易情景'), 'smaller');
  const details = () => within(screen.getByRole('table', { name: '所选年度明细' }));
  expect(details().getByText('+26.00%')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '连续持有' }));
  expect(details().getByText('+27.00%')).toBeInTheDocument();
  const bars = within(screen.getByRole('group', { name: '按结束月选择年度收益差' })).getAllByRole('button');
  bars[47].focus();
  await user.keyboard('{ArrowLeft}');
  expect(bars[46]).toHaveFocus();
  await user.click(screen.getByRole('button', { name: '2019–2021' }));
  expect(screen.getByLabelText('完整年度窗口')).toHaveValue('21');
  expect(screen.getByLabelText('盈利交易情景')).toHaveValue('smaller');
  expect(screen.getByLabelText('盈利研究规则')).toHaveValue('ACCEL');
  expect(readAlphaReport).not.toHaveBeenCalled();
});

test('selecting a month shows its own earlier inputs and excludes the stub from the paired test', async () => {
  const user = userEvent.setup();
  render(<EarningsStudy report={report(fixture())} />);
  await user.click(screen.getByRole('button', { name: '月度选股' }));
  expect(screen.getByText(/未满月 · 仅计全期/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('查看选股月份'), '0');
  expect(screen.getByText('2021-12-31 收盘选股')).toBeInTheDocument();
  expect(screen.getByText('2021-11-30 / 2021-08-31 / 2021-05-31')).toBeInTheDocument();
  const cursor = screen.getByRole('slider', { name: '查看历史时点收益' });
  expect(cursor).toHaveValue('1');
  fireEvent.change(cursor, { target: { value: '2' } });
  expect(screen.getByLabelText('查看选股月份')).toHaveValue('1');
  expect(screen.getByText('2022-01-31 收盘选股')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('盈利研究规则'), 'BALANCED');
  expect(screen.getByText('单月较主组 / 百分点')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '检验与归因' }));
  expect(screen.getByText(/59 个完整月/)).toBeInTheDocument();
  expect(within(screen.getByRole('table', { name: '主组十二项条件' })).getAllByRole('row')).toHaveLength(13);
  expect(screen.getAllByText('退化')).toHaveLength(22);
});

test('online lookup refuses late or mismatched results and accepts the current anchor', async () => {
  const response = {
    status: 'READY', through: '2026-12-25', baseline: 'original', styles: 'style', earningsBreadth: fixture(),
  };
  vi.mocked(readAlphaReport).mockResolvedValueOnce({ ...response, styles: 'other' }).mockResolvedValueOnce(response);
  const view = render(<EarningsStudy report={report()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('版本不符');
  const signal = vi.mocked(readAlphaReport).mock.calls[0][1];
  view.rerender(<EarningsStudy report={report()} />);
  expect(signal.aborted).toBe(true);
  expect(await screen.findByRole('table', { name: '十组规则全期收益' })).toBeVisible();
  expect(readAlphaReport).toHaveBeenCalledWith({ mode: 'longHorizonEarnings' }, expect.any(AbortSignal));
});

test('mismatched coverage, future data, probability and window drift fail closed', () => {
  const data = fixture();
  const check = () => validEarnings(data, '2026-12-25');
  expect(check()).toBe(true);
  expect(validEarnings(data, '2026-12-24')).toBe(false);
  const late = data.parts.latest;
  late.months[0].stale = true;
  expect(check()).toBe(false);
  late.months[0].stale = false;
  late.tests.PURE.p = .001;
  late.tests.PURE.adjusted = .001;
  expect(check()).toBe(false);
  late.tests.PURE.adjusted = .022;
  expect(check()).toBe(true);
  late.paths.base.carry.FRESH.net[10] = .1;
  expect(check()).toBe(false);
  late.paths.base.carry.FRESH.net[10] = 0;
  late.gates.significant = true;
  expect(check()).toBe(false);
  late.gates.significant = false;
  late.months[9].dates[0] = late.months[9].day;
  expect(check()).toBe(false);
  render(<EarningsStudy report={report(data)} />);
  expect(screen.getByRole('alert')).toHaveTextContent('暂停显示');
});

test('export covers seven thousand windows with precise baseline and raw flags', () => {
  const data = fixture();
  data.parts.middle.paths.base.cash.DUAL.net[0] = .5;
  data.parts.middle.paths.base.cash.DUAL.flagged[0] = 1;
  const csv = earningsCsv(data);
  expect(csv.startsWith('\ufeff')).toBe(true);
  const rows = csv.trimEnd().split('\r\n');
  expect(rows).toHaveLength(7001);
  expect(rows[1]).toContain('50.0000000000,是,');
  expect(rows[1]).toContain(',是,否,222222222222');
  expect(rows[7000]).toContain('连续持有,100 万 · 标准,主组再加成交,PLUS');
});

test('matched restrictions keep annual selection linked across books, show both references and isolate dates', async () => {
  const data = limitsFixture();
  const versions = data.limitsStudy.parts.latest.boards;
  versions.whole!.paths.delay.cash.D_BOTH.net[47] = .12;
  versions.whole!.paths.delay.cash.B_BOTH.net[47] = .05;
  versions.whole!.paths.delay.carry.D_BOTH.net[47] = .07;
  versions.extra!.paths.delay.carry.D_BOTH.net[47] = .071;
  const user = userEvent.setup();
  render(<EarningsStudy report={report(data)} />);
  await user.click(screen.getByRole('button', { name: '限制对照' }));
  expect(screen.getByText(/换入中金公司 568 股/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('盈利交易情景'), 'delay');
  expect(screen.getByText('+12.00 个百分点')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('限制年度比较基准'), 'matched');
  expect(screen.getByText('+7.00 个百分点')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '连续持有' }));
  await user.click(screen.getByRole('button', { name: '公告修订 · 余数进一' }));
  expect(screen.getByText('+7.10 个百分点')).toBeInTheDocument();
  expect(screen.getByText(/换入中金公司 569 股/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '行业上限' }));
  expect(screen.getByText('0.00 个百分点')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '2019–2021' }));
  expect(screen.queryByLabelText('限制对照记账口径')).not.toBeInTheDocument();
  expect(screen.getByLabelText('限制对照年度')).toHaveValue('21');
  expect(screen.getByLabelText('盈利交易情景')).toHaveValue('delay');
});

test('a damaged appendix is kept out of the view while the primary remains available', async () => {
  const data = limitsFixture();
  data.limitsStudy.parts.latest.boards.whole!.details[0].issued = 569;
  const user = userEvent.setup();
  render(<EarningsStudy report={report(data)} />);
  await user.click(screen.getByRole('button', { name: '限制对照' }));
  expect(screen.getByRole('alert')).toHaveTextContent('限制对照的账本');
  await user.click(screen.getByRole('button', { name: '收益与回撤' }));
  expect(screen.getByLabelText('十组规则全期收益')).toBeInTheDocument();
});

test('all 40 slots are checked, original controls and paired annual summaries cannot drift', () => {
  const data = limitsFixture();
  const item = data.limitsStudy;
  const row = item.parts.middle.tests[1];
  row.p = .001;
  row.adjusted = .04;
  expect(validLimits(data, item)).toBe(true);
  row.adjusted = .018;
  expect(validLimits(data, item)).toBe(false);
  row.adjusted = .04;
  item.parts.middle.boards.raw.paths.base.cash.D_RISE.net[1] = .15;
  expect(validLimits(data, item)).toBe(false);
  item.parts.middle.boards.raw.paths.base.cash.D_RISE.net[1] = 0;
  item.parts.latest.boards.whole!.full.BALANCED.friction.net = .001;
  expect(validLimits(data, item)).toBe(false);
});

test('export covers both historical periods and all notice variants with both reference spreads', () => {
  const data = limitsFixture();
  const last = data.limitsStudy.parts.latest.boards.extra!.paths.larger.carry;
  last.D_BOTH.net[47] = .51;
  last.B_BOTH.net[47] = .14;
  const rows = limitsCsv(data, data.limitsStudy).trimEnd().split('\r\n');
  expect(rows).toHaveLength(6641);
  expect(rows[1]).toContain('原始账本,现金重启,25 万 · 标准,不加限制');
  expect(rows[6640]).toContain('余数进一,连续持有,100 万 · 标准,两项同时,D_BOTH,B_BOTH');
  expect(rows[6640]).toContain('37.0000000000,51.0000000000,51.0000000000,是,');
});

function calendarFixture() {
  const data = limitsFixture();
  const study = data.limitsStudy;
  const pairs = limits.flatMap(({ main, base }) => [main + '-' + base, main + '-BALANCED']);
  function years(era: Era) {
    const p = data.parts[era];
    const labels = [...new Set(p.months.map(m => m.end.slice(0, 4)))];
    return labels.map((label, i) => {
      const months = p.months.filter(m => m.end.startsWith(label));
      return {
        start: months[0].start, end: months[months.length - 1].end, days: i ? 220 : p.days - (labels.length - 1) * 220,
        cases: map(scenarios, () => ({ cents: map(arms, () => 0), pairs: map(pairs, () => ({
          count: 0, positive: 0, negative: 0, gains: [], losses: [],
        })) })),
      };
    });
  }
  const calendar = { version: 'matched-limits-calendar-v1', digest, parent: study.digest,
    parts: map(eras, k => map(variants(k as Era), () => years(k as Era))) } as unknown as LimitCalendar;
  const board = study.parts.latest.boards.whole!;
  board.full.D_BOTH.base.net = .0005;
  board.interaction.DUAL = .0005;
  const book = calendar.parts.latest.whole![4].cases.base;
  book.cents.D_BOTH = 12500;
  for (const key of ['BALANCED', 'B_BOTH']) {
    book.pairs['D_BOTH-' + key] = { count: 1, positive: 12500, negative: 0,
      gains: [['600000', 10000, -2500]], losses: [] };
  }
  study.calendar = calendar;
  return { data, study, calendar };
}

test('the end year, peer, stock attribution and original balances share a selection', async () => {
  const { data, study, calendar } = calendarFixture();
  expect(validCalendar(data, study, calendar)).toBe(true);
  const user = userEvent.setup();
  render(<EarningsStudy report={report(data)} />);
  await user.click(screen.getByRole('button', { name: '限制对照' }));
  const table = within(screen.getByRole('table', { name: '自然年逐股贡献明细' }));
  expect(table.getByText('600000')).toBeInTheDocument();
  expect(table.getByText('+125.00')).toBeInTheDocument();
  expect(table.getByText('-25.00')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '2024' }));
  expect(screen.getByLabelText('限制对照年度')).toHaveValue('24');
  expect(screen.getByText('当年逐股损益没有差异。')).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('限制对照年度'), '47');
  expect(screen.getByRole('button', { name: '2026*' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(screen.getByRole('button', { name: '同条件原组' }));
  expect(screen.getByLabelText('限制年度比较基准')).toHaveValue('matched');
});

test('a mismatched calendar is isolated without hiding the earlier evidence', () => {
  const { data, study, calendar } = calendarFixture();
  const book = calendar.parts.latest.whole![4].cases.base;
  book.pairs['D_BOTH-BALANCED'].positive += 1;
  expect(validCalendar(data, study, calendar)).toBe(false);
  expect(validLimits(data, study)).toBe(true);
  book.pairs['D_BOTH-BALANCED'].positive -= 1;
  book.cents.D_BOTH -= 1;
  expect(validCalendar(data, study, calendar)).toBe(false);
});
