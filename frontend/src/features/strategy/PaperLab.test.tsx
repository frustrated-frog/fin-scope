import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { useState } from 'react';
import { PaperLab, PaperTrace, usePaperCatalog } from './PaperLab';

test('benchmark gaps disconnect the line without resetting the scale or changing account equity', () => {
  const points = [100, null, 101, 102].map((benchmark, i) => ({
    at: '2026-12-' + (21 + i), equity: 100 + i, benchmark,
    ...(i === 2 ? { recordedBenchmark: 100 } : {}),
  }));
  const { container } = render(<PaperTrace capital={100} points={points} benchmarkLabel="沪深 300"/>);
  expect(screen.getByText('缺少基准收盘的日期留空')).toBeInTheDocument();
  expect(screen.getByText('部分基准已按同日收盘复核')).toBeInTheDocument();
  const path = container.querySelector('.quant-benchmark-path')?.getAttribute('d');
  expect(path?.match(/[ML]/g)).toEqual(['M', 'M', 'L']);
  expect(path).toMatch(/^M50,126/);
  expect(container.querySelector('.quant-strategy-path')?.getAttribute('d')?.match(/[ML]/g)).toEqual(['M', 'L', 'L', 'L']);
});

test('research freezes the requested pool and leaves deployment to the user', async () => {
  const endpoint = '/api/quant/paper/versions';
  const creates: unknown[] = [];
  const posts: string[] = [];
  const spec = {
    capital: 24000, codes: ['600000'], source: '自选股', origin: '学习实验',
    rule: { name: '测试动量', hypothesis: '观察短窗动量', slots: 1, entry: .01, exit: -.01,
      terms: [{ feature: 'momentum', window: 5, weight: 1 }] }
  };
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    if (options?.method === 'POST') {
      posts.push(String(url));
      creates.push(JSON.parse(options.body));
      return apiResponse({ id: 7 });
    }
    if (String(url) === endpoint) {
      return apiResponse(creates.length ? [{ id: 7, spec }] : []);
    }
    return apiResponse({ history: { curve: [], fees: 0, fills: 0 }, daily: [], days: [], points: [] });
  }));

  const user = userEvent.setup();
  function Lab() {
    const catalog = usePaperCatalog();
    const [id, setId] = useState<number>();
    return <PaperLab key={id ?? 'new'} seed={{hypothesis: '', factorCode: 'MOMENTUM'}} initialId={id}
      catalog={catalog} onExperiment={setId} onAccount={vi.fn()} onBrowse={vi.fn()} onCompare={vi.fn()} />;
  }
  render(<Lab />);
  await user.selectOptions(screen.getByLabelText('策略引擎'), 'rules');
  await user.type(screen.getByLabelText('每个账户的初始本金（元）'), '24000');
  await user.selectOptions(screen.getByLabelText('实验股票池'), 'WATCHLIST');
  const option = screen.getByRole('checkbox', { name: '回测完成后自动启动模拟账户' });
  expect(option).toBeChecked();
  await user.click(option);
  await user.click(screen.getByRole('button', { name: 'AI 编写规则并回测' }));
  expect(await screen.findByRole('button', { name: '启动模拟' })).toBeEnabled();
  expect(creates).toEqual([{ hypothesis: '', autoStart: false, factorCode: 'MOMENTUM', capital: 24000, pool: 'WATCHLIST' }]);
  expect(posts).toEqual([endpoint]);
});

test('模拟开盘计划按未成交目标估算金额，处理后隐藏计划', async () => {
  const rule = { name: '小本金组合', hypothesis: '检验单席预算', terms: [], entry: .01, exit: 0, slots: 3 };
  const spec = { capital: 10000, codes: [], source: '逐日股票池', pool: 'COHORT', origin: '', rule };
  const detail = { stockNames: { '600000': '目标甲' }, history: { curve: [], fills: 0, fees: 0 },
    daily: [], days: [], day: '', points: [] };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => apiResponse(url.includes('/performance-ledger?')
    ? { state: 'INSUFFICIENT_CLOSES', dates: [] } : detail)));
  const account = (consumed: boolean) => {
    const book = { equity: 10000, cash: 10000, realized: 0, fees: 0, fills: 0, positions: {},
      crossTargets: { '600000': .95 / 3 }, crossPlan: { day: '2026-12-14', asOf: '2026-12-11',
        frozen: '2026-12-12T15:20:13+08:00', targetExecution: true, consumed } };
    const catalog = { rows: [{ id: 47, spec, book, started: '2026-12-12', lifecycle: 'RUNNING' as const }],
      error: '', loading: false, refresh: vi.fn() };
    return <PaperLab accountsOnly catalog={catalog} onExperiment={vi.fn()} onAccount={vi.fn()}
      onBrowse={vi.fn()} onCompare={vi.fn()} />;
  };
  const view = render(account(false));
  const plan = within(await screen.findByRole('region', { name: '模拟开盘计划' }));
  expect(plan.getByText(/目标甲/)).toBeVisible();
  expect(plan.getByText('0 股')).toBeVisible();
  expect(plan.getByText('31.67%')).toBeVisible();
  expect(plan.getByText('3,166.67')).toBeVisible();
  expect(plan.getByText('建仓')).toBeVisible();
  view.rerender(account(true));
  expect(screen.queryByRole('region', { name: '模拟开盘计划' })).toBeNull();
});

