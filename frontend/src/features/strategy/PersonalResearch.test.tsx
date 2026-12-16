import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { PersonalResearch } from './PersonalResearch';

vi.mock('../../shared/api/client', () => ({api: vi.fn()}));
const request = vi.mocked(api);
const profile = {capital: 10000, maxWeight: .3, gem: false, star: false, automatic: false};
const leg = {net: .012, maximumDrawdown: .02, fees: 11};
const sample = {strategy: leg, control: leg, benchmark: -.006, series: [['2026-11-02', .012, .012, -.006]],
  audit: {observed: 10, permitted: 7, eligible: 5}, reference: {capital: 10000, net: .033, buys: 3, blocked: 1, excluded: {'300123': 1}}};
const job = {id: 5, revision: 3, profile, day: '2026-11-02', state: 'DONE', parent: 54, kind: 'ADAPT', name: '订单催化'};
const primary = {profileRevision: 3, id: 21, job: 5, lifecycle: 'RUNNING', equity: 10000, fills: 0};
const master = {...primary, id: 23, job: null, members: [21], cash: 10000, fees: 0, capital: 10000,
  positions: {}, crossTargets: {'600123': .25}, crossPlan: {day: '2026-11-03', asOf: job.day, frozen: job.day + 'T17:42:00',
    members: [{id: 21, weights: {'600123': .25}}]}};
const snapshot = {
  revision: 3, profile, jobs: [job], selected: 5, study: {tierReasons: [], paperTier: 'EXPLORATORY',
    holdout: {...sample, days: 20}, development: {...sample, days: 30}},
  costs: {commission: .0003, minimum: 5, sellTax: .0005, slippage: .0005}, available: [{id: 54, name: '原策略'}],
  accounts: [primary, {...primary, id: 22, control: true}, master, {...primary, job: 7, id: 24}, {...primary, profileRevision: 2, id: 25}],
  stockNames: {'600123': '样本甲'},
};
const calls = () => request.mock.calls.map(([, init]) => JSON.parse(String(init?.body)));
const commands = () => calls().filter(q => q.personal);
beforeEach(() => {
  request.mockReset().mockImplementation(async (_, init) => {
    const q = JSON.parse(String(init?.body));
    if (q.mode === 'personalTrial') {
      return {job: q.researchJob, rows: []};
    }
    if (q.personal) {
      return q.personal.operation === 'SAVE' ? {revision: 4} : q.personal.operation === 'BLEND' ? {id: 23} : {jobId: 5};
    }
    return snapshot;
  });
});

it('适配版与个人复盘使用独立编号和接口，切换区间联动且不创建全市场研究', async () => {
  render(<PersonalResearch />);
  expect(await screen.findByText('3 笔买入中有 1 笔超出个人权限')).toBeVisible();
  expect(screen.getByText('300123')).toBeVisible();
  const detail = within(screen.getByLabelText('个人研究详情'));
  fireEvent.click(detail.getByText('开发段'));
  expect(detail.getByText(/30 日/)).toBeVisible();
  await waitFor(() => expect(calls()).toContainEqual(expect.objectContaining({
    mode: 'personalTrial', trialPhase: 'development', researchJob: 5, trialSource: 'minute',
  })));
  expect(commands()).toHaveLength(0);
  fireEvent.click(screen.getByText('创建适配版'));
  expect(await screen.findByText('已打开个人研究 R5')).toBeVisible();
  expect(commands()).toEqual([{mode: 'personalResearch', version: 1, researchJob: 54,
    personal: {revision: 3, operation: 'ADAPT'}}]);
  expect(calls().every(q => q.mode.startsWith('personal'))).toBe(true);
});

it('保存个人画像显式带上权限和版本，不隐式开启自动研发', async () => {
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  fireEvent.click(screen.getByText('个人画像'));
  expect(screen.getByText('保存个人画像')).toBeDisabled();
  expect(screen.getByLabelText('创业板')).not.toBeChecked();
  expect(screen.getByLabelText('科创板')).not.toBeChecked();
  fireEvent.change(screen.getByLabelText('虚拟本金 / 元'), {target: {value: 8000}});
  fireEvent.change(screen.getByLabelText('单股目标上限 / %'), {target: {value: 25}});
  fireEvent.click(screen.getByText('保存个人画像'));
  await screen.findByText('已保存画像 V4');
  expect(commands()[0].personal).toEqual({revision: 3, operation: 'SAVE', settings: {...profile, capital: 8000, maxWeight: .25}});
});

