import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { OvernightAutomationPanel } from './OvernightAutomationPanel';
import { SelectionReading, SelectionTable } from './OvernightSelection';
import type { SelectionBoard } from './overnightTailSelectionTypes';
import type { OvernightAutomationJob } from './overnightTypes';

function fixture() {
  const rows = [5, 3, 4, 1, 6, 2, 0].map((id, i) => ({
    reportId: `r${id}`, code: `c${id}`, priorOnly: true, rank: i + 1, expected: -.006, profit: .41, loss: .32,
    returnRank: i + 1, profitRank: i + 1, returnSignal: -.01, profitSignal: .38,
  }));
  const board: SelectionBoard = {
    origin: 'REPLAY', computedAt: '2026-12-20T02:00:00', forecast: {
      version: 'overnight-tail-selection-v1', asOf: '2026-12-18T14:45:00', target: '10:00', costBps: 20,
      days: 23, samples: 301, through: '2026-12-18T11:00:00', returnWeight: 2, lossThreshold: -.02, rows,
    },
  };
  const base = [0, 1, 3, 2, 4, 6].map((id, i) => ({ code: `c${id}`, reportId: `r${id}`, expected: .01 - i / 1000 }));
  const target = { family: 'DAILY_MINUTE' as const, base, expanded: base };
  const job: OvernightAutomationJob = {
    key: '2026-12-18|TAIL|14:45', signalDate: '2026-12-18', mode: 'TAIL_ENTRY', cutoff: '14:45',
    phase: 'PREDICT', status: 'PARTIAL', startedAt: '2026-12-18T14:45:00', attempts: 1, selectionBoard: board,
    sourceStudy: { origin: 'FORWARD', base: rows.map(r => r.code), expanded: [], extra: [],
      targets: { OPEN: target, '10:00': target, '14:30': target, CLOSE: target } },
    candidates: rows.map(r => ({ instrumentCode: r.code, instrumentName: `样本${r.code}` })),
    results: [...rows.map(r => ({ instrumentCode: r.code, reportId: r.reportId, status: 'WATCH',
      direction: { target: 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE', upProbability: .93, selectedModel: 'PRIOR',
        protocol: 'prior', reason: '', status: 'BASELINE' } })), { instrumentCode: 'other', status: 'SKIPPED', reason: '报价过期' }],
  };
  return { job, board };
}

test('keeps the default horizon order, compares the union of both top threes and opens the matching report', async () => {
  const { job } = fixture();
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ enabled: true, jobs: [job], serverTime: '2026-12-20T02:10:00' })));
  render(<OvernightAutomationPanel mode="TAIL_ENTRY" records={[]} renderReport={() => null} />);
  const table = await screen.findByRole('table', { name: '分时与联合候选对照' });
  expect(within(table).getAllByRole('button')[0]).toHaveTextContent('样本c0');
  expect(screen.getByText(/联合估计为历史试算/)).toBeVisible();
  expect(screen.getByText('联合扣费期望为正 0 / 7 只')).toBeVisible();
  expect(screen.queryByText('93.0%')).not.toBeInTheDocument();
  expect(screen.queryByText('收盘上涨概率')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /联合顺序/ }));
  expect(within(table).getAllByRole('button')[0]).toHaveTextContent('样本c5');
  expect(within(table).getByText('未覆盖')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /只看两榜前三 · 重合 1 只/ }));
  expect(within(table).getAllByRole('button').map(b => b.textContent)).toEqual(['样本c5', '样本c3', '样本c4', '样本c1', '样本c0']);
  await userEvent.click(screen.getByRole('button', { name: '样本c3' }));
  const details = screen.getByRole('dialog');
  expect(within(details).getByText(/联合第 2 名 · 历史试算/)).toBeVisible();
  expect(within(details).getByText(/回归净收益 -1.00%/)).toBeVisible();
  await userEvent.click(within(details).getByRole('button', { name: '关闭详情' }));
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '其他候选视图' }), 'direction');
  expect(screen.getByText(/保留扫描顺序/)).toBeVisible();
  expect(screen.queryByText('93.0%')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '候选主榜' }));
  expect(screen.getByRole('button', { name: /分时顺序/ })).toHaveAttribute('aria-pressed', 'true');
  await userEvent.selectOptions(screen.getByRole('combobox', { name: '其他候选视图' }), 'horizon');
  expect(screen.getByRole('group', { name: '次日退出时点' })).toBeVisible();
});

