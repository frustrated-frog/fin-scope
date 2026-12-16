import { fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import MarketLiveView from './MarketLiveView';
import { slot, wall, type Panel, type Row } from './live';

const industry: Row = { code: 'bk_881162', name: '通信服务', moves: [0, .2, .28, null, null], daily: -.08,
  price: 2296, amount: 482000000, multiple: 3.03, rank: 20, before: 30, phase: '启动', counterpart: null,
  excess: .26, upBefore: null, upNow: null };
const stock = { ...industry, name: '样本股', code: 'hs_600001', rank: null, before: null, multiple: null, amount: null };
const panel: Panel = { day: '2026-12-16', target: '15:00', asOf: '15:00', sampledAt: '2026-12-16T15:00:10',
  span: 5, session: '已收盘', ranked: 90, sources: [{ name: '行业分时', expected: 2, ready: 1, oldest: '14:59',
    newest: '15:00', missing: ['bk_881121'] }], rows: [industry, stock],
  signals: [{ ...industry, time: '14:31', phase: '启动', move: .28 }], warnings: [] };

function serve(payload: Panel = panel, extras: Record<string, unknown> = {}, stale = false) {
  const request = vi.fn(async (path: string) => {
    const url = new URL(path, 'http://127.0.0.1');
    const view = extras[url.pathname.split('/').pop()!];
    const data = view ? { ...payload, sampledAt: stale ? '2026-12-16T15:01:10' : panel.sampledAt, value: view } : url.search ? { ...payload, span: Number(url.searchParams.get('span')),
      asOf: url.searchParams.get('minute') === '871' ? '14:31' : payload.asOf } : {
      code: url.pathname.split('/').pop(), day: payload.day, previous: 2298,
      times: ['14:30', '14:31', '15:00'], prices: [2289, 2296, 2300], amounts: [null, 0, 5000000] };
    return { ok: true, text: async () => JSON.stringify({ success: true, code: 'OK', data,
      message: '', traceId: 'live', timestamp: payload.day }) };
  });
  vi.stubGlobal('fetch', request);
  return request;
}

it('links the feed to an exact earlier minute and follows the user back to the close', async () => {
  const request = serve();
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: /14:31 通信服务/ }));
  expect(await screen.findByText('回看')).toBeVisible();
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '14:31');
  expect(request.mock.calls.some(([path]) => path === '/api/market-live?span=5&minute=871')).toBe(true);
  const svg = await screen.findByRole('img', { name: /通信服务/ });
  expect(svg.querySelectorAll('circle')).toHaveLength(1);
  expect(screen.getByText('分钟成交 0 元')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '1 分钟' }));
  expect(await screen.findByRole('button', { name: '1 分钟' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('0.00', { selector: 'td' })).toBeVisible();
  expect(screen.getByText(/缺少配对的涨跌家数/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: '返回最新' }));
  expect(await screen.findByText('已收盘')).toBeVisible();
  expect(screen.getByRole('slider')).toHaveValue('240');
});

it('labels an offline replay without claiming current source coverage or a new quote time', async () => {
  serve({ ...panel, session: '本地回放', sources: [], warnings: ['交易日历暂不可用'] });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={1} />);
  expect(await screen.findByText('本地回放')).toBeVisible();
  await user.click(screen.getByRole('button', { name: /行情源 离线/ }));
  expect(screen.getByText(/缓存读取于/)).toHaveTextContent('行情截至 2026-12-16 15:00');
  expect(screen.queryByText(/采集发起于/)).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('交易日历暂不可用');
});

it('distinguishes partial coverage and delays and loads only the selected stock', async () => {
  const request = serve({ ...panel, session: '交易中', asOf: '14:59' });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={1} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('落后目标 1 分钟');
  await user.click(screen.getByRole('button', { name: /行情源 1\/2/ }));
  expect(screen.getByText(/最慢落后 1 分钟/)).toHaveTextContent('881121');
  expect(request.mock.calls.every(([path]) => !path.includes('600001'))).toBe(true);
  await user.click(within(screen.getByRole('navigation', { name: '行情范围' })).getByRole('button', { name: '自选' }));
  expect(screen.getByRole('heading', { name: '样本股' })).toBeVisible();
  expect(request.mock.calls.some(([path]) => path.endsWith('/hs_600001'))).toBe(true);
  await user.type(screen.getByRole('searchbox'), '不存在');
  expect(screen.getByText('没有符合条件的标的。')).toBeVisible();
});

