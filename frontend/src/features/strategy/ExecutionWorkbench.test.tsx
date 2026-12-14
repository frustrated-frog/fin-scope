import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { apiResponse } from '../../test/apiEnvelope';
import { ExecutionWorkbench } from './ExecutionWorkbench';
import type { PaperVersion } from './PaperLab';

test('核心与探索独立筛选，研究编号带出主策略和对照，旧账户保留原分类', async () => {
  const user = userEvent.setup();
  const onSelect = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async () => apiResponse({ accounts: {} })));
  const accounts = [52, 51, 50, 49, 48].map(id => ({
    id, started: '2026-12-14', lifecycle: 'RUNNING', status: '等待首次收盘决策',
    ...(id > 48 ? { paperTier: id > 50 ? 'EXPLORATORY' : 'CORE', researchJob: id > 50 ? 44 : 47, isControl: id % 2 === 0 } : {}),
    spec: { capital: 10000, rule: { kind: 'python', name: '策略 ' + id } },
  })) as PaperVersion[];
  render(<ExecutionWorkbench accounts={accounts} loading={false} error="" onSelect={onSelect} retry={vi.fn()}>
    {(regular, _alpha, scoped) => <output>{scoped ? regular.map(v => v.id).join(',') : '所有绩效'}</output>}
  </ExecutionWorkbench>);
  expect(screen.getByText('策略 48')).toBeVisible();
  await user.click(screen.getByText('探索模拟 2'));
  expect(onSelect).toHaveBeenLastCalledWith(51);
  expect(screen.getByText('51,52')).toBeVisible();
  expect(screen.getAllByText('等待首次收盘决策')).toHaveLength(2);
  expect(screen.queryByText('策略 48')).toBeNull();
  await user.click(screen.getByText('核心模拟 2'));
  expect(onSelect).toHaveBeenLastCalledWith(49);
  expect(screen.getByText('49,50')).toBeVisible();
  await user.click(screen.getByText('全部账户 5'));
  await user.type(screen.getByRole('searchbox'), '研究44');
  expect(screen.getByText('探索模拟 · 研究 #44 · 主策略')).toBeVisible();
  expect(screen.getByText('探索模拟 · 研究 #44 · 对照')).toBeVisible();
  expect(screen.queryByText('策略 49')).toBeNull();
});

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
