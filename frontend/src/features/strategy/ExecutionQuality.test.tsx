import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { ExecutionQuality, type ExecutionLesson, type QualityReport } from './ExecutionQuality';

const start = '2026-11-25T14:45:00+08:00', end = '2026-11-26T14:45:00+08:00';
const opening = { start, planAt: start, until: end, side: 'BUY' as const, before: 0, target: 300,
  quantity: 300, price: 10, estimate: 6.5, estimateTerms: { commission: 5, tax: 0, slippage: 1.5 } };
const fill = { at: '2026-11-25T14:55:00+08:00', available: start, quantity: 100, price: 10.02, executionOpen: 10.01, commission: 5, stampTax: 0 };
const components = { delay: 1, slippage: 1, commission: 5, tax: 0, opportunity: 10 };
const result = { opening, close: { end, price: 10.05, reason: '到达预定截止时点', comparable: true },
  fills: [fill], filled: 100, remaining: 200, completion: 1/3, components, total: 17,
  friction: 6, largest: 'opportunity' as const, averagePrice: 10.02, through: end };
const report: QualityReport = { recorded: true, cases: [
  { id: 'first', code: '600001', start, planAt: start, ai: result, rule: { ...result, opening: { ...opening, quantity: 100, target: 100 },
    close: { end: fill.at, price: 10.03, reason: '全部成交', comparable: true }, remaining: 0, completion: 1,
    total: 7, components: { ...components, opportunity: 0 }, largest: 'commission' } },
  { id: 'second', code: '600002', start, planAt: start, rule: { ...result, total: null, close: null, components: { ...components, opportunity: null } } },
] };
const name = (code: string) => code === '600001' ? '甲公司' : '乙公司';

it('traces costs to the selected ledger and keeps the close lesson on its original date', () => {
  const lesson: ExecutionLesson = { caseId: 'first', source: 'ai', asOf: fill.at, text: '当日只成交部分股数。', evidence: {
    approval: opening, code: '600001', end: null, fills: [fill], total: null, filled: 100, remaining: 200,
    components: { ...components, opportunity: null }, largest: null } };
  render(<ExecutionQuality report={report} name={name} observations={2} lesson={lesson}/>);
  const pane = within(screen.getByLabelText('归因原始记录'));
  expect(screen.getByRole('button', { name: 'AI 账户 · 总执行缺口 · +17.00' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '规则对照 · 佣金 · +5.00' }));
  expect(pane.getByRole('heading', { name: '规则对照 · 佣金' })).toBeVisible();
  expect(pane.getByText(/批准买入 100 股/)).toBeVisible();
  expect(pane.getByText(/撮合开盘价 10.01 · 成交价 10.02/)).toBeVisible();
  fireEvent.click(screen.getByText('查看收盘讲解的原始记录'));
  expect(screen.getByText('收盘时缺口尚未结算 · 已成交 100 股')).toBeVisible();
  fireEvent.change(screen.getByLabelText('执行质量案例'), { target: { value: 'second' } });
  expect(pane.getByText('乙公司')).toBeVisible();
  expect(screen.getByText('无调仓指令')).toBeVisible();
  expect(screen.getByRole('button', { name: '规则对照 · 总执行缺口 · 待结算' })).toBeVisible();
  expect(screen.queryByText('600001')).toBeNull();
});

it('distinguishes missing records, unchanged holdings and a new account', () => {
  const { rerender } = render(<ExecutionQuality report={{ recorded: false, cases: [] }} observations={0} name={name}/>);
  expect(screen.getByText(/等待首个盘中观察。首笔调仓/)).toBeVisible();
  rerender(<ExecutionQuality report={{ recorded: false, cases: [] }} observations={4} name={name}/>);
  expect(screen.getByText(/尚无按批准股数归档/)).toBeVisible();
  rerender(<ExecutionQuality report={{ recorded: true, cases: [] }} observations={4} name={name}/>);
  expect(screen.getByText(/本日没有需要跟踪的调仓股数/)).toBeVisible();
});