it('reveals the whole wave at its observation time and restores the full industry matrix', async () => {
  const second = { ...industry, name: '半导体', code: 'bk_881121' };
  const third = { ...industry, name: '电池', code: 'bk_881281' };
  serve({ ...panel, rows: [industry, second, third], signals: [
    { ...panel.signals[0], phase: '急升', related: [second.code] }
  ] });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: /2 个行业同向/ }));
  expect(await screen.findByRole('button', { name: '半导体' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '电池' })).toBeNull();
  await user.click(screen.getByRole('button', { name: /查看全部行业/ }));
  expect(screen.getByRole('button', { name: '电池' })).toBeVisible();
});

it('skips the break and debounces replay scrubbing', async () => {
  expect(slot(690)).toEqual(120);
  expect(wall(121)).toEqual(781);
  const request = serve();
  render(<MarketLiveView refreshRevision={1} />);
  const slider = await screen.findByRole('slider');
  fireEvent.change(slider, { target: { value: '120' } });
  fireEvent.change(slider, { target: { value: '121' } });
  await waitFor(() => expect(request.mock.calls.some(([path]) => path.endsWith('minute=781'))).toBe(true));
  expect(request.mock.calls.every(([path]) => !path.includes('minute=690'))).toBe(true);
});

const market = { minute: 900, benchmark: .18, median: -.29, count: 90, up: 24, down: 66,
  leading: -.36, rest: -.21, leaders: 22, split: true };
const structure = { current: market, splits: [{ ...market, minute: 575 }],
  contrasts: [{ code: industry.code, kind: '逆势走强', move: .28, evidence: [-.29] }],
  windows: { ends: [895, 900], totals: [5000, 6000], shares: [{ code: industry.code, percent: [.93, 2.75] }] },
  sessions: null };

it('loads paired comparisons only when requested and replays an earlier split', async () => {
  const request = serve(panel, { structure });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '成交迁移' }));
  expect(await screen.findByText('+1.82')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '上午与午后' }));
  expect(screen.getByText(/午后至少需要/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: '背离探测' }));
  expect(await screen.findByText('逆势走强')).toBeVisible();
  expect(request.mock.calls.filter(([path]) => path.includes('/structure'))).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: '09:35' }));
  expect(request.mock.calls.some(([path]) => path.endsWith('minute=575'))).toBe(true);
});

it('filters and pages first triggers, then opens the exact instrument and observation time', async () => {
  const tracking = { page: 1, pages: 2, total: 51, counts: { REVERSED: 51 }, phases: ['启动'],
    rows: [{ ...industry, minute: 871, move: .28, state: 'REVERSED', five: { move: -.16, excess: -.12 },
      fifteen: { move: -.25, excess: -.09 }, close: { move: -.31, excess: -.06 } }] };
  const request = serve(panel, { tracking });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '异动追踪' }));
  await user.click(await screen.findByRole('button', { name: '反向变化 51' }));
  await user.click(await screen.findByRole('button', { name: '下一页' }));
  expect(request.mock.calls.some(([p]) => p.includes('page=2') && p.includes('state=REVERSED'))).toBe(true);
  expect(await screen.findByText('-0.12')).toBeVisible();
  await user.click(await screen.findByRole('button', { name: '14:31 通信服务 回看' }));
  expect(await screen.findByRole('heading', { name: '通信服务' })).toBeVisible();
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '14:31');
});

it('shows per-field sample sizes and requests a direction-matched baseline', async () => {
  const history = { days: 15, minimum: 10, benchmark: .3, rows: [{ code: industry.code,
    move: { value: .0023, count: 11, percentile: 96 }, amount: { value: 12000, count: 8, percentile: null },
    rank: null, streak: null }] };
  const request = serve(panel, { history });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '历史异常' }));
  expect(await screen.findByText('P96.0 · 11日')).toBeVisible();
  expect(screen.getByText('— · 8日')).toBeVisible();
  expect(screen.getByText('+0.0023%')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '沪深 300 同方向' }));
  expect(request.mock.calls.some(([path]) => path.endsWith('sameSide=true'))).toBe(true);
});

