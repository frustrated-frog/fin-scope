import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { LongHorizon } from './LongHorizon';

function sample() {
  const dates = ['2023-12-29', '2024-01-02', '2025-01-02', '2025-01-03'];
  const index = [100, 90, 98, 99];
  const passive = [200, 180, 185, 189];
  function interval(offset: number, until: number) {
    return { start: dates[offset + 1], end: dates[until], offset, until, days: until - offset,
      benchmark: index[until] / index[offset] - 1, passive: passive[until] / passive[offset] - 1 };
  }
  const periods = { full: interval(0, 3), validation: interval(0, 1), holdout: interval(1, 3),
    '2024': interval(0, 1), '2025': interval(1, 3) };
  function rule(key: string, name: string, equity: number[]) {
    const windows = Object.fromEntries(Object.entries(periods).map(([id, p]) => {
      const outcome = { net: equity[p.until] / equity[p.offset] - 1, exposure: .8, costRate: .01, drawdown: -.15, fills: 9 };
      return [id, { ...outcome, opening: equity[p.offset], closing: equity[p.until], turnover: 8.33, fees: 1, slippage: 2,
        counts: { requested: 10, partial: 0, rejected: 1, LIMIT: 1, actions: 1, unresolved: 0, stale: 0, writeDowns: 0 },
        maxWeight: .06, averageHoldings: 17.5, leaders: [{ code: '600010', contribution: .05, pnl: 12 }],
        laggards: [], issues: [], receivable: 0, stress: { delay: { ...outcome, capital: 100 } } }];
    }));
    return { key, name, equity, windows, rolling: {}, test: null, status: { state: 'CONTROL', reasons: [] } };
  }
  const summary = { count: 2, losses: 1, idle: 1, lossesWithoutFees: 1, intervals: 1, belowIndex: 1, pending: 1, short: 2 };
  const point = { start: '2026-01-01', end: '2026-01-13', days: 9, capital: 10000, benchmark: .12,
    net: -.04, feeRate: .005, fills: 5, pending: true, drawdown: -.11 };
  return { status: 'READY', through: dates[3], createdAt: '2025-01-04T10:00', digest: '123', proof: '456',
    study: { dates, index, passive, capital: 100, periods, coverage: { last: dates[3] },
      strategies: [rule('L1', '低下行与少跳涨', [100, 80, 100, 105]), rule('L2', '缩量回落', [100, 95, 99, 103])] },
    archive: { summary: { development: summary, holdout: summary }, rows: [
      { name: '旧研究甲', job: 101, family: 'ONE', holdout: point, development: point },
      { name: '旧研究乙', job: 102, family: 'TWO', holdout: { ...point, fills: 0, net: 0 }, development: point },
    ], jobLimit: 200, skipped: 0 } };
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

test('one read shares rule, prior wealth and dates between year matrix, chart and cost review', async () => {
  const mock = vi.fn(async () => apiResponse(sample()));
  vi.stubGlobal('fetch', mock);
  const user = userEvent.setup();
  render(<LongHorizon />);
  const chart = await screen.findByRole('slider');
  expect(chart.getAttribute('aria-valuetext')).toContain('低下行与少跳涨 +31.25%，510300 含分配近似 +5.00%，沪深 300 +10.00%');
  await user.click(screen.getByRole('button', { name: '缩量回落 2024 年 -5.0%' }));
  expect(screen.getByRole('slider').getAttribute('aria-valuetext')).toContain('缩量回落 -5.00%');
  expect(screen.getByRole('button', { name: '2024' })).toHaveAttribute('aria-pressed', 'true');
  await user.click(screen.getByRole('button', { name: '超沪深 300' }));
  expect(screen.getByRole('button', { name: '缩量回落 2024 年 +5.0' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '查看成本与成交 →' }));
  expect(screen.getByText('缩量回落 · 成交与压力测试')).toBeInTheDocument();
  expect(screen.getByText(/开盘涨跌停 1 笔/)).toBeInTheDocument();
  expect(screen.getByText('晚一日成交')).toBeInTheDocument();
  expect(location.search).toContain('horizonPeriod=2024');
  expect(location.search).toContain('horizonRule=L2');
  expect(mock).toHaveBeenCalledTimes(1);
});

test('shows idle and loss records independently when the new archive is pending', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...sample(), status: 'NOT_RUN', study: undefined })));
  render(<LongHorizon />);
  expect(await screen.findByText(/完整回放尚未封存/)).toBeInTheDocument();
  const table = screen.getByRole('table', { name: '原研究收益明细' });
  await userEvent.click(screen.getByRole('button', { name: '未成交' }));
  expect(within(table).queryByText(/旧研究甲/)).not.toBeInTheDocument();
  expect(within(table).getByText(/旧研究乙/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '净亏损' }));
  expect(within(table).getByText(/旧研究甲/)).toBeInTheDocument();
  expect(within(table).queryByText(/旧研究乙/)).not.toBeInTheDocument();
  expect(screen.queryByRole('slider')).not.toBeInTheDocument();
});