it('仅允许当前画像的主策略共同使用一份本金，区分实持和目标', async () => {
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  fireEvent.click(screen.getByText('统一组合'));
  expect(screen.getAllByRole('checkbox')).toHaveLength(2);
  const row = within(screen.getByRole('row', {name: /样本甲/}));
  expect(row.getByText('25.00%')).toBeVisible();
  expect(row.getByText('0')).toBeVisible();
  expect(screen.getByText('更新组合成员')).toBeDisabled();
  fireEvent.click(screen.getByLabelText(/P24/));
  expect(screen.getByText('每组预算 50.00%')).toBeVisible();
  fireEvent.click(screen.getByText('更新组合成员'));
  await screen.findByText('已保存统一模拟组合 P23');
  expect(commands()).toEqual([{mode: 'personalResearch', version: 1, accountIds: [21, 24],
    personal: {revision: 3, operation: 'BLEND'}}]);
});

it('失败的个人任务可单独重试，未运行时不请求交易记录', async () => {
  request.mockResolvedValueOnce({...snapshot, study: null, jobs: [{...job, state: 'FAILED', message: '首根行情缺失'}]});
  render(<PersonalResearch />);
  await screen.findByText('首根行情缺失');
  expect(calls()).toHaveLength(1);
  fireEvent.click(screen.getByText('重试研究'));
  await screen.findByText('已打开个人研究 R5');
  expect(commands()[0]).toMatchObject({researchJob: 5, personal: {revision: 3, operation: 'RETRY'}});
});

it('试算与实持分栏，保留原组合只读入口，缺少收盘价时不推算股数', async () => {
  const estimate = {covered: 0, cash: 10000, fees: 0, rows: {
    '600123': {budget: 2500, price: 27, oneLot: 2706.35, shares: 0, reason: '一手超过目标金额，取整后为零'},
  }};
  const archived = {...master, profileRevision: 2, id: 16, settings: {...profile, gem: true}};
  request.mockResolvedValueOnce({...snapshot, accounts: [primary, {...master, preview: estimate}, archived]})
    .mockResolvedValueOnce({job: 5, rows: []})
    .mockResolvedValueOnce({...snapshot, accounts: [primary, {...master, preview: {reason: '缺少未复权收盘价'}}, archived]});
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  fireEvent.click(screen.getByText('统一组合'));
  expect(screen.getByText('可覆盖 0 / 1 个目标')).toBeVisible();
  expect(screen.getByText('2,706.35')).toBeVisible();
  expect(screen.getByText(/取整后为零/)).toBeVisible();
  fireEvent.change(screen.getByLabelText('组合画像版本'), {target: {value: 2}});
  expect(screen.getByText(/P16 · V2 · 沪深主板、创业板/)).toBeVisible();
  expect(screen.queryByRole('checkbox')).toBeNull();
  fireEvent.change(screen.getByLabelText('组合画像版本'), {target: {value: 3}});
  fireEvent.click(screen.getByText('刷新'));
  expect(await screen.findByText(/暂不能试算/)).toBeVisible();
  expect(screen.queryByText('试算持股 / 股')).toBeNull();
  expect(commands()).toHaveLength(0);
});

it('个人模拟复盘沿用 P 编号，账本更新后保持模拟页并拉取新估值', async () => {
  request.mockResolvedValueOnce(snapshot).mockResolvedValueOnce({job: 5, rows: []});
  render(<PersonalResearch />);
  await screen.findByText('该研究尚无模拟账户。');
  const report = {job: 5, capital: 10000, rows: [
    {rule: '21', label: '主账户 #21', reason: '等待账户首次收盘'},
    {rule: '22', label: '对照 #22', reason: '等待账户首次收盘'},
  ]};
  request.mockResolvedValueOnce(report);
  fireEvent.click(screen.getByText('模拟账本'));
  await screen.findByRole('button', {name: /主账户 P21/});
  expect(screen.getByRole('button', {name: /对照 P22/})).toBeVisible();
  request.mockResolvedValueOnce({...snapshot, accounts: [{...primary, last: '2026-11-03T15:00:00'}]})
    .mockResolvedValueOnce({...report, rows: [{...report.rows[0], net: .01, start: job.day, end: job.day}]});
  fireEvent.click(screen.getByText('刷新'));
  await screen.findByRole('button', {name: /主账户 P21 \+1.00%/});
  expect(calls().filter(q => q.trialSource === 'forward')).toHaveLength(2);
});

