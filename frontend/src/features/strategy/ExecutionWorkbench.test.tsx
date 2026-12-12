import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { ExecutionWorkbench } from './ExecutionWorkbench';
import type { PaperVersion } from './PaperLab';

test('batches the account read, groups rule-only controls and links pre-order checks to the right session', async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  const at = '2026-12-11T11:30:00+08:00';
  const fetcher = vi.fn(async (_path: string, _init: RequestInit) => apiResponse({
    accounts: { 17: { day: '', points: [] }, 19: { day: at.slice(0,10), points: [
      { at, events: [], orderWindowBlocks: ['600001'] },
    ] } }, stockNames: { '600001': '示例股票' },
  }));
  vi.stubGlobal('fetch', fetcher);
  const accounts = [19, 17].map(id => ({ id, started: '2026-12-01', lifecycle: 'RUNNING', spec: {
    capital: 10000, rule: { kind: 'python', recipe: { family: 'AI_TREND' }, name: id === 17 ? '趋势策略' : '规则对照',
      studyMode: id === 19 ? 'LOTS' : null },
  } })) as PaperVersion[];
  render(<ExecutionWorkbench accounts={accounts} loading={false} error="" onSelect={onSelect} retry={vi.fn()}/>);
  await user.click(await screen.findByText(/已无完整的五分钟/));
  expect(onSelect).toHaveBeenCalledWith(19, '2026-12-11');
  await user.click(screen.getByText('AI 管理 1'));
  expect(screen.queryByText('规则对照')).toBeNull();
  expect(screen.getByText('趋势策略')).toBeVisible();
  await user.click(screen.getByText('固定规则 1'));
  expect(screen.getByText('规则对照')).toBeVisible();
  expect(screen.queryByText('趋势策略')).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(JSON.parse(String(fetcher.mock.calls[0][1].body))).toEqual({ mode: 'accountMonitor', version: 1, accountIds: [17, 19] });
});