it('never merges different capture batches', async () => {
  const request = serve(panel, { structure }, true);
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '背离探测' }));
  expect(await screen.findByText(/行情批次已变化/)).toBeVisible();
  expect(screen.queryByText('逆势走强')).toBeNull();
  await waitFor(() => expect(request.mock.calls.filter(([path]) => path === '/api/market-live?span=5')).toHaveLength(2));
});

const newsLink = {
  mention: { code: industry.code, name: industry.name, topic: '通信服务', evidence: '行业名称' },
  timing: 'OVERLAP', prior: null, next: { minute: 871, phase: '启动', move: .28 },
  before: { move: .1, excess: .05 }, five: { move: .21, excess: .15 },
  fifteen: { move: -.18, excess: -.06 }, thirty: null,
  history: { count: 2, minimum: 5, up: null, median: null, excess: null },
};
const story = {
  id: 'example', source: '来源甲', title: '通信服务行业动态', url: 'https://example.org/story',
  kind: '产业及公司', published: '2026-12-16T14:10', seen: '2026-12-16T14:29:31',
  visible: '2026-12-16T14:29:31', anchor: 869, links: [newsLink],
  comparison: { count: 90, up: 5, down: 85, median: -.7, peers: [{ code: 'bk_1', name: '对照行业', move: -.65 }] },
};
const reports = { scanned: 15, truncated: false, stories: [
  { ...story, id: 'late', title: '通信服务晚到快讯', visible: '2026-12-16T14:45:21', anchor: 885, url: 'javascript:alert(1)' },
  story,
] };

it('uses local availability for a trigger lookback, shows overlap and links back to the exact minute', async () => {
  const tracking = { page: 1, pages: 1, total: 1, counts: { REVERSED: 1 }, phases: ['启动'],
    rows: [{ ...industry, minute: 871, move: .28, state: 'REVERSED', five: null, fifteen: null, close: null }] };
  const request = serve(panel, { tracking, news: reports });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '异动追踪' }));
  expect(request.mock.calls.every(([p]) => !p.includes('/market-live/news'))).toBe(true);
  await user.click(await screen.findByRole('button', { name: '14:31 通信服务 近30分钟消息' }));
  expect(await screen.findByRole('heading', { name: story.title })).toBeVisible();
  expect(screen.queryByText('通信服务晚到快讯')).toBeNull();
  expect(screen.getByText(/消息较晚收录/)).toBeVisible();
  expect(screen.getByText('方向反转')).toBeVisible();
  expect(screen.getByText(/有效样本 2/)).toBeVisible();
  expect(screen.getByRole('navigation', { name: '关联行业对照' })).toHaveTextContent('对照行业 -0.65%');
  expect(screen.getByRole('link', { name: /查看原文/ })).toHaveAttribute('href', story.url);
  await user.click(screen.getByRole('button', { name: /14:31 启动/ }));
  expect(await screen.findByRole('heading', { name: '通信服务' })).toBeVisible();
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '14:31');
});

it('filters headline timing, ignores unsafe URLs, and changes the linked instrument without another fetch', async () => {
  const peer = { ...newsLink, timing: 'QUIET', mention: { ...newsLink.mention, code: stock.code, name: stock.name } };
  const request = serve(panel, { news: { ...reports, stories: [{ ...reports.stories[0], links: [newsLink, peer] }] } });
  const user = userEvent.setup();
  render(<MarketLiveView refreshRevision={0} />);
  await user.click(await screen.findByRole('button', { name: '消息联动' }));
  const linked = await screen.findByRole('navigation', { name: '消息关联标的' });
  await user.click(within(linked).getByRole('button', { name: /样本股/ }));
  expect(screen.queryByRole('link', { name: /查看原文/ })).toBeNull();
  expect(screen.getByRole('heading', { name: '样本股 · 价格反应' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: '消息在先' }));
  expect(screen.getByText(/没有符合条件的首版标题/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: '同期' }));
  expect(screen.getByRole('heading', { name: '通信服务 · 价格反应' })).toBeVisible();
  expect(request.mock.calls.filter(([p]) => p.includes('/market-live/news'))).toHaveLength(1);
});