const main = {
  equity: 9940, pnl: -60, net: -.006, fees: 25, drawdown: .006, turnover: .72, amount: 7200,
  fills: 5, switchDays: 0, minimumFees: 5, targets: 6, missed: 1, unfilled: 0, zeroLots: null,
  losers: [{code: '600123', net: -22, fees: 5}], lossCount: 3, receivable: 0, residual: 0,
};
const feedback = {through: job.day, topic: 'LOTS', idea: '验证整手预算变化', samples: [{id: 23, days: 1, ...main}]};
const observed = {
  id: 23, job: null, peer: null, verdict: 'PORTFOLIO', start: job.day, end: job.day, days: 1,
  reason: '组合独立核算', main, benchmark: -.0017, blocks: [{days: 1, start: job.day, end: job.day, net: -.006, benchmark: -.0017}],
};
const pair = {...observed, id: 21, job: job.id, name: job.name, peer: 22, verdict: 'WATCH',
  reason: '等待满 20 个共同收盘日', control: main, blocks: [{...observed.blocks[0], control: -.006, different: 0}]};
const validation = {reports: [observed, pair], through: job.day, window: 20, block: 10, next: {...feedback, topic: 'COST'}};

it('持续验证区分组合和配对的有效样本，联动历史复盘和冻结的立项依据', async () => {
  request.mockResolvedValueOnce({...snapshot, validation, jobs: [{...job, feedback}]});
  render(<PersonalResearch />);
  await screen.findByText('立项依据 · 整手预算');
  fireEvent.click(screen.getByText('持续验证'));
  expect(screen.getByText('下一项研究 · 最低佣金')).toBeVisible();
  expect(screen.getByText('6 次中有 1 次未持有')).toBeVisible();
  expect(screen.getByText('早期记录未单列整手取零次数')).toBeVisible();
  expect(screen.getByText('-22.00 元')).toBeVisible();
  expect(screen.queryByText('持仓差异日')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: /P21 R5/}));
  expect(screen.getByText('持仓差异日')).toBeVisible();
  expect(screen.getByText('等待满 20 个共同收盘日')).toBeVisible();
  fireEvent.click(screen.getByText('查看研究与复盘'));
  expect(screen.getByText('研究对照')).toHaveAttribute('aria-pressed', 'true');
  expect(commands()).toHaveLength(0);
});

it('缺资料时不填零，淘汰只阻止新增，已入选的原组合可保留或移除', async () => {
  request.mockResolvedValueOnce({...snapshot, validation: {...validation, reports: [
    {id: 24, job: 7, name: '旧规则', verdict: 'INCOMPLETE', days: 0, excluded: true, reason: '收盘日不连续'},
    {...pair, verdict: 'EXCLUDED', excluded: true, decisionDate: job.day},
  ]}});
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  fireEvent.click(screen.getByText('持续验证'));
  expect(screen.getByText(/收盘日不连续/)).toBeVisible();
  expect(screen.queryByText('扣费盈亏 / 元')).toBeNull();
  fireEvent.click(screen.getByText('统一组合'));
  expect(screen.getByLabelText(/P24/)).toBeDisabled();
  expect(screen.getByLabelText(/P21/)).toBeEnabled();
  expect(screen.getByLabelText(/P21/)).toBeChecked();
  expect(commands()).toHaveLength(0);
});

it.each([['验证六席整手预算', 'LOTS'], ['Astra 根据反馈研发', 'ASTRA']])('从持续验证发起%s只提交当前画像的研究', async (action, operation) => {
  request.mockResolvedValueOnce({...snapshot, validation});
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  fireEvent.click(screen.getByText('持续验证'));
  fireEvent.click(screen.getByText(action));
  await screen.findByText('已打开个人研究 R5');
  expect(commands()).toEqual([{mode: 'personalResearch', version: 1, personal: {operation, revision: 3}}]);
  expect(screen.getByText('研究对照')).toHaveAttribute('aria-pressed', 'true');
});

const feeRow = {fills: 1, minimum: 1, amount: 800, commission: 5, tax: 0, fees: 5,
  rate: .00625, premium: 4.76, slippage: .4, micro: 1};