test('分钟账户把待核行情和普通漏跑分列，只有原始回执显示观察价', async () => {
  const date = '2026-12-18';
  const rule = { name: '动量', hypothesis: '短窗动量', terms: [], entry: .01, exit: 0, slots: 1 };
  const spec = { capital: 20000, codes: ['600000'], source: '自选股', pool: 'WATCHLIST', origin: '', rule };
  const book = { equity: 20000, cash: 20000, realized: 0, fees: 0, fills: 0, positions: {} };
  const detail = { stockNames: { '600000': '证券甲' }, history: { curve: [], fills: 0, fees: 0 },
    daily: [], days: [], day: '', points: [], executionHealth: {
      date, due: 2, executed: 0, actionWaitTimes: ['09:40'], days: [
        { date, missed: 2, missingTimes: ['09:35','09:40'], actionWaitTimes: ['09:40'],
          lastActionGap: { at: date + 'T09:40:00+08:00', captured: date + 'T09:40:04+08:00', prices: { '600000': 10.1 } } },
        { date: '2026-12-17', missed: 1, missingTimes: ['15:00'], actionWaitTimes: ['15:00'] },
      ],
    } };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => apiResponse(url.includes('/performance-ledger?')
    ? { state: 'INSUFFICIENT_CLOSES', dates: [] } : detail)));
  const catalog = { rows: [{ id: 3, spec, book, started: '2026-12-17T10:00:00' }], error: '', loading: false, refresh: vi.fn() };
  render(<PaperLab accountsOnly catalog={catalog} onExperiment={vi.fn()} onAccount={vi.fn()}
    onBrowse={vi.fn()} onCompare={vi.fn()} />);
  await userEvent.click(await screen.findByText('查看近七天漏跑时点'));
  expect(screen.getByText(/2026-12-18 · 公司行为待核验 1 次 · 09:40/)).toBeVisible();
  expect(screen.getByText(/到期时点未执行 1 次 · 09:35/)).toBeVisible();
  expect(screen.getByText(/2026-12-17 · 公司行为待核验 1 次 · 15:00/)).toBeVisible();
  expect(screen.getByText(/仅供观察，未计入净值/)).toHaveTextContent('证券甲 10.10');
});

test('account holdings, replay and a saved review display names for an existing experiment', async () => {
  const code = '000823';
  const at = '2026-11-25T10:30:00';
  const rule = { name: '动量', hypothesis: '短窗动量', terms: [], entry: .01, exit: 0, slots: 1 };
  const spec = { capital: 20000, codes: [code], source: '自选股', pool: 'WATCHLIST', origin: '', rule };
  const book = { equity: 20000, cash: 19000, realized: 0, fees: 0, fills: 1,
    positions: { [code]: { lots: [[at, 100] as [string, number]], cost: 1000, price: 10 } } };
  const detail = { stockNames: { [code]: '超声电子' }, history: { curve: [], fills: 0, fees: 0 },
    daily: [], days: [at.slice(0, 10)], day: at.slice(0, 10), review: { at, model: 'test', text: '持有000823.SZ。' },
    points: [{ at, equity: 20000, reason: '已检查', holdings: { [code]: 100 }, scores: { [code]: .02 },
      events: [{ action: '成交', side: 'BUY', code, score: .02, rank: 1, reason: '达到阈值', available: at }] }] };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => apiResponse(url.includes('/performance-ledger?')
    ? { state: 'INSUFFICIENT_CLOSES', dates: [at.slice(0, 10)] } : detail)));
  const catalog = { rows: [{ id: 1, spec, book, started: at }], error: '', loading: false, refresh: vi.fn() };
  const { container } = render(<PaperLab accountsOnly catalog={catalog} onExperiment={vi.fn()} onAccount={vi.fn()}
    onBrowse={vi.fn()} onCompare={vi.fn()} />);
  const event = await screen.findByText('成交 · 超声电子');
  const portfolio = within(screen.getByRole('region', { name: '最新持仓配置与累计绩效' }));
  expect(portfolio.getByRole('heading', { name: '最新持仓配置与累计绩效' })).toBeVisible();
  expect(portfolio.getByRole('heading', { name: '当前投资组合' })).toBeVisible();
  expect(portfolio.getByRole('list', { name: '持仓权重' })).toBeVisible();
  expect(await screen.findByText(/目前有 1 个有效收盘日/)).toBeVisible();
  expect(screen.queryByText('模拟净值的风险暴露')).not.toBeInTheDocument();
  await userEvent.click(event);
  expect(container.querySelector('.paper-decision-title')).toHaveTextContent('买入 超声电子');
  expect(screen.getByRole('region', { name: '信号与执行流水' })).toHaveTextContent('买入 超声电子');
  expect(screen.getByText('持有超声电子。')).toBeVisible();
  expect(container.querySelector('.paper-position b')).toHaveTextContent('超声电子');
  expect(container.querySelector('.paper-scores')).toHaveTextContent('超声电子');
  expect(container).not.toHaveTextContent(code);
});

