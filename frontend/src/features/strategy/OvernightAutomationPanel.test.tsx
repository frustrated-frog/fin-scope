import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { OvernightAutomationPanel } from './OvernightAutomationPanel';
import type { OvernightAutomationState } from './overnightTypes';

const state: OvernightAutomationState = {
  enabled: true, candidateLimit: 6, serverTime: '2026-09-21T14:31:00', calendarAvailable: true, tradingDay: true,
  nextTailAt: '2026-09-21T14:45:00', ledgerFresh: true, positionCount: 1, holdingStatus: 'WAITING_CLOSE',
  heartbeat: { lastTickAt: '2026-09-21T14:30:50' }, jobs: [{ key: 'tail', signalDate: '2026-09-21',
    cutoff: '14:30', mode: 'TAIL_ENTRY', phase: 'PREDICT', status: 'COMPLETED', startedAt: '2026-09-21T14:30:00', attempts: 1,
    candidates: [{ instrumentCode: '605058.SH', instrumentName: '澳弘电子', changePct: 5.2, volumeRatio: 2 }],
    results: [{ instrumentCode: '605058.SH', status: 'INSUFFICIENT_DATA', warnings: ['有效样本仅 26 例'] }] }],
};

test('presents automatically discovered results without requiring a code or action', async () => {
  const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => apiResponse(state));
  vi.stubGlobal('fetch', fetcher);
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText('澳弘电子')).toBeVisible();
  expect(screen.getByText('样本积累中')).toBeVisible();
  expect(screen.getByText('自动研究已开启')).toBeVisible();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByText('50.0%')).not.toBeInTheDocument();
  expect(screen.queryByText(/有效样本仅/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('澳弘电子'));
  expect(screen.getByText(/有效样本仅/)).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls[0][0]).toBe('/api/quant/overnight/automation?summary=true');
  expect(fetcher.mock.calls[0][1]?.method).toBeUndefined();
});

test('loads performance separately from minute coverage and preserves it if diagnostics time out', async () => {
  const url = '/api/quant/overnight/automation';
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (input === url + '?summary=true') {
      return apiResponse(state);
    }
    if (input === url + '?performance=true&includePool=false') {
      return apiResponse({ jobs: [], history: { quantFactorComparison: { poolAuditError: 'ValueError' } } });
    }
    return new Response('', { status: 504 });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} view="performance" />);
  await userEvent.click(await screen.findByRole('button', { name: '候选池漏选' }));
  expect(fetcher.mock.calls.map(([input]) => input)).not.toContain(url);
  expect(fetcher.mock.calls.map(([input]) => input)).not.toContain(url + '?performance=true');
  await userEvent.click(screen.getByRole('button', { name: '模型研究 ↗' }));
  expect(await screen.findByText(/HTTP 504/)).toBeVisible();
  expect(fetcher.mock.calls.map(([input]) => input)).toContain(url);
  await userEvent.click(screen.getByRole('button', { name: '关闭详情' }));
  expect(screen.getByText(/候选池统计读取失败/)).toBeVisible();
  expect(screen.queryByText(/HTTP 504/)).toBeNull();
});

test('keeps frozen candidates visible when model diagnostics time out', async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith('?summary=true')) {
      return apiResponse(state);
    }
    return new Response('', { status: 504 });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText('澳弘电子')).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByRole('button', { name: '模型研究 ↗' }));
  expect(await screen.findByText(/HTTP 504/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '关闭详情' }));
  expect(screen.getByText('澳弘电子')).toBeVisible();
  expect(screen.getByText('自动研究已开启')).toBeVisible();
});

test('distinguishes a stale ledger from a genuinely empty account and keeps old jobs dated', async () => {
  let current = { ...state, ledgerFresh: false, holdingStatus: 'WAITING_LEDGER', jobs: [] };
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(current)));
  const view = render(<OvernightAutomationPanel mode="AFTER_CLOSE_HOLDING" records={[]} renderReport={() => null} />);
  expect(await screen.findByText(/账本尚未同步或已过期/)).toBeVisible();
  expect(screen.queryByText(/账本当前没有未平仓股票/)).not.toBeInTheDocument();
  view.unmount();
  current = { ...current, ledgerFresh: true, positionCount: 0, holdingStatus: 'EMPTY' };
  render(<OvernightAutomationPanel mode="AFTER_CLOSE_HOLDING" records={[]} renderReport={() => null} />);
  expect(await screen.findByText(/账本当前没有未平仓股票/)).toBeVisible();
});

