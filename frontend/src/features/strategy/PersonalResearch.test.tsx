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