test('queues a Codex strategy without a handwritten hypothesis and returns to its task list', async () => {
  const requests: { url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    requests.push({ url: String(url), body: JSON.parse(options.body) });
    return apiResponse({ jobId: 42 });
  }));
  const browse = vi.fn();
  const user = userEvent.setup();
  render(<PaperLab seed={{ hypothesis: '' }} catalog={{rows: [], loading: false, error: '', refresh: vi.fn()}}
    onBrowse={browse} onExperiment={vi.fn()} onAccount={vi.fn()} onCompare={vi.fn()}/>);
  expect(screen.getByLabelText('策略引擎')).toHaveValue('codex');
  await user.type(screen.getByLabelText('每个账户的初始本金（元）'), '25000');
  await user.click(screen.getByLabelText(/满五个模拟交易日/));
  await user.click(screen.getByRole('button', {name: '提交 Codex 研究'}));
  expect(requests).toEqual([{url: '/api/quant/paper/versions/jobs?autoIterate=true',
    body: {hypothesis: '', capital: 25000, pool: 'DISCOVERY', autoStart: true}}]);
  expect(browse).toHaveBeenCalledOnce();
});

test('starts a dated Ridge comparison with the specified capital and deployment choice', async () => {
  const fetcher = vi.fn(async () => apiResponse({ jobId: 43 }));
  vi.stubGlobal('fetch', fetcher);
  const user = userEvent.setup();
  render(<PaperLab seed={{ hypothesis: '' }} catalog={{rows: [], loading: false, error: '', refresh: vi.fn()}}
    onBrowse={vi.fn()} onExperiment={vi.fn()} onAccount={vi.fn()} onCompare={vi.fn()}/>);
  await user.selectOptions(screen.getByLabelText('策略引擎'), 'ridge');
  expect(screen.getByLabelText('实验股票池')).toBeDisabled();
  await user.type(screen.getByLabelText('每个账户的初始本金（元）'), '10000');
  await user.click(screen.getByLabelText('回测完成后自动启动模拟账户'));
  await user.click(screen.getByRole('button', { name: '训练 Ridge 并对照回测' }));
  expect(fetcher).toHaveBeenCalledWith('/api/quant/paper/versions/jobs/ridge', expect.objectContaining({
    method: 'POST', body: JSON.stringify({ autoStart: false, capital: 10000 }),
  }));
});

test('submits the library selection with explicit liquidity units and a separate deployment choice', async () => {
  const requests: Array<{url:string; body:unknown}> = [];
  vi.stubGlobal('fetch', vi.fn(async (url, options) => {
    requests.push({url:String(url), body:JSON.parse(options.body)});
    return apiResponse({jobId:44});
  }));
  const browse = vi.fn();
  const user = userEvent.setup();
  render(<PaperLab seed={{hypothesis:'', classic:'REVERSION'}} catalog={{rows:[], loading:false, error:'', refresh:vi.fn()}}
    onBrowse={browse} onCompare={vi.fn()} onExperiment={vi.fn()} onAccount={vi.fn()}/>);
  expect(screen.getByLabelText('策略类型')).toHaveValue('REVERSION');
  expect(screen.getByLabelText('回测完成后自动启动模拟账户')).not.toBeChecked();
  await user.type(screen.getByLabelText('每个账户的初始本金（元）'), '10000');
  await user.click(screen.getByRole('button',{name:/研究股票池/}));
  const turnover = screen.getByLabelText(/最低平均成交额估算/);
  await user.clear(turnover);
  await user.type(turnover, '25');
  await user.click(screen.getByRole('button',{name:/组合仓位/}));
  await user.selectOptions(screen.getByLabelText('权重分配'), 'RISK_PARITY');
  fireEvent.change(screen.getByLabelText('回测开始日'), {target:{value:'2026-10-08'}});
  fireEvent.change(screen.getByLabelText('回测结束日'), {target:{value:'2026-11-26'}});
  await user.click(screen.getByText('风险设置'));
  fireEvent.change(screen.getByLabelText('个股成本止损（%）'), {target:{value:'8'}});
  await user.click(screen.getByRole('button', {name:'运行经典策略回测'}));
  expect(requests).toEqual([{url:'/api/quant/paper/versions/jobs/classic', body:expect.objectContaining({
    capital:10000, autoStart:false, startDate:'2026-10-08', endDate:'2026-11-26',
    recipe:expect.objectContaining({family:'REVERSION', allocation:'RISK_PARITY', minTurnover:250000, stopLoss:.08}),
  })}]);
  expect(browse).toHaveBeenCalledOnce();
});