test('exposes missed windows and unknown calendars without claiming successful predictions', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, calendarAvailable: false, jobs: [{ ...state.jobs[0],
    status: 'MISSED', reason: '决策前没有有效候选快照', candidates: [], results: [] }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText(/交易日历未覆盖下一窗口/)).toBeVisible();
  expect(screen.getByText('错过窗口')).toBeVisible();
  expect(screen.getByText('14:30 · 决策前没有有效候选快照')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '运行状态 ↗' }));
  expect(screen.getAllByText('错过窗口').length).toBeGreaterThan(0);
  expect(screen.getByText('决策前没有有效候选快照')).toBeVisible();
});

test('refreshes automatically and cleans up polling when leaving the page', async () => {
  const fetcher = vi.fn(async () => apiResponse(state));
  vi.stubGlobal('fetch', fetcher);
  vi.useFakeTimers();
  try {
    const view = render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(fetcher).toHaveBeenCalledTimes(2);
    view.unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(fetcher).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

test('does not claim healthy background execution without a worker heartbeat', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, heartbeat: undefined })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  await waitFor(() => expect(screen.getByText('等待自动任务恢复')).toBeVisible());
  expect(screen.getByText('澳弘电子')).toBeVisible();
  expect(screen.queryByText('后台运行')).not.toBeInTheDocument();
});

test('shows historical coverage separately from predictive accuracy and exposes backfill failures', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, history: { desiredDays: 140,
    coverage: [{ instrumentCode: '605058.SH', completeDays: 181, barCount: 8688, firstDate: '2026-01-05', lastDate: '2026-09-30' }],
    jobs: [{ key: 'history', instrumentCode: '600000.SH', status: 'FAILED', reason: '历史源价格冲突，未合并' }],
  } })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  await screen.findByText('澳弘电子');
  await userEvent.click(screen.getByRole('button', { name: '模型研究 ↗' }));
  expect(await screen.findByText('1 只已覆盖 140 个完整交易日')).toBeVisible();
  expect(screen.getByText('历史源价格冲突，未合并')).not.toBeVisible();
  await userEvent.click(screen.getByText('历史样本自动补齐'));
  expect(screen.getByText('181 个完整交易日')).toBeVisible();
  expect(screen.getByText('历史源价格冲突，未合并')).toBeVisible();
  expect(screen.getByText(/历史补数不计作前瞻预测成绩/)).toBeVisible();
});


test('labels retrospective recovery separately from timely forecasts', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0],
    key: '2026-09-21|RECOVERY|14:30', status: 'PARTIAL' }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText(/含人工事后补跑/)).toBeVisible();
  expect(screen.getByText('605058.SH · 14:30 · 事后补跑')).toBeVisible();
});

test('shows decision-price probability but never presents a prior or old target as a new model forecast', async () => {
  const records = [
    { id: 'new', closeDirection: { target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', selectedModel: 'SHAPE_TREE', upProbability: .63 } },
    { id: 'prior', closeDirection: { target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', selectedModel: 'PRIOR', upProbability: .72 } },
    { id: 'old', closeDirection: { target: 'NEXT_SESSION_CLOSE_VS_SIGNAL_CLOSE', selectedModel: 'SHAPE_TREE', upProbability: .81 } },
  ].map((report, index) => ({ ...report, instrumentCode: `60000${index}.SH`, dataThrough: '2026-09-21T14:30:00' }));
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0],
    results: records.map(report => ({ instrumentCode: report.instrumentCode, reportId: report.id, status: 'WATCH' })) }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={records as import('./overnightTypes').OvernightReport[]} renderReport={() => null} />);
  expect(await screen.findByText('63.0%')).toBeVisible();
  expect(screen.getByText('偏涨')).toBeVisible();
  expect(screen.getByText('尚未发现模型优势')).toBeVisible();
  expect(screen.getByText('旧版口径 · 查看详情')).toBeVisible();
  expect(screen.queryByText('72.0%')).not.toBeInTheDocument();
  expect(screen.queryByText('81.0%')).not.toBeInTheDocument();
  expect(screen.queryByText(/净收益/)).not.toBeInTheDocument();
});

test('shows the latest decision window and lets earlier forecasts be inspected separately', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [state.jobs[0],
    { ...state.jobs[0], key: 'late', cutoff: '14:45' }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText('605058.SH · 14:45')).toBeVisible();
  expect(screen.queryByText('605058.SH · 14:30')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '14:30' }));
  expect(screen.getByText('605058.SH · 14:30')).toBeVisible();
  expect(screen.queryByText('605058.SH · 14:45')).not.toBeInTheDocument();
});

