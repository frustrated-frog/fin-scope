import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { reactionSample } from './reactionFixtures.test-support';
import { ReactionActivity } from './ReactionActivity';
import { ReactionEventContext } from './ReactionEventContext';
import { InvestmentObservationView } from './InvestmentObservationView';

const change = { id: 10, sampleId: 1, title: '合同反应变化', instrumentName: '示例设备', changeType: 'DATA_CORRECTION', tradeDate: '2026-09-18', detectedAt: '2026-09-19T09:00:00', summary: '已记录行情发生修正', followed: false };
const group = { criteria: '同子类、同公开时段；按时间选取案例', relaxed: false, eventCount: 12, sampleCount: 15, completeCount: 10, notDueCount: 3, missingCount: 2, median: -1.5, lowerQuartile: -3, upperQuartile: 2, cases: [] };

test('daily changes retain correction labels and open the original sample', async () => {
  const onOpen = vi.fn();
  const fetch = vi.fn(async (input: RequestInfo | URL) => apiResponse(String(input).includes('/changes') ? [change] : [reactionSample]));
  vi.stubGlobal('fetch', fetch);
  const { rerender } = render(<ReactionActivity revision={0} onOpen={onOpen} />);
  expect(await screen.findByText(/数据修订 · 行情 2026-09-18/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /合同反应变化/ }));
  expect(onOpen).toHaveBeenCalledWith(1);
  rerender(<ReactionActivity revision={1} onOpen={onOpen} />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
  expect(screen.getAllByText('已记录行情发生修正')).toHaveLength(1);
  fireEvent.change(screen.getByLabelText('记录日期'), { target: { value: '2026-09-18' } });
  await waitFor(() => expect(fetch.mock.calls.some(([path]) => String(path).includes('date=2026-09-18'))).toBe(true));
});

test('automatic history exposes full denominators and changes the comparison window', async () => {
  const fetch = vi.fn(async (input: RequestInfo | URL) => apiResponse(String(input).includes('/comparables')
    ? { sessions: Number(new URL(String(input), 'http://localhost').searchParams.get('sessions')), sameCompany: group, otherCompanies: { ...group, eventCount: 0, sampleCount: 0, completeCount: 0 } } : []));
  vi.stubGlobal('fetch', fetch);
  render(<ReactionEventContext sample={{ ...reactionSample, eventSubtype: 'CONTRACT_SIGNED' }} onOpen={vi.fn()} />);
  expect(await screen.findByText('12 个事件 / 15 个股票样本')).toBeInTheDocument();
  expect(screen.getAllByText('完整 10 · 未到期 3 · 缺失或停牌 2')).toHaveLength(1);
  expect(screen.getByText('-1.50 pp')).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('比较窗口'), '1');
  await waitFor(() => expect(fetch.mock.calls.some(([path]) => String(path).endsWith('/comparables?sessions=1'))).toBe(true));
  expect(fetch.mock.calls.filter(([path]) => String(path).endsWith('/peers'))).toHaveLength(1);
  expect(fetch.mock.calls.filter(([path]) => String(path).endsWith('/sources'))).toHaveLength(1);
});

test('repurchase disclosure opens related progress with its own publication time', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => apiResponse(String(input).includes('/comparables')
    ? { sessions: 5, sameCompany: group, otherCompanies: group, relatedStages: [
      { sampleId: 2, title: '杭电股份：关于回购股份事项前十名股东持股情况的公告', subtype: 'REPURCHASE_SHAREHOLDERS', publishedAt: '2026-11-13T16:21:58' },
    ] } : [])));
  const onOpen = vi.fn();
  render(<ReactionEventContext sample={{ ...reactionSample, eventType: 'REPURCHASE', eventSubtype: 'REPURCHASE_FINANCING' }} onOpen={onOpen} />);
  const summary = await screen.findByText('同一回购事项的进展 · 1 件');
  expect(summary.closest('details')).toHaveAttribute('open');
  expect(screen.getByText(/回购股东披露 · 2026-11-13 16:21/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '杭电股份：关于回购股份事项前十名股东持股情况的公告' }));
  expect(onOpen).toHaveBeenCalledWith(2);
});

test('research drafts carry attribution context, unclosed windows and concurrent disclosures', async () => {
  const { reactionQuestion } = await import('./reactionQuestion');
  const question = reactionQuestion({ ...reactionSample, relationNote: '保荐机构；新闻原文：“公司只是保荐机构”', refreshError: '暂不可用' },
    [{ sampleId: 11, subtype: 'CONTRACT_SIGNED', title: '同期披露的订单', publishedAt: '2026-09-19T12:00:00' }]);
  expect(question).toContain('保荐机构');
  expect(question).toContain('同期披露的订单');
  expect(question).toContain('T+5（2026-09-24）尚未到期');
  expect(question).toContain('可能过时');
  expect(question).toContain('盘中公开');
  expect(reactionQuestion(reactionSample)).toContain('同期事件未核实');
});