test('does not show inconsistent net returns, and reloads a verified replacement', async () => {
  const broken = sample();
  broken.study.strategies[0].equity[3] = 10;
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(apiResponse(broken)).mockResolvedValueOnce(apiResponse(sample())));
  window.history.replaceState(null, '', '?horizonRule=L2&horizonPeriod=2024');
  render(<LongHorizon />);
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
  await userEvent.click(screen.getByRole('button', { name: '重新读取' }));
  expect((await screen.findByRole('slider')).getAttribute('aria-valuetext')).toContain('缩量回落 -5.00%');
});

function withStyles() {
  const report = sample();
  const curves = { '510880': [100, 100, 102, 110], '512890': [100, 110, 112, 132] };
  const periods = Object.fromEntries(Object.entries(report.study.periods).map(([key, period]) => {
    const funds = Object.fromEntries(Object.entries(curves).map(([code, path]) => {
      const net = path[period.until] / path[period.offset] - 1;
      const comparisons = Object.fromEntries(report.study.strategies.map(s => [s.key, {
        gap: s.windows[key].net - net, correlation: .81, months: 12, wins: 7, average: .004,
      }]));
      return [code, { net, comparisons, drawdown: -.12 }];
    }));
    return [key, { funds, completeThrough: period.end }];
  }));
  return { ...report, styleFunds: { originalDigest: report.digest, digest: 'xyz', periods, curves,
    funds: { '510880': '上证红利', '512890': '中证红利低波动' } } };
}

test('style comparison keeps the same dates, original strategy, and two reference series', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(withStyles())));
  const user = userEvent.setup();
  render(<LongHorizon />);
  await screen.findByRole('slider');
  await user.click(screen.getByRole('button', { name: '风格对照' }));
  expect(screen.getByRole('slider').getAttribute('aria-valuetext')).toContain('510880 红利 +10.00%，512890 红利低波 +20.00%');
  expect(screen.getByRole('table', { name: '风格对照的完整月统计' })).toHaveTextContent('7 / 12');
  await user.click(screen.getByRole('button', { name: '缩量回落' }));
  await user.click(screen.getByRole('button', { name: '2024' }));
  expect(screen.getByRole('slider').getAttribute('aria-valuetext')).toContain('缩量回落 -5.00%');
  await user.click(screen.getByRole('button', { name: '策略对照' }));
  expect(screen.getByRole('combobox')).toHaveValue('L2');
});

test('rejects mismatched fund prices in the style report', async () => {
  const data = withStyles();
  data.styleFunds.curves['510880'][3] -= 10;
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(data)));
  render(<LongHorizon />);
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
});

function reviewed() {
  const report = sample();
  const l4 = { ...report.study.strategies[0], key: 'L4', name: '盈价与盈利能力' };
  report.study.strategies.push(l4);
  const strategies = Object.fromEntries(report.study.strategies.map(rule => [rule.key, {
    windows: Object.fromEntries(Object.entries(rule.windows).map(([id, row]) =>
      [id, { ...row, net: row.net + .01, delta: .01, pending: 0, basisGaps: 0 }])),
    dependence: { completeThrough: '2025-01-02', completeNet: rule.windows.holdout.net, completePassive: .07,
      partialDays: 0, partialNet: 0, partialPassive: 0, leaderCount: 1, withoutLeaders: rule.windows.holdout.net - .05,
      trackingError: .19, up: { days: 1, strategy: .12, passive: .03 }, down: { days: 1, strategy: 0, passive: -.02 } },
  }]));
  return { ...report, supplement: {
    digest: 'abc', originalDigest: '123', strategies, notices: [{ code: '600007', name: '中国国贸', ex: '2024-06-24',
      original: .80, cash: 1.30, url: 'https://static.cninfo.com.cn/finalpage/2024-06-18/1220377252.PDF' }],
    challenge: { coverage: { '2024': { eligible: 100, missing: 7, missingSelected: 0 } },
      variants: Object.fromEntries(['EP_ONLY', 'ROE_PROXY_ONLY', 'MISSING_LOW', 'MISSING_HIGH'].map(key =>
        [key, { windows: strategies.L4.windows }])) },
  } };
}