test('ranks the wider pool by frozen direction and keeps extra candidates accessible', async () => {
  const results = Array.from({ length: 8 }, (_, i) => ({ instrumentCode: `60000${i}.SH`,
    reportId: `forecast-${i}`, status: 'WATCH', evidenceKind: 'FORWARD', direction: {
      target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', selectedModel: i === 7 ? 'PRIOR' : 'SHAPE_TREE',
      upProbability: i === 7 ? .99 : .51 + i * .05, validated: false,
    } }));
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0],
    candidates: [], displayLimit: 3, results }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByText('81.0%')).toBeVisible();
  const candidates = document.querySelectorAll('.overnight-candidate');
  expect(candidates).toHaveLength(3);
  expect(candidates[0]).toHaveTextContent('600006.SH');
  expect(candidates[1]).toHaveTextContent('600005.SH');
  expect(screen.queryByText('99.0%')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '查看其余 5 只' }));
  expect(document.querySelectorAll('.overnight-candidate')).toHaveLength(8);
  expect(screen.getByText('尚未发现模型优势')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收起更多候选' }));
  expect(document.querySelectorAll('.overnight-candidate')).toHaveLength(3);
});

test('an available full archive takes precedence over the compact job snapshot', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0], results: [{
    instrumentCode: '605058.SH', reportId: 'fresh', status: 'WATCH', direction: {
      target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', selectedModel: 'SHAPE_TREE', upProbability: .99,
    } }] }] })));
  const records = [{ id: 'fresh', closeDirection: { target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE',
    selectedModel: 'SHAPE_TREE', upProbability: .57 } }];
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={records as import('./overnightTypes').OvernightReport[]} renderReport={() => null} />);
  expect(await screen.findByText('57.0%')).toBeVisible();
  expect(screen.queryByText('99.0%')).not.toBeInTheDocument();
});