const empty = {fills: 0, minimum: 0, amount: 0, commission: 0, tax: 0, fees: 0,
  rate: null, premium: 0, slippage: 0, micro: 0};
const costs = {total: feeRow, microRate: .005, groups: {ENTRY: empty, ADD: feeRow, TRIM: empty, EXIT: empty},
  concentration: {mean: .14, peak: .18, day: job.day, code: '600123'}};
const decision = {day: job.day, code: '600123', side: 'ADD', before: 100, planned: 100,
  opening: 8, amount: 800, retained: true, reason: '略过小额加仓'};
const experiment = {retained: 1, reviewed: 2, fills: -1, turnover: -800, exposure: -.01, drawdown: .005,
  net: -23.41, saved: 5, other: -28.41, decisions: [decision,
    {...decision, code: '600124', side: 'TRIM', retained: false, reason: '收盘目标已调整'}]};

it('只用所选个人档案发起成本复验，原研究编号与全市场编号独立', async () => {
  render(<PersonalResearch />);
  fireEvent.click(await screen.findByText('验证小额调仓'));
  await screen.findByText('已打开个人研究 R5');
  expect(commands()).toEqual([{mode: 'personalResearch', version: 1, researchJob: 5,
    personal: {operation: 'COST', revision: 3}}]);
});

it('成本实验按所选区间显示税费节省和权益差，能复核未略过的调仓并返回原研究', async () => {
  request.mockResolvedValueOnce({...snapshot, jobs: [job, {...job, id: 6, kind: 'COST', costParent: 5}],
    selected: 6, study: {...snapshot.study, paperTier: null,
      holdout: {...sample, costs: {strategy: costs, control: costs}, experiment},
      development: {...sample, costs: {strategy: costs, control: {reason: '缺成交价'}},
        experiment: {...experiment, retained: 0, reviewed: 0, decisions: [], saved: 0, net: 0, other: 0}}}});
  render(<PersonalResearch />);
  const summary = within(await screen.findByLabelText('小额调仓影响'));
  expect(summary.getByText('-23.41')).toBeVisible();
  expect(summary.getByText('+5.00')).toBeVisible();
  expect(screen.queryByText('验证小额调仓')).toBeNull();
  expect(screen.getByText('收盘目标已调整')).toBeVisible();
  fireEvent.click(screen.getByText('仅略过 1'));
  expect(screen.queryByText('收盘目标已调整')).toBeNull();
  expect(screen.getByText('略过小额加仓')).toBeVisible();
  fireEvent.click(screen.getByText('按建仓、加减仓和清仓展开'));
  const table = within(screen.getByLabelText('成交税费与滑点'));
  expect(table.getAllByText('无成交')).toHaveLength(6);
  expect(table.getAllByText('部分减仓')).toHaveLength(2);
  fireEvent.click(within(screen.getByLabelText('个人研究详情')).getByText('开发段'));
  expect(screen.getByText('本段没有可核验的加仓或部分减仓。')).toBeVisible();
  expect(screen.getByText('缺成交价')).toBeVisible();
  expect(screen.queryByText('-23.41')).toBeNull();
  fireEvent.click(screen.getByText('查看原策略 R5'));
  await screen.findByText('探索模拟');
  expect(commands()).toHaveLength(0);
});

it('前向成本随所选账户切换，旧画像不能发起新实验', async () => {
  request.mockResolvedValueOnce({...snapshot, jobs: [{...job, revision: 2}], validation: {...validation, reports: [
    {...observed, main: {...main, costs}}, {...pair, main: {...main, costs: {reason: '缺少成交持仓'}}},
  ]}});
  render(<PersonalResearch />);
  await screen.findByText('探索模拟');
  expect(screen.queryByText('验证小额调仓')).toBeNull();
  fireEvent.click(screen.getByText('持续验证'));
  expect(screen.getByText(/峰值 18.00%/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: /P21 R5/}));
  expect(screen.getByText('缺少成交持仓')).toBeVisible();
  expect(screen.queryByText(/峰值 18.00%/)).toBeNull();
});

const costJob = {...job, kind: 'COST', parent: null, costParent: 3};
const pending = {...snapshot, jobs: [costJob], accounts: [master], validation: {...validation, reports: [observed]}};
const trial = {...primary, cash: 10000, capital: 10000, positions: {}, crossPlan: master.crossPlan,
  crossTargets: master.crossTargets, costTrial: {parent: 3, threshold: .005, firstDay: job.day}};
