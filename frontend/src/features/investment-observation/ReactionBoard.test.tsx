import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { ReactionBoard } from './ReactionBoard';
import { chinaDay, dayOffset, type Board, type EventRow } from './reactionBoardModel';
import { ReactionExtended } from './ReactionExtended';
import { reactionSample } from './reactionFixtures.test-support';

const today = chinaDay();
const previous = dayOffset(today, -1);
const row: EventRow = { id: 7, code: '601211.SH', name: '国泰海通', role: '中介机构', relation: '保荐机构',
  title: '创业板审核状态变更', subtype: 'DIRECT_COMPANY_ACTION', publishedAt: today + 'T14:30:00',
  linked: 1, failed: false, ended: false, followed: false, sessions: 0 };
const board: Board = { revision: 42, date: today, days: [{ date: previous, events: 2 }],
  totals: { dayEvents: 1, dayStocks: 1, stocks: 15, tracking: 13, failed: 1, followed: 0, waiting: 1 },
  rows: [row], movers: [], distributions: [], total: 1 };
const props = { revision: 0, onRevision: vi.fn(), onOpen: vi.fn(), navigate: vi.fn() };

test('distinguishes a sponsor from the subject, offers policy filters and preserves missing values', async () => {
  const fetch = vi.fn(async (url: string) => apiResponse(url.includes('primaryOnly=true') ? { ...board, rows: [], total: 0 } : board));
  vi.stubGlobal('fetch', fetch);
  render(<ReactionBoard {...props} view="DAY" />);
  expect(await screen.findByText('中介机构')).toBeVisible();
  expect(screen.queryByText('0.00')).not.toBeInTheDocument();
  await userEvent.click(screen.getByText(row.title));
  expect(props.onOpen).toHaveBeenCalledWith(7);
  await userEvent.selectOptions(screen.getByLabelText('筛选事件类型'), 'POLICY');
  expect(fetch.mock.calls.some(([url]) => url.includes('type=POLICY'))).toBe(true);
  await userEvent.click(screen.getByRole('button', { name: '仅专项与标题主体' }));
  expect(await screen.findByText(/该范围暂无记录/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /行情异常/ }));
  expect(props.navigate).toHaveBeenCalledWith('FAILED');
});

test('labels the last populated disclosure date and never silently substitutes dates after a deliberate choice', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => apiResponse(url.includes('date=' + previous)
    ? { ...board, date: previous } : { ...board, totals: { ...board.totals, dayEvents: 0 }, total: 0, rows: [] })));
  render(<ReactionBoard {...props} view="DAY" />);
  expect(await screen.findByText(row.title)).toBeVisible();
  expect(screen.getByLabelText('披露日期')).toHaveValue(previous);
  await userEvent.click(screen.getByRole('button', { name: '查看今天' }));
  expect(await screen.findByText(/该范围暂无记录/)).toBeVisible();
  expect(screen.getByLabelText('披露日期')).toHaveValue(today);
});

test('rejects a response for the wrong day and retries without presenting its rows', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(apiResponse({ ...board, date: previous })).mockResolvedValueOnce(apiResponse(board));
  vi.stubGlobal('fetch', fetch);
  render(<ReactionBoard {...props} view="DAY" />);
  expect(await screen.findByRole('alert')).toHaveTextContent('日期');
  expect(screen.queryByText(row.title)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(await screen.findByText(row.title)).toBeVisible();
});

test('keeps single-case history descriptive and opens the requested subtype and window', async () => {
  const fetch = vi.fn(async (url: string) => apiResponse({ ...board, distributions: [
    { subtype: 'REPURCHASE_PLAN', samples: 1, events: 1, positive: 1 },
  ] }));
  vi.stubGlobal('fetch', fetch);
  render(<ReactionBoard {...props} view="HISTORY" />);
  expect(await screen.findByText('样本不足')).toBeVisible();
  expect(screen.queryByText('100.0%')).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('统计交易日窗口'), '1');
  await userEvent.click(await screen.findByRole('button', { name: '回购预案' }));
  expect(fetch.mock.calls.some(([url]) => url.includes('sessions=1') && url.includes('subtype=REPURCHASE_PLAN'))).toBe(true);
});

test('loads extended paths only on request and does not make up cross-year dates', async () => {
  const path = reactionSample.calculation!;
  const fetch = vi.fn(async () => apiResponse({ ...path, points: Array.from({ length: 11 }, (_, i) => ({
    ...path.points[0], session: i - 5, status: 'NOT_DUE',
  })), windows: [10, 20].map(sessions => ({ sessions, status: 'NOT_DUE', endDate: null })) }));
  vi.stubGlobal('fetch', fetch);
  render(<ReactionExtended sample={reactionSample} />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/延伸观察/));
  await waitFor(() => expect(screen.getAllByText(/到期日待核验/)).toHaveLength(2));
  expect(fetch).toHaveBeenCalledTimes(1);
});