test('labels live estimates, keeps boundary ties and rejects mismatched original predictions', async () => {
  const { job, board } = fixture();
  board.origin = 'FORWARD';
  board.forecast.rows[3].rank = 3;
  job.sourceStudy!.targets['10:00'].base[0].reportId = 'wrong';
  render(<SelectionTable board={board} job={job} onSelect={() => undefined} />);
  expect(screen.getByText(/两组预测当时冻结/)).toBeVisible();
  expect(screen.getByRole('button', { name: '分时顺序 · 5' })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /含并列/ }));
  expect(screen.getByRole('button', { name: '样本c1' })).toBeVisible();
  await userEvent.click(screen.getByText(/排序依据/));
  expect(screen.getByText(/报价过期/)).toBeVisible();
});

test('includes the entire original boundary tie while preserving scan order inside it', async () => {
  const { job, board } = fixture();
  const base = job.sourceStudy!.targets['10:00'].base;
  base[3].expected = base[2].expected;
  render(<SelectionTable board={board} job={job} onSelect={() => undefined} />);
  await userEvent.click(screen.getByRole('button', { name: /只看两榜前三（含并列）/ }));
  const table = screen.getByRole('table');
  expect(within(table).getAllByRole('button').map(b => b.textContent))
    .toEqual(['样本c0', '样本c1', '样本c3', '样本c2', '样本c4', '样本c5']);
  expect(within(table).getAllByLabelText(/分时3，联合第/)).toHaveLength(2);
  expect(screen.queryByRole('button', { name: /重合/ })).not.toBeInTheDocument();
});

test('compares the two legs by report without changing the order or substituting another forecast', () => {
  const { board, job } = fixture();
  board.origin = 'FORWARD';
  board.calibration = { days: 21, sourceDays: { JOINT: 18, DAILY_MINUTE: 5 }, rows: [
    { code: 'c0', reportId: 'r0', opening: -.01, increment: .006, expected: -.004 },
    { code: 'c1', reportId: 'wrong', opening: .01, increment: .02, expected: .03 },
  ] };
  render(<SelectionTable board={board} job={job} onSelect={() => undefined} />);
  const rows = within(screen.getByRole('table', { name: '分时与联合候选对照' })).getAllByRole('row');
  expect(rows[1]).toHaveTextContent('样本c0');
  expect(within(rows[1]).getByTitle('开盘扣费 -1.00%，至十点增量 +0.60%')).toHaveTextContent('-0.40%');
  expect(rows[2]).toHaveTextContent('未匹配');
  expect(screen.queryByText('+3.00%')).not.toBeInTheDocument();
});

test('shows the frozen half-hour interval only for its own stock and report', () => {
  const { board, job } = fixture();
  board.origin = 'FORWARD';
  board.morning = { trainingDays: 185, calibrationDays: 35, rows: [
    { code: 'c0', reportId: 'r0', probability: .521, p10: -.024, median: .001, p90: .028 },
    { code: 'c1', reportId: 'wrong', probability: .812, p10: -.005, median: .02, p90: .04 },
    { code: 'wrong', reportId: 'r1', probability: .812, p10: -.005, median: .02, p90: .04 },
  ] };
  render(<><SelectionTable board={board} job={job} onSelect={() => undefined} />
    <SelectionReading board={board} reportId="r0" code="c0" /></>);
  const rows = within(screen.getByRole('table')).getAllByRole('row');
  expect(rows[1]).toHaveTextContent('样本c0');
  expect(within(rows[1]).getByTitle('半小时增量中位数 +0.10%')).toHaveTextContent('判涨 · 52.10%');
  expect(rows[1]).toHaveTextContent('-2.40% 至 +2.80%');
  expect(rows[2]).toHaveTextContent('无匹配预测');
  expect(screen.getByText(/次日 10:00 高于开盘价/)).toHaveTextContent('中位数 +0.10%');
  expect(screen.queryByText(/81.2%/)).not.toBeInTheDocument();
});