test('keeps the original holdout in sight while switching the notice and component audit to a different year', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(reviewed())));
  const user = userEvent.setup();
  render(<LongHorizon />);
  await screen.findByRole('slider');
  await user.click(screen.getByRole('button', { name: '收益来源与复核' }));
  const comparison = screen.getByRole('table', { name: '原值与公告校准值' });
  expect(comparison).toHaveTextContent('+31.25%');
  expect(comparison).toHaveTextContent('+32.25%');
  await user.click(screen.getByRole('button', { name: '2024' }));
  expect(comparison).toHaveTextContent('-19.00%');
  expect(screen.getByRole('table', { name: '完整月份与尾段拆分' })).toHaveTextContent('+31.25%');
  expect(screen.getByText(/100 个合格股月/)).toHaveTextContent('7 个缺整行估值');
  expect(screen.getByRole('link', { name: /中国国贸/ })).toHaveAttribute('rel', 'noreferrer');
});

test('rejects a supplemental report bound to a different original', async () => {
  const data = reviewed();
  data.supplement.originalDigest = 'different';
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(data)));
  render(<LongHorizon />);
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
});

test('unresolved and duplicate paths stay in the archive and cannot increase confirmed wins', async () => {
  const data = sample();
  const point = { ...data.archive.rows[0].holdout, distinct: true, pending: false, days: 21, net: -.1 };
  const entries = [{ ...point }, { ...point, distinct: false, sameAs: 91 }, { ...point, net: .14, days: 20 },
    { ...point, distinct: false, targets: 0, fills: 0, net: 0 }];
  const summary = { ...data.archive.summary.holdout, count: 4, distinct: {
    count: 2, wins: 1, longer: 1, longerWins: 0, noTargets: 1,
  } };
  const archive = { ...data.archive, summary: { holdout: summary, development: summary },
    rows: entries.map((holdout, i) => ({ job: 91 - i, name: '路径' + i, family: 'ONE', development: holdout, holdout })) };
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ status: 'NOT_RUN', archive, through: data.through })));
  render(<LongHorizon />);
  const table = await screen.findByRole('table', { name: '原研究收益明细' });
  expect(within(table).getByText('同 #91')).toBeInTheDocument();
  expect(within(table).getByText('无交易目标')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '去重后超 20 日' }));
  expect(within(table).getAllByRole('row')).toHaveLength(2);
  expect(within(table).getByText(/路径0/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '去重后盈利且跑赢' }));
  expect(within(table).getAllByRole('row')).toHaveLength(2);
  expect(within(table).getByText(/路径2/)).toBeInTheDocument();
});

test('overview requests no job archive and method pages require the selected section', async () => {
  const pages: string[] = [];
  const mock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    const { horizonSection } = JSON.parse(init!.body as string);
    pages.push(horizonSection);
    const data = sample();
    return apiResponse({ ...data, archive: horizonSection === 'archive' ? data.archive : undefined,
      horizonSection: horizonSection === 'quality' ? 'earlier' : horizonSection });
  });
  vi.stubGlobal('fetch', mock);
  const user = userEvent.setup();
  render(<LongHorizon />);
  await screen.findByRole('slider');
  await user.click(screen.getByRole('button', { name: '原研究复盘' }));
  expect(await screen.findByRole('table', { name: '原研究收益明细' })).toHaveTextContent('旧研究甲');
  await user.click(screen.getByRole('button', { name: '质量成长' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
  expect(screen.queryByRole('table', { name: '原研究收益明细' })).toBeNull();
  await user.click(screen.getByRole('button', { name: '策略对照' }));
  await screen.findByRole('slider');
  expect(pages).toEqual(['overview', 'archive', 'quality', 'overview']);
});

test('an archive page never treats missing results as an empty list', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...sample(), horizonSection: 'archive', archive: undefined })));
  render(<LongHorizon initialView="archive" />);
  expect(await screen.findByRole('alert')).toHaveTextContent('不一致');
});
