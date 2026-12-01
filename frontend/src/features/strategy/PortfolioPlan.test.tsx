import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../shared/api/client';
import { PortfolioPlan } from './PortfolioPlan';
import type { PaperVersion } from './PaperLab';

vi.mock('../../shared/api/client', () => ({ api: vi.fn() }));
const versions = [1, 2].map((id) => ({ id, spec: { rule: { name: '策略 ' + id } } })) as PaperVersion[];
const method = {
  method: 'EQUAL',
  equity: 10000,
  weight: 0,
  cash: 10000,
  vol: 0,
  cost: 0,
  turnover: 0,
  blocked: null,
  breaches: [],
};
const snapshot = {
  stockNames: {},
  result: {
    at: '2026-11-26T15:00',
    day: '2026-11-26',
    dates: ['2026-11-26'],
    pool: [],
    equity: 10000,
    cash: 10000,
    receivable: 0,
    capital: [],
    sectors: [],
    stocks: [],
    overlap: 0,
    offset: 0,
    selected: method,
    methods: [method],
    before: { vol: 0, momentum: 0 },
    classified: 0,
    attribution: { current: { available: false }, proposed: { available: false, reason: '缺少下一交易日' } },
  },
};
afterEach(() => {
  vi.resetAllMocks();
  history.replaceState(null, '', '/');
});
it('carries the same frozen portfolio through the four views without recalculating', async () => {
  history.replaceState(
    null,
    '',
    '/?quantTab=portfolioPlan&pfView=capital&pfVersion=2&pfSecond=0&pfCapital=25000&pfDate=2026-11-26',
  );
  vi.mocked(api).mockResolvedValue(snapshot);
  const user = userEvent.setup();
  render(<PortfolioPlan versions={versions} loading={false} error="" />);
  await screen.findByRole('heading', { name: '逐股合并买卖意图' });
  const body = JSON.parse(String(vi.mocked(api).mock.calls[0][1]?.body));
  expect(body).toMatchObject({ version: 2, capital: 25000, date: '2026-11-26' });
  expect(body).not.toHaveProperty('second');
  for (const [label, title] of [
    ['风险预算', '逐股风险贡献'],
    ['行业归因', '行业贡献明细'],
    ['组合构建', '从持仓到调仓'],
  ]) {
    await user.click(screen.getByRole('button', { name: label }));
    expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
  }
  expect(api).toHaveBeenCalledTimes(1);
  expect(new URLSearchParams(location.search).get('pfCapital')).toBe('25000');
});
it('keeps slower responses from replacing a newer method and forwards its parameters to the AI', async () => {
  let finish: (r: unknown) => void = () => {};
  vi.mocked(api)
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    )
    .mockResolvedValueOnce(snapshot)
    .mockResolvedValueOnce({
      method: 'HOLD',
      lesson: '维持仓位',
      hypothesis: '提高预算',
      criterion: '观察费用',
      model: 'Luna',
    })
    .mockResolvedValueOnce(snapshot);
  const user = userEvent.setup();
  render(<PortfolioPlan versions={versions} loading={false} error="" />);
  await user.selectOptions(screen.getByRole('combobox', { name: '配置' }), 'EQUAL');
  await screen.findByRole('heading', { name: '从持仓到调仓' });
  await act(async () => finish({ ...snapshot, result: { ...snapshot.result, equity: 123456 } }));
  expect(screen.queryByText(/123,456/)).toBeNull();
  await user.click(screen.getByRole('button', { name: '比较四种配置' }));
  const [path, params] = vi.mocked(api).mock.calls[2];
  expect(path).toMatch(/desk-studies\/lesson$/);
  expect(JSON.parse(String(params?.body))).toMatchObject({ method: 'EQUAL', version: 1, second: 2 });
  await user.click(await screen.findByRole('button', { name: /查看维持持仓方案/ }));
  expect(JSON.parse(String(vi.mocked(api).mock.calls[3][1]?.body)).fraction).toBe(0);
});
it('applies a named industry ceiling without modifying the common ceiling', async () => {
  history.replaceState(null, '', '/?pfView=risk');
  vi.mocked(api).mockResolvedValue({
    ...snapshot,
    result: { ...snapshot.result, sectors: [{ name: '银行', current: .3, weight: .2, contribution: .15 }] },
  });
  const user = userEvent.setup();
  render(<PortfolioPlan versions={versions} loading={false} error="" />);
  const limit = await screen.findByLabelText('专项上限（%）');
  await user.clear(limit);
  await user.type(limit, '5{Enter}');
  expect(JSON.parse(String(vi.mocked(api).mock.calls.slice(-1)[0][1]?.body))).toMatchObject({
    industryCap: .55, industryCaps: { '银行': .05 }, riskModel: 'FACTOR_V1',
  });
  await user.click(await screen.findByRole('button', { name: '使用通用上限' }));
  expect(JSON.parse(String(vi.mocked(api).mock.calls.slice(-1)[0][1]?.body)).industryCaps).toEqual({});
});
