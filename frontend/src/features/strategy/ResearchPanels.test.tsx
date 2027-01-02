import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import type { Daily, ExistingStudy, PythonResearch } from './AlphaResearch';
import { AstraDesk, ProposalDesk, ReplayDesk } from './ResearchPanels';

const first: ExistingStudy = {
  key: '1', title: '动量', start: '2026-11-25', end: '2026-12-03', benchmarkLabel: '等权',
  arms: [
    { label: '原规则', net: -0.02, fees: 5, fills: 1, benchmark: 0.03 },
    { label: '最短持有', net: null, fees: 0, fills: 0, benchmark: 0.03 },
  ],
};
const revision: ExistingStudy = {
  key: '40', title: '量价', arms: [], start: '2026-12-11', end: '2026-12-11',
  revisions: {
    start: '2026-12-11', knownAt: '2026-12-11', points: 5, slots: 3, capital: 10000,
    scorePairs: 2, changedScores: 0, recordedMatches: 5, changedRanks: 0, changedMembers: 0,
    changedBuys: 2, changedFills: 0,
    arms: { 当时行情: { equity: 10000, net: 0, fills: 0, fees: 0 } },
    accountReplay: {
      status: '一致', initialEquity: 9000, changedBuys: 0,
      arms: { 当时行情: { equity: 9090, net: 0.01, fills: 3, fees: 15 } },
    },
  },
};

test('keeps the selected comparison, benchmark and full replay in sync without filling unknown returns', async () => {
  const user = userEvent.setup();
  render(<ReplayDesk studies={[first, revision]}>{study => <span>明细 {study.key}</span>}</ReplayDesk>);
  expect(screen.getByText('-2.00%')).toBeInTheDocument();
  expect(screen.getByText('缺估值')).toBeInTheDocument();
  expect(screen.getByText('+3.00%')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /查看复验明细/ }));
  expect(screen.getByText('明细 1')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /量价/ }));
  expect(screen.queryByText('明细 1')).toBeNull();
  expect(screen.queryByText('+3.00%')).toBeNull();
  expect(screen.getByText('明细 40')).toBeInTheDocument();
  expect(screen.getByText('+1.00%')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '现金起步' }));
  expect(screen.queryByText('+1.00%')).toBeNull();
  expect(screen.getByText('0.00%')).toBeInTheDocument();
  expect(screen.getByText(/买入指令变化 2 次/)).toBeInTheDocument();
});

test('uses the exit rule holdout period and keeps the whole-period result separate', () => {
  const study: ExistingStudy = {
    key: 'A06', title: '退出研究', arms: [], net: 0.02, fills: 15,
    morningExits: {
      检验: { start: '2026-12-01', end: '2026-12-11', results: { 原版: { net: 0.01, dd: 0.04, fills: 5, fees: 30 } } },
    },
  };
  render(<ReplayDesk studies={[study]}>{() => null}</ReplayDesk>);
  expect(screen.getByText('检验段 2026-12-01 — 2026-12-11')).toBeInTheDocument();
  expect(screen.getByText('+1.00%')).toBeInTheDocument();
  expect(screen.getByText(/全期扣费收益/)).toHaveTextContent('+2.00%');
});

const job: PythonResearch = {
  id: 40, day: '2026-12-11', state: 'DONE', message: '研究完成', dynamicUniverse: true,
  direction: { hypothesis: '整手预算如何影响资金利用？', mechanism: '资金行为', falsifier: '收益下降', comparison: '原规则' },
  versions: [{ id: 47, capital: 10000, started: '2026-12-12' }], pair: [],
};
test('filters Astra research, reads the selected method and keeps the correct daily link and result', async () => {
  const user = userEvent.setup();
  const second: PythonResearch = {
    ...job, id: 41, direction: { ...job.direction!, hypothesis: '降仓是否有效？', mechanism: '风险溢价' },
    directionCheck: { attempts: 2, corrections: ['sourceId 未在本轮来源清单中'] },
    forward: [{ id: 48, day: '2026-12-12', days: 1, net: 0, excess: null }],
  };
  render(<AstraDesk jobs={[job, second]} campaigns={[]}>{item => <span>结果 {item.id}</span>}</AstraDesk>);
  await user.click(screen.getByRole('button', { name: '证伪条件' }));
  expect(screen.getByText('收益下降')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '风险溢价' }));
  expect(screen.getByRole('link')).toHaveAttribute('href', '#cross-research-41');
  expect(screen.getByText('结果 41')).toBeInTheDocument();
  expect(screen.getByText('选题纠正后通过 · 来源编号 未在本轮来源清单中')).toBeVisible();
  expect(screen.getByRole('region', { name: '研究假设' })).toHaveTextContent('降仓是否有效？');
  await user.type(screen.getByRole('searchbox'), '#40');
  expect(screen.queryByRole('link')).toBeNull();
  await user.click(screen.getByRole('button', { name: '清除筛选' }));
  expect(screen.getByRole('link')).toHaveAttribute('href', '#cross-research-40');
  expect(screen.queryByText('结果 41')).toBeNull();
  expect(screen.queryByText(/选题纠正后通过/)).toBeNull();
});

