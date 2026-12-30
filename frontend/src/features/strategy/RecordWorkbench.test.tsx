import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { RecordWorkbench } from './RecordWorkbench';
import type { ResearchRecord } from './researchRecords';

test('return filters include unvisited pages without eagerly loading every experiment', async () => {
  const records: ResearchRecord[] = Array.from({ length: 10 }, (_, i) => ({
    id: i + 1, key: 'paper-' + (i + 1), name: '样本' + (i + 1), status: '已回测',
    paper: { id: i + 1, spec: { capital: 10000, source: '研究池', pool: 'COHORT', codes: [], origin: '',
      rule: { name: '样本', hypothesis: '回测', terms: [], slots: 1, entry: 1, exit: 0 } } }
  }));
  const seen = new Set<number>();
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const id = Number(String(input).match(/versions\/(\d+)\//)?.[1]);
    seen.add(id);
    const net = id === 9 ? 50 : 0;
    return apiResponse({ state: 'READY', start: '2026-12-23', end: '2026-12-24', opening: 10000, net,
      gap: id === 10 ? 10 : null, fees: 0, maxDrawdown: 0,
      rows: [{ end: '2026-12-24', closing: 10000 + net, marketClosing: 10000 }] });
  }));
  render(<RecordWorkbench mode="experiments" records={records} selected="paper-1" select={vi.fn()} loading={false}
    error="" retry={vi.fn()} onOpen={vi.fn()} onAccount={vi.fn()} onFactors={vi.fn()}/>);
  await screen.findByText('10 条');
  expect(seen.has(9)).toBe(false);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '正收益' }));
  expect(await screen.findByText('1 条')).toBeVisible();
  expect(screen.getByRole('button', { name: /#9.*样本9/ })).toBeVisible();
  expect(seen.size).toBe(10);
  await user.click(screen.getByRole('button', { name: '跑赢基准' }));
  expect(await screen.findByRole('button', { name: /#10.*样本10/ })).toBeVisible();
});

test('compares net returns in percentage points and fees in yuan for the same ledger interval', async () => {
  const days = ['2026-11-24','2026-11-25','2026-11-26'];
  const records: ResearchRecord[] = [9,8].map(id => ({ id, key: 'paper-' + id, name: '趋势策略', status: '已回测',
    paper: { id, comparisonId: id === 9 ? 8 : undefined, spec: { rule: { name:'趋势策略', hypothesis:'趋势延续',
      slots:3, terms:[], entry:1, exit:0 }, capital:10000, codes:[], source:'研究池', pool:'COHORT', origin:'' } } }));
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const main = String(input).includes('/9/');
    return apiResponse({ state:'READY', dates:days, start:days[0], end:days[2], opening:10000, marketOpening:10000,
      net:main ? -200 : -300, gap:null, maxDrawdown:.1, fees:main ? 25 : 67,
      rows:[{ end:days[1], closing:9000, marketClosing:9600 },{ end:days[2], closing:main ? 9800 : 9700, marketClosing:10000 }] });
  }));
  render(<RecordWorkbench mode="experiments" records={records} selected="paper-9" select={vi.fn()} loading={false}
    error="" retry={vi.fn()} onOpen={vi.fn()} onAccount={vi.fn()} onFactors={vi.fn()}/>);
  const summary = (await screen.findByRole('heading',{name:'共同区间表现'})).closest('section')!;
  expect(within(summary).getByRole('row',{name:/扣费收益/})).toHaveTextContent('+1.00 个百分点');
  expect(within(summary).getByRole('row',{name:/费用/})).toHaveTextContent('-42.00');
  expect(within(summary).getByRole('row',{name:/收盘最大回撤/})).toHaveTextContent('-10.00%');
});