test('switches to quant reranking without changing the forecast and opens the original stock report', async () => {
  const codes = ['600001.SH', '600002.SH'];
  const factors = { values: { relative_momentum_20: -.1, volatility_20: .08, amount_ratio_20: .7 },
    percentiles: { relative_momentum_20: .15, volatility_20: .15, amount_ratio_20: .15 } };
  const rows = codes.map((code, i) => ({ code, name: ['股票甲', '股票乙'][i],
    probability: .61, baseRank: i + 1, quantRank: 2 - i, score: [.57, .75][i],
    factorScore: i === 0 ? .15 : null, factors: i === 0 ? factors : null }));
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0],
    candidates: rows.map(r => ({ instrumentCode: r.code, instrumentName: r.name })),
    results: rows.map(r => ({ instrumentCode: r.code, status: 'WATCH', evidenceKind: 'FORWARD',
      dailyInputs: { status: 'AVAILABLE', origin: 'REPLAY', day: '2026-09-18',
        values: { relative_momentum_20: -.1497, volatility_20: .0528, amount_ratio_20: .5482 } },
      direction: { target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', selectedModel: 'TREE', upProbability: r.probability } })),
    quantFactors: { origin: 'REPLAY', poolSize: 80, poolDay: '2026-09-18', availableAt: '2026-09-18T15:48',
      matchedCount: 1, scoredCount: 1, rows: [...rows].reverse() } }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  await userEvent.click(await screen.findByRole('button', { name: '量化因子对照' }));
  const table = screen.getByRole<HTMLTableElement>('table');
  expect(table.rows[1]).toHaveTextContent('股票乙');
  expect(table.rows[1]).toHaveTextContent('2 → 1');
  expect(table.rows[1]).toHaveTextContent('61.0%');
  expect(screen.getByText(/三项因子齐全 2 \/ 2 只，参与加权 1 只/)).toBeVisible();
  expect(table.rows[1]).toHaveTextContent('个股日线回放 · 沿用原分');
  expect(Array.from(table.rows[1].cells).slice(-3).map(cell => cell.textContent)).toEqual(['-15.0%', '5.3%', '0.55×']);
  expect(table.rows[2]).toHaveTextContent('研究池快照 · 已加权');
  expect(Array.from(table.rows[2].cells).slice(-3).map(cell => cell.textContent)).toEqual(['-10.0%', '8.0%', '0.70×']);
  await userEvent.click(screen.getByRole('button', { name: '股票乙' }));
  expect(screen.getByRole('dialog', { name: /股票乙/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '关闭详情' }));
  await userEvent.click(screen.getByRole('button', { name: '原预测排序' }));
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

test('changes the rank with the exit horizon and identifies historic pool-only nominations', async () => {
  const stock = (code: string) => ({ code, name: code, expected: .01 });
  const open = { family: 'JOINT', base: [stock('甲'), stock('乙')], expanded: [] };
  const close = { ...open, base: [stock('乙'), stock('甲')] };
  const study = { base: ['甲', '乙'], expanded: ['甲', '新股'], origin: 'REPLAY', poolDay: '2026-09-18',
    extra: [{ instrumentName: '补入股', instrumentCode: '新股', quoteAt: '2026-09-21T14:20:00', momentum: .2, volatility: .02 }],
    targets: { OPEN: open, '10:00': open, '14:30': close, CLOSE: close } };
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: state.jobs.map(j => ({ ...j, sourceStudy: study })) })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  expect(await screen.findByRole('button', { name: /1\s*甲/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '收盘' }));
  expect(screen.getByRole('button', { name: /1\s*乙/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /原扫描＋量化池/ }));
  expect(screen.getByText('补入股')).toBeVisible();
  expect(screen.getByText(/当时没有冻结分时预测/)).toBeVisible();
});

test('supplements only missing pool fields from the same day and explains unavailable readings', async () => {
  const codes = ['600001.SH', '600002.SH', '600003.SH'];
  const values = { relative_momentum_20: 0, volatility_20: .02, amount_ratio_20: 1 };
  const quantFactors = { origin: 'FORWARD', poolDay: '2026-09-18', rows: codes.map((code, i) => ({
    code, name: code, baseRank: null, quantRank: null, score: null, probability: null, factorScore: null,
    factors: i === 0 ? { values: { ...values, relative_momentum_20: .05, volatility_20: null } } : null,
  })) };
  const results = codes.map((code, i) => ({ instrumentCode: code, status: 'WATCH', dailyInputs: i === 2
    ? { status: 'MISSING_DAILY_INPUT' } : { status: 'AVAILABLE', day: i === 0 ? '2026-09-18' : '2026-09-21', values } }));
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, jobs: [{ ...state.jobs[0], results, quantFactors }] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  await userEvent.click(await screen.findByRole('button', { name: '量化因子对照' }));
  const table = screen.getByRole<HTMLTableElement>('table');
  expect(table.rows[1]).toHaveTextContent('研究池＋个股日线');
  expect(Array.from(table.rows[1].cells).slice(-3).map(cell => cell.textContent)).toEqual(['5.0%', '2.0%', '1.00×']);
  expect(table.rows[2]).toHaveTextContent('日线日期与窗口不符');
  expect(table.rows[3]).toHaveTextContent('完整日线不足');
  expect(screen.getByText(/三项因子齐全 1 \/ 3 只，参与加权 0 只/)).toBeVisible();
});

test('does not display a completed trading window on a non-trading day', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, tradingDay: false, holdingStatus: 'WINDOW_CLOSED' })));
  render(<OvernightAutomationPanel mode="AFTER_CLOSE_HOLDING" records={[]} renderReport={() => null} />);
  expect(await screen.findByText('非交易日')).toBeVisible();
  expect(screen.queryByText(/今日盘后窗口已结束/)).not.toBeInTheDocument();
});

test('displays holding environment estimates only for the matching security and report', async () => {
  const row = { code: '605058.SH', reportId: 'current', industry: null, lane: null, original: .31, marketUp: .42,
    industryUp: .42, calibrated: .42 };
  const holding: OvernightAutomationState = { ...state, jobs: [{ ...state.jobs[0], mode: 'AFTER_CLOSE_HOLDING',
    key: 'holding', cutoff: '15:00', results: [{ instrumentCode: row.code, reportId: 'current', status: 'COMPLETED' }],
    shadowStudy: { origin: 'FORWARD', computedAt: '2026-09-21T15:11', costBps: 10, count: 1, targets: {},
      environment: { directionFit: { days: 10, samples: 30, through: '2026-09-20T15:01' },
        market: { regime: 'MIXED', breadth: .5, mean: 0, quotes: 2000, receivedAt: '2026-09-21T14:50' },
        rows: [{ ...row, reportId: 'old', calibrated: .6 }, { ...row, code: 'B', calibrated: .8 }, row] } },
  }] };
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse(holding)));
  render(<OvernightAutomationPanel mode="AFTER_CLOSE_HOLDING" records={[]} renderReport={() => null} />);
  expect(await screen.findByText(/市场与行业 · 42.0% · 仅市场/)).toBeVisible();
});