test('distinguishes research date, replay cutoff and failed stability checks', () => {
  const replay = { ...job, createdDay: '2027-01-02', replayOf: 35, versions: [] };
  const study = { family: 'VALUE', name: '低估值', hypothesis: '折价', originalMethod: 'PB',
    adaptation: '同池', falsifier: '亏损', controlDescription: '原版', versions: [],
    stability: { days: 13, wins: 0, blocks: [], reasons: ['留出期不足 60 个交易日'], eligible: false } };
  render(<AstraDesk jobs={[replay]} campaigns={[{ ...job, studies: [study] }]}>{() => null}</AstraDesk>);
  expect(screen.getByText('2027-01-02')).toBeVisible();
  expect(screen.getByText('复验 #35 · 仅历史')).toBeVisible();
  expect(screen.getByText('回测截至 2026-12-11')).toBeVisible();
  expect(screen.getByLabelText('历史分段验收')).toHaveTextContent('留出 13 日 · 分段未通过');
  expect(screen.getByText('留出期不足 60 个交易日')).toBeVisible();
});

test('links a failed task to its finished replay without replacing the original outcome', async () => {
  const user = userEvent.setup();
  const failed = { ...job, id: 35, state: 'FAILED', versions: [], message: '缺少开盘行情' };
  const replay = { ...job, replayOf: 35, versions: [] };
  render(<AstraDesk jobs={[replay, failed]} campaigns={[]}>{() => null}</AstraDesk>);
  await user.type(screen.getByRole('searchbox'), '#35');
  expect(screen.getByText('原任务失败记录 · 缺少开盘行情')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '查看已完成的历史复验 #40' }));
  expect(screen.getByText('复验 #35 · 仅历史')).toBeVisible();
  expect(screen.getByText('研究完成')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '查看原任务 #35' }));
  expect(screen.getByText('原任务失败记录 · 缺少开盘行情')).toBeVisible();
});

test('retains the actual task message even when no Astra hypothesis exists', () => {
  render(<AstraDesk jobs={[{ ...job, state: 'FAILED', dynamicUniverse: false, message: '数据缺失', direction: undefined }]}
    campaigns={[]}>{() => null}</AstraDesk>);
  expect(screen.getByText('执行失败')).toBeInTheDocument();
  expect(screen.getByText('数据缺失')).toBeInTheDocument();
  expect(screen.queryByRole('link')).toBeNull();
});

test('shows Codex rules in the correct units and removes proposal-specific information for other strategies', async () => {
  const user = userEvent.setup();
  const daily: Daily = {
    date: '2026-12-03', results: {}, gates: {}, executionMethod: 'RAW_FIRST_5M',
    spec: { title: '折价', formula: '1 / pe if pe > 0 else 0', rationale: '提案原文', days: 20, stop: 8, prediction: '预期说明' },
  };
  const row = { stale: 0, capital: 10000 };
  const { rerender } = render(<ProposalDesk daily={daily} sample="检验" row={row} />);
  const panel = within(screen.getByRole('article', { name: 'Codex 提案' }));
  expect(panel.getByText('−8%')).toBeInTheDocument();
  expect(panel.getByText(/首根 5 分钟 · 未复权/)).toBeInTheDocument();
  expect(panel.getByRole('region', { name: '提案参数' })).toHaveTextContent(daily.spec.formula);
  await user.click(panel.getByRole('button', { name: '可检验预测' }));
  expect(panel.getByText('预期说明')).toBeInTheDocument();
  await user.click(panel.getByText('选股范围、交易成本与入选规则'));
  expect(panel.getByText(/单边佣金/)).toBeVisible();
  rerender(<ProposalDesk sample="开发" row={row}>其他规则</ProposalDesk>);
  expect(screen.getByRole('article', { name: '策略规则' })).toHaveTextContent('其他规则');
  expect(screen.queryByText('−8%')).toBeNull();
});
