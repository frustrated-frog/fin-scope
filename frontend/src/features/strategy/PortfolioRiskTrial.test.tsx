import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { PortfolioRiskTrial } from './PortfolioRiskTrial';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));

it('recalculates the archived day, separates its executions and saves the edited budget', async () => {
  const policy = { stockCap: 0.3, industryCap: 0.5, riskCap: 0.25 };
  const save = vi.fn();
  vi.mocked(api).mockImplementation(async (path, options) => {
    const q = JSON.parse(String(options?.body));
    if (path.endsWith('/lesson')) {
      return { lesson: '行业集中度下降。', execution: '这是预算试算。', model: 'Luna' };
    }
    const risk = { vol: 0.16, momentum: 0.1, sources: { market: 0.12, specific: 0.04 } };
    const position = {
      currentShares: 300,
      shares: q.industryCap < 0.5 ? 200 : 300,
      currentWeight: 0.3,
      sizedWeight: 0.2,
      sector: '电子',
      weight: 0.2,
      estimate: 5,
      reasons: ['行业上限'],
    };
    const plan = {
      targets: { '600001': position },
      reason: '',
      blocked: null,
      breaches: [],
      cost: 5,
      cash: 4000,
      risk: { model: { window: 10, used: 'FACTOR_V1' }, actual: risk, desired: risk, target: risk },
    };
    return {
      ...plan,
      trial: q.industryCap < 0.5,
      baseline: q.industryCap < 0.5 ? plan : null,
      trades: [],
      stockNames: { '600001': '样本股票' },
    };
  });
  const user = userEvent.setup();
  render(
    <PortfolioRiskTrial
      id={6}
      source="history"
      days={['2026-11-25', '2026-11-26']}
      revision="2/0"
      policy={policy}
      busy={false}
      save={save}
    />,
  );
  await screen.findByRole('heading', { name: '原方案 · 预计调仓' });
  await user.selectOptions(screen.getByLabelText('决策日'), '2026-11-25');
  const cap = screen.getByLabelText('行业上限（%）');
  await user.clear(cap);
  await user.type(cap, '20{Enter}');
  await screen.findByRole('heading', { name: '预算试算 · 预计调仓' });
  expect(screen.getByText('样本股票')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: '原方案的执行结果' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'AI 解读这次调仓' }));
  await screen.findByText('这是预算试算。');
  const [path, request] = vi.mocked(api).mock.calls.slice(-1)[0];
  expect(path).toMatch(/risk-plan\/lesson$/);
  expect(JSON.parse(String(request?.body))).toMatchObject({
    day: '2026-11-25',
    source: 'history',
    industryCap: 0.2,
  });
  await user.click(screen.getByRole('button', { name: '另存预算方案' }));
  expect(save).toHaveBeenCalledWith({ ...policy, industryCap: 0.2 });
});