test('shows only the selected same-day frozen risk list and never displays outcomes in live research', async () => {
  const early = state.jobs[0];
  const late = { ...early, key: 'late', cutoff: '14:45' };
  const scans = [early, late].map(job => ({
    ...job, key: job.key + '-scan', phase: 'DISCOVER', results: [],
    poolRisk: { day: job.signalDate, asOf: job.signalDate + (job === early ? 'T14:27:00' : 'T14:42:00'),
      target: '2026-09-22', trainingDays: 12, trainingThrough: '2026-09-18', samples: 500, marketAt: null,
      rows: [{ name: '风险样本', code: '600001.SH', up: .21, down: .36, fixed: true, base: 1, upOnly: 1, balanced: 1,
        signals: { change: .018, stall: true, volumeRatio: 2.5, drawdown: null }, return: .08 }] },
  }));
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ ...state, serverTime: '2026-09-21T14:46:00', jobs: [early, late, ...scans] })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  await userEvent.click(await screen.findByText(/14:45 · 涨跌风险实验/));
  expect(screen.getByText('36.0%')).toBeVisible();
  expect(screen.getByText('放量滞涨')).toBeVisible();
  expect(screen.queryByText('次日实际')).toBeNull();
  expect(screen.queryByText('+8.00%')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: '14:30' }));
  expect(screen.getByText(/14:30 · 涨跌风险实验/)).toBeVisible();
  expect(screen.queryByText(/14:45 · 涨跌风险实验/)).toBeNull();
});

test('loads the full pool only on demand and retries a failed pool without refreshing rankings', async () => {
  const url = '/api/quant/overnight/automation';
  const calls: string[] = [];
  const response = (quantFactorComparison: unknown) => apiResponse({ jobs: [], history: { quantFactorComparison } });
  const ranks = url + '?performance=true&includePool=false';
  const pool = url + '?performance=true';
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    calls.push(String(input));
    if (input === url + '?summary=true') {
      return apiResponse(state);
    }
    if (input === ranks) {
      return response({ poolAuditDeferred: true, shadow: { forward: { selection: { groups: [], version: 'v1' },
        selectionError: 'INCOMPLETE', through: state.serverTime } } });
    }
    if (input === pool && calls.filter(c => c === pool).length > 1) {
      return response({ poolAudit: { through: state.serverTime, groups: [], skipped: {} } });
    }
    return new Response('', { status: 504 });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} view="performance" />);
  expect(await screen.findByRole('region', { name: '次日十点主榜检验' })).toBeVisible();
  expect(calls).not.toContain(pool);
  await userEvent.click(screen.getByRole('button', { name: '候选池漏选' }));
  await userEvent.click(await screen.findByRole('button', { name: '重试候选池复盘' }));
  expect(await screen.findByRole('region', { name: '候选池漏选复盘' })).toBeVisible();
  expect(calls.filter(c => c === pool)).toHaveLength(2);
  await userEvent.click(screen.getByRole('button', { name: '主榜检验' }));
  expect(screen.getByRole('region', { name: '次日十点主榜检验' })).toBeVisible();
  expect(calls.filter(c => c === ranks)).toHaveLength(1);
});

test('can retry ranking statistics immediately after a timeout', async () => {
  let attempts = 0;
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith('?summary=true')) {
      return apiResponse(state);
    }
    attempts += 1;
    return attempts > 1 ? apiResponse({ jobs: [], history: { quantFactorComparison: { poolAuditDeferred: true } } })
      : new Response('', { status: 504 });
  }));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} view="performance" />);
  await userEvent.click(await screen.findByRole('button', { name: '重新读取统计' }));
  expect(await screen.findByRole('button', { name: '候选池漏选' })).toBeVisible();
  expect(screen.queryByText(/HTTP 504/)).toBeNull();
  expect(attempts).toBe(2);
});