test.each([
  [.5004, '判涨', '50.04%'],
  [.500001, '判涨', '略高于 50%'],
  [.5, '判未涨', '50.00%'],
  [.499999, '判未涨', '略低于 50%'],
  [.4996, '判未涨', '49.96%'],
] as const)('compares the unrounded morning probability %s in both views', (value, decision, text) => {
  const { board, job } = fixture();
  board.morning = { trainingDays: 185, calibrationDays: 35, rows: [
    { code: 'c0', reportId: 'r0', probability: value, p10: -.012, median: 0, p90: .012 },
  ] };
  render(<><SelectionTable board={board} job={job} onSelect={() => undefined} />
    <SelectionReading board={board} reportId="r0" code="c0" /></>);
  const cell = screen.getByTitle('半小时增量中位数 0.00%');
  expect(cell).toHaveTextContent(`${decision} · ${text}`);
  expect(screen.getByText(/次日 10:00 高于开盘价/)).toHaveTextContent(`${text}，${decision}`);
});

test('reports the effective calibration end independently of the training package date', () => {
  const { board, job } = fixture();
  board.morning = {
    trainingDays: 185, calibrationDays: 35, trainingThrough: '2026-10-26',
    calibrationThrough: '2026-12-15', labelsThrough: '2026-12-17T15:00:00', rows: [],
  };
  const view = () => <SelectionTable board={board} job={job} onSelect={() => undefined} />;
  const { rerender } = render(view());
  expect(screen.getByText(/早盘半小时 ·/)).toHaveTextContent('有效校准至 2026-12-15');
  expect(screen.getByText(/早盘半小时单独训练/)).toHaveTextContent('训练样本截至 2026-10-26');
  expect(screen.getByText(/早盘半小时单独训练/)).toHaveTextContent('训练包标签截至 2026-12-17');
  board.morning.calibrationThrough = undefined;
  rerender(view());
  expect(screen.queryByText(/有效校准至/)).not.toBeInTheDocument();
  expect(screen.queryByText(/undefined/)).not.toBeInTheDocument();
});

test('the trial in stock details requires a matching forward snapshot, cutoff and report', () => {
  const { board } = fixture();
  board.origin = 'FORWARD';
  board.morning = { fingerprint: 'mid', trainingDays: 180, calibrationDays: 35, rows: [
    { code: 'c0', reportId: 'r0', probability: .51, p10: -.024, median: .001, p90: .028 },
  ] };
  board.morningPool = { version: 'overnight-morning-pool-v1', morningId: 'mid', asOf: board.forecast.asOf,
    rows: [{ code: 'c0', reportId: 'r0', probability: .49 }] };
  const content = () => <SelectionReading board={board} reportId="r0" code="c0" />;
  const { rerender } = render(content());
  expect(screen.getByText(/同档收缩试验/)).toHaveTextContent('49.00%');
  expect(screen.getByText(/同档收缩试验/)).toHaveTextContent('判未涨');
  board.morningPool.rows[0].reportId = 'wrong';
  rerender(content());
  expect(screen.queryByText(/同档收缩试验/)).not.toBeInTheDocument();
  board.morningPool.rows[0].reportId = 'r0';
  board.morningPool.morningId = 'other';
  rerender(content());
  expect(screen.queryByText(/同档收缩试验/)).not.toBeInTheDocument();
  board.morningPool.morningId = 'mid';
  board.morningPool.asOf = '2026-12-18T14:30:00';
  rerender(content());
  expect(screen.queryByText(/同档收缩试验/)).not.toBeInTheDocument();
  board.morningPool.asOf = board.forecast.asOf;
  board.origin = 'REPLAY';
  rerender(content());
  expect(screen.queryByText(/同档收缩试验/)).not.toBeInTheDocument();
});
