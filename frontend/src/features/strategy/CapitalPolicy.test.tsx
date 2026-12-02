import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { CapitalPolicyFields, parsePolicies } from './CapitalPolicy';

it('saves normalized strategy weights and an independent BL view, stock cycle, risk and cost policy', async () => {
  const user = userEvent.setup();
  const policy = { version: 1, second: 2, split: 40, riskDays: 10 };
  const { container } = render(
    <form>
      <CapitalPolicyFields
        policy={policy}
        choices={[{ id: 3, name: '低波' }]}
        member={(id) => '策略' + id}
        capitalDesk
      />
    </form>,
  );
  await user.selectOptions(screen.getByLabelText('可添加的策略'), '3');
  await user.click(screen.getByRole('button', { name: '添加成员' }));
  await user.selectOptions(screen.getByLabelText('资本配置方法'), 'DYNAMIC_BUDGET');
  await user.click(screen.getByLabelText('收益与风险优化政策'));
  await user.selectOptions(screen.getByLabelText('预期收益模型'), 'BLACK_LITTERMAN');
  await user.click(screen.getByRole('button', { name: '添加投资观点' }));
  await user.type(screen.getByLabelText('观点股票代码'), '600000');
  await user.type(screen.getByLabelText('相对股票（可选）'), '601398');
  await user.selectOptions(screen.getByLabelText('协方差模型'), 'EWMA');
  await user.selectOptions(screen.getByLabelText('股票配置周期'), 'WEEKLY');
  await user.selectOptions(screen.getByLabelText('优化目标'), 'TWO_PERIOD');
  await user.selectOptions(screen.getByLabelText('成本估计'), 'IMPACT');
  await user.type(screen.getByLabelText('生效日'), '2026-11-03');
  await user.type(screen.getByLabelText('最后有效日'), '2026-12-03');
  (screen.getByLabelText('形成时间（北京）') as HTMLInputElement).value = '2026-11-02T16:30';
  const result = parsePolicies(new FormData(container.querySelector('form')!), policy);
  expect(result.capitalPolicy).toMatchObject({
    method: 'DYNAMIC_BUDGET',
    cycle: 'MONTHLY',
    members: { 1: 40 / 150, 2: 60 / 150, 3: 50 / 150 },
  });
  expect(result.investment).toMatchObject({
    costs: 'IMPACT',
    objective: 'TWO_PERIOD',
    stockCycle: 'WEEKLY',
    forecast: {
      model: 'BLACK_LITTERMAN',
      views: [{ asset: '600000', relativeTo: '601398', periodReturn: 0.01, confidence: 0.5, formedAt: '2026-11-02T16:30', effective: '2026-11-03', expires: '2026-12-03' }],
    },
  });
  expect(policy).toMatchObject({ riskModel: 'EWMA', riskDays: 20 });
});
