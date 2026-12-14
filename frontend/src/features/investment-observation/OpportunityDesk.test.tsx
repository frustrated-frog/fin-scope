import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { InvestmentObservationView } from './InvestmentObservationView';
import { OpportunityDesk } from './OpportunityDesk';
import { companies, matches, researchDraft, type Lead, type Study } from './opportunityModel';

const row: Lead = {
  id: 31, code: '601234.SH', name: '示例公司', title: '示例公司签订采购合同', subtype: 'CONTRACT_SIGNED',
  publishedAt: '2026-12-10T16:01', registeredAt: '2026-12-10T16:05', capturedAt: '2026-12-10T16:02',
  relation: '事件主体。', backfill: false, watched: true, followed: false, sameWindow: 2,
  firstSession: '2026-12-11', lastSession: '2026-12-11', sessions: 1, failed: false, beforePp: -2.4,
  relativePp: 2.8, volumeRatio: 1.5, sector: { name: '设备', membershipDate: '2026-12-10', date: '2026-12-11',
    return5d: 3.1, excess5d: .4, netInflow: -100000000 }, scan: { date: '2026-12-10', rank: 7, admitted: true },
};
const other = { ...row, name: '其他公司', code: '000111.SZ', title: '回购方案', subtype: 'REPURCHASE_PLAN',
  id: 24, sector: null, watched: false, relativePp: -3 };
const board = { from: '2026-12-06', asOf: '2026-12-12T07:00', revision: 19, truncated: false,
  leads: [other, row, { ...row, id: 33, title: '正式中标', subtype: 'CONTRACT_AWARDED', publishedAt: '2026-12-10T15:02' }] };

function study(path: string): Study {
  const url = new URL(path, 'http://localhost');
  const id = Number(url.pathname.split('/').slice(-2)[0]);
  const p = url.searchParams;
  const costBp = Number(p.get('costBp'));
  const net = 1.2 - costBp / 100;
  return { id, subtype: board.leads.find(item => item.id === id)!.subtype, costBp, exit: Number(p.get('exit')),
    afternoon: p.get('afternoon') === 'true', isolated: p.get('isolated') === 'true',
    from: '2026-06-13', asOf: row.publishedAt, total: 10, repeats: 2, mixed: 0, late: 3, missing: 1, pending: 1,
    included: 3, dates: 3, positiveDates: 3, meanFullPp: 3, meanNetPp: net, meanNetPct: net + 1, meanIndexPct: 1,
    medianNetPp: net, daily: [1, 2, 3].map(n => ({ entryDate: '2026-12-0' + n, exitDate: '2026-12-0' + (n + 4),
      samples: 1, fullPp: 3, netPct: net + 1, netPp: net, indexPct: 1,
      examples: [{ id: n, name: '样本' + n, code: '600000.SH', netPct: net + 1, netPp: net }] })),
  };
}

function mount() {
  const props = { onOpen: vi.fn(), onRevision: vi.fn(), onResearch: vi.fn(), revision: 0 };
  render(<OpportunityDesk {...props} />);
  return props;
}

test('keeps grouped disclosures independently selectable and transfers the exact cost scenario', async () => {
  const requests = vi.fn(async (path: string) => apiResponse(path.includes('/study?') ? study(path) : board));
  vi.stubGlobal('fetch', requests);
  const props = mount();
  expect(await screen.findByText(row.title)).toBeVisible();
  expect(props.onRevision).toHaveBeenCalledWith(19);
  expect(within(screen.getByLabelText('候选公司')).getAllByRole('button', { pressed: true })).toHaveLength(1);
  await userEvent.selectOptions(screen.getByLabelText('切换同股事项'), '33');
  expect(screen.getByRole('heading', { name: '正式中标' })).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('首日信息截止'), 'late');
  await userEvent.selectOptions(screen.getByLabelText('结束窗口'), '3');
  await userEvent.selectOptions(screen.getByLabelText('假设往返成本'), '50');
  await userEvent.click(screen.getByLabelText('剔除同股共现'));
  await userEvent.click(await screen.findByRole('button', { name: /2026-12-01 · 全窗口/ }));
  await userEvent.click(screen.getByRole('button', { name: /样本1 / }));
  expect(props.onOpen).toHaveBeenCalledWith(1);
  await userEvent.click(screen.getByRole('button', { name: /带入研究/ }));
  expect(props.onResearch.mock.calls[0][0]).toContain('14:45前已知、剔除共现事项，首日收盘至T+3收盘、往返50bp');
  expect(props.onResearch.mock.calls[0][0]).toContain('+0.70 pp');
  expect(requests.mock.calls.filter(([url]) => url.includes('opportunities?days='))).toHaveLength(1);
});