const watching = {id: 21, peer: 22, job: 5, name: '小额调仓对照', days: 0, firstDay: job.day, costParent: 3,
  verdict: 'COST', reason: '等待首次收盘'};
const paired = {...pending, accounts: [master, trial, {...trial, id: 22, control: true}, {...primary, job: 7, id: 24}],
  validation: {...validation, reports: [observed, watching]}};

it('开户只提交所选成本研究与画像，直达本组空仓计划且不加入组合', async () => {
  request.mockResolvedValueOnce(pending).mockResolvedValueOnce({job: 5, rows: []})
    .mockResolvedValueOnce({jobId: 5}).mockResolvedValueOnce(paired);
  render(<PersonalResearch />);
  fireEvent.click(await screen.findByText('开启配对模拟'));
  expect(await screen.findByText('等待首次收盘')).toBeVisible();
  expect(commands()).toEqual([{mode: 'personalResearch', version: 1, researchJob: 5,
    personal: {operation: 'START_COST', revision: 3}}]);
  expect(screen.getByText('实验 P21 · 原规则 P22')).toBeVisible();
  expect(screen.getAllByText('现金 10,000.00 元')).toHaveLength(2);
  expect(within(screen.getByLabelText('配对开盘目标')).getAllByText('25.00%')).toHaveLength(2);
  expect(screen.queryByLabelText('小额调仓影响')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '统一组合'}));
  expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  expect(screen.getByLabelText(/P24/)).toBeVisible();
});

it('已开户成本研究复用配对，展示窗口盈亏差、逐股影响与两边实际成交', async () => {
  const effect = {...experiment, openingGap: 10, endingGap: -13.41, different: 1, repeated: 1, reviewed: 1,
    series: [[job.day, -.006, -.003659, -.0017]], stocks: [{code: '600123', amount: -28.41}],
    receivable: 0, residual: 0, decisions: [{...decision, filled: 0, controlFilled: 100, repeated: true}]};
  request.mockResolvedValueOnce({...paired, validation: {...validation, reports: [observed,
    {...pair, costParent: 3, firstDay: job.day, verdict: 'COST', experiment: effect,
      main: {...main, exposure: .68, deviation: .03}, control: {...main, exposure: .69, pnl: -36.59, net: -.003659}}]}});
  render(<PersonalResearch />);
  fireEvent.click(await screen.findByText('查看前向对照'));
  expect(screen.queryByText('开启配对模拟')).toBeNull();
  expect(screen.getByText('期初权益差 +10.00 元')).toBeVisible();
  expect(within(screen.getByLabelText('小额调仓影响')).getByText('-23.41')).toBeVisible();
  expect(screen.getByText('前向模拟 · 收盘扣费收益')).toBeVisible();
  expect(screen.getByText('相对少赚或多亏')).toHaveTextContent('-28.41');
  expect(screen.getByText('原规则收益')).toBeVisible();
  expect(screen.getByText('略过小额加仓 · 再次触发')).toBeVisible();
  const cells = within(screen.getByLabelText('小额调仓逐笔判断')).getAllByRole('cell');
  expect(cells.slice(-3, -1).map(c => c.textContent)).toEqual(['0', '100']);
  fireEvent.click(screen.getByRole('button', {name: /P23 统一模拟组合/}));
  expect(screen.queryByLabelText('开盘调仓判断')).toBeNull();
  expect(commands()).toHaveLength(0);
});

it('旧画像不可开户，配对缺失时不展示另一账户的收益', async () => {
  request.mockResolvedValueOnce({...pending, jobs: [{...costJob, revision: 2}], validation: {...validation, reports: [
    {...watching, peer: null, verdict: 'INCOMPLETE', reason: '缺少相同画像的配对账户'},
  ]}});
  render(<PersonalResearch />);
  await screen.findByText('查看原策略 R3');
  expect(screen.queryByText('开启配对模拟')).toBeNull();
  fireEvent.click(screen.getByText('持续验证'));
  expect(screen.getByText('缺少同画像的配对账户，暂不比较。')).toBeVisible();
  expect(screen.queryByLabelText('配对收盘表现')).toBeNull();
});