test('search, independent filters and empty results do not remove adverse evidence', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => apiResponse(path.includes('/study?') ? study(path) : board)));
  mount();
  await userEvent.click(await screen.findByRole('button', { name: /反向线索 1/ }));
  expect(screen.getByText(other.title)).toBeVisible();
  expect(screen.queryByText(row.title)).toBeNull();
  await userEvent.type(screen.getByLabelText('查找机会'), '设备');
  expect(screen.getByText(/范围内暂无匹配/)).toBeVisible();
  await userEvent.click(screen.getByText('清空筛选'));
  await userEvent.click(screen.getByRole('button', { name: /强行业 · 股价滞后 1/ }));
  expect(screen.getByText(/1 家 \/ 2 条/)).toBeVisible();
  expect(screen.getByText(/采购额不能直接/)).toBeVisible();
});

test('rejects a mismatched history response, permits retry and suppresses tiny samples', async () => {
  let retry = false;
  vi.stubGlobal('fetch', vi.fn(async (path: string) => apiResponse(!path.includes('/study?') ? board :
    { ...study(path), id: retry ? row.id : 999, dates: 2 })));
  mount();
  expect(await screen.findByRole('alert')).toHaveTextContent('对照样本或计算条件不一致');
  retry = true;
  await userEvent.click(screen.getByText('重试对照'));
  expect(await screen.findByText(/完整样本覆盖不足/)).toBeVisible();
  expect(screen.queryByText('全窗口未扣费')).toBeNull();
});

test('failed quotes cannot classify strength, delayed prices distinguish waiting and missing', () => {
  expect(matches(row, 'active', board.asOf)).toBe(true);
  expect(matches({ ...row, failed: true }, 'active', board.asOf)).toBe(false);
  expect(matches({ ...row, sector: null }, 'lag', board.asOf)).toBe(false);
  expect(matches({ ...row, sessions: 0 }, 'waiting', '2026-12-11T14:59:59')).toBe(true);
  expect(matches({ ...row, sessions: 0 }, 'waiting', '2026-12-11T15:00:00')).toBe(false);
  const text = researchDraft({ ...row, failed: true, backfill: true }, board.asOf);
  expect(text).toContain('历史补录');
  expect(text).not.toContain('+2.80');
  expect(text).not.toContain('。。');
  expect(companies([other, row], 'evidence')[0][0].id).toEqual(31);
});

test('keeps generic self-selected disclosures available without pooling unlike events', async () => {
  const fetch = vi.fn(async () => apiResponse({ ...board, leads: [{ ...row, subtype: 'DIRECT_COMPANY_ACTION' }] }));
  vi.stubGlobal('fetch', fetch);
  const props = mount();
  expect(await screen.findByText(/缺少统一子类/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  await userEvent.click(screen.getByText(/原文与跟踪/));
  expect(props.onOpen).toHaveBeenCalledWith(row.id);
});

test('accessible from investment observation, opening the tab loads the read-only scan on demand', async () => {
  const fetch = vi.fn(async (url: string) => {
    if (url.includes('/opportunities?')) {
      return apiResponse(board);
    }
    if (url.includes('/study?')) {
      return apiResponse(study(url));
    }
    if (url.endsWith('/discovery')) {
      return apiResponse({ running: false });
    }
    return apiResponse({ totals: { dayEvents: 0, dayStocks: 0, stocks: 0, tracking: 0, waiting: 0, failed: 0, followed: 0 },
      revision: 19, total: 0, rows: [], days: [], movers: [], distributions: [], date: new URL(url, 'http://localhost').searchParams.get('date') });
  });
  vi.stubGlobal('fetch', fetch);
  render(<InvestmentObservationView setMessage={vi.fn()} addToast={vi.fn()} />);
  expect(fetch.mock.calls.some(([url]) => url.includes('/opportunities'))).toBe(false);
  await userEvent.click(screen.getByRole('button', { name: '机会发现' }));
  await waitFor(() => expect(screen.getByText(row.title)).toBeInTheDocument());
  await userEvent.selectOptions(screen.getByLabelText('披露范围'), '14');
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.endsWith('opportunities?days=14'))).toBe(true));
});
