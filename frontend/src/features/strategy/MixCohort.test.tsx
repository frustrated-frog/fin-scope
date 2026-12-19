import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { MixCohort } from './MixCohort';

const registration = { base: '2026-12-18', first: '2026-12-21', target: 20,
  createdAt: '2026-12-19T08:00:00+08:00', pairs: 3, deadline: null };
const members = [40, 49, 50].map(job => ({ job, version: job + 10, name: '研究' + job, end: registration.base }));
const pending = { window: 'registered', registration, members, days: 0, reason: '等待全部登记账户首次共同结算' };
const book = { opening: 10000, closing: 10200, net: .02, excess: -.001, drawdown: .01, fills: 3, fees: 15, expired: 1 };
const span = { base: '2026-12-14', end: '2026-12-18', days: 4 };
const pairs = [[40, 49], [40, 50], [49, 50]].map((jobs, i) => ({
  ...span, jobs, left: book, right: book, combined: book, leftWeight: .5, samePath: i === 0, reduction: i / 100,
  dependence: { rho: null, excessRho: null, active: [4, 4], reason: '共同收益日不足 20 日' },
  risk: { underwater: 2, bothDown: 1, invested: i, meanOverlap: i ? .03 : null },
}));
const prior = { ...span, window: 'prior', registration, members, pairs };
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

afterEach(() => { vi.restoreAllMocks(); });

it('打开只请求登记后窗口，明确切换才读取旧模拟，矩阵按账户而非收益排序并联动两侧选中', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValueOnce(pending).mockResolvedValueOnce(prior);
  render(<MixCohort job={49} />);
  const progress = await screen.findByLabelText('预登记账户结算进度');
  expect(within(progress).getAllByText('基期已核平')).toHaveLength(3);
  expect(screen.getByText(/0 \/ 20 日/)).toHaveTextContent('结束日待日历确认');
  expect(screen.queryByLabelText('同批选中组合')).toBeNull();
  expect(request).toHaveBeenCalledOnce();
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    mode: 'alphaMixCohort', version: 1, cohortWindow: 'registered',
  });
  click('登记前模拟');
  const table = await screen.findByLabelText('同批组合共同回撤');
  expect(within(table).getAllByRole('button')).toHaveLength(6);
  expect(screen.getByText(/仅展示登记前/)).toBeVisible();
  expect(screen.getByText(/权益、持仓和成交完全相同/)).toBeVisible();
  click('#50 对 #49 共同回撤');
  expect(screen.getByLabelText('同批选中组合')).toHaveTextContent('#49 × #50');
  expect(screen.getByRole('button', { name: '#49 对 #50 共同回撤' })).toHaveAttribute('aria-pressed', 'true');
  click('回撤改善');
  expect(screen.getByRole('button', { name: '#50 对 #49 回撤改善' })).toHaveTextContent('+2.00');
  click('平均重叠');
  expect(screen.getByRole('button', { name: '#49 对 #50 平均重叠' })).toHaveTextContent('3.00%');
  expect(screen.getByRole('button', { name: '#40 对 #49 平均重叠 未同时持仓' })).toHaveTextContent('—');
  click('收益相关');
  expect(screen.getByText('共同收益日不足 20 日，暂不计算相关性。')).toBeVisible();
  expect(request).toHaveBeenCalledTimes(2);
});

it('只按全组共同窗口读取指定两项，拒绝过时的明细，返回矩阵保留指标和选择', async () => {
  const close = { ...book, equity: 10200, carried: 50, traded: 0, other: 0, change: .005 };
  const rows = [15, 16, 17, 18].map(day => ({
    day: '2026-12-' + day, left: close, right: close, combined: close, benchmark: 0,
    indexChange: 0, shared: 0, total: 0, stocks: [], overlap: null,
  }));
  const selected = { ...pairs[2], rows };
  const detail = { window: 'prior', registration, members, selected };
  const request = vi.spyOn(client, 'api').mockResolvedValueOnce(pending).mockResolvedValueOnce(prior)
    .mockResolvedValueOnce({ ...detail, selected: { ...selected, days: 5 } }).mockResolvedValueOnce(detail);
  render(<MixCohort job={49} />);
  await screen.findByLabelText('预登记账户结算进度');
  click('登记前模拟');
  await screen.findByLabelText('同批组合共同回撤');
  click('#49 对 #50 共同回撤');
  click('同跌');
  click('查看共同区间逐日明细 →');
  expect(await screen.findByText(/请刷新全组矩阵/)).toBeVisible();
  expect(screen.queryByRole('slider')).toBeNull();
  click('← 返回矩阵');
  expect(screen.getByRole('button', { name: '#49 对 #50 同跌' })).toHaveAttribute('aria-pressed', 'true');
  click('查看共同区间逐日明细 →');
  expect(await screen.findByRole('slider')).toHaveAttribute('aria-valuetext', span.end);
  expect(JSON.parse(String(request.mock.calls[3][1]?.body))).toEqual({
    mode: 'alphaMixCohort', version: 1, cohortWindow: 'prior', researchJob: 49, second: 50,
  });
  expect(screen.getByLabelText('组合估值日').children).toHaveLength(5);
});

it('成员、共同日期或登记区间不完整时拒绝残缺矩阵，保留失败账户信息', async () => {
  const broken = { ...pending, reason: '保留原登记范围，暂停全组比较',
    members: [members[0], members[1], { job: 50, version: 60, reason: '冻结版本变化' }] };
  const request = vi.spyOn(client, 'api').mockResolvedValueOnce(broken)
    .mockResolvedValueOnce({ ...prior, pairs: [pairs[0], pairs[0], pairs[2]] })
    .mockResolvedValueOnce({ ...prior, pairs: [pairs[0], pairs[1], { ...pairs[2], days: 3 }] })
    .mockResolvedValueOnce({ ...prior, window: 'registered' });
  render(<MixCohort job={80} />);
  expect(await screen.findByText('冻结版本变化')).toBeVisible();
  expect(screen.getByText(/研究 #80 未参与/)).toBeVisible();
  click('登记前模拟');
  for (const label of ['重试', '登记后观察']) {
    expect(await screen.findByText(/组合数量或全组结算区间不一致/)).toBeVisible();
    click(label);
  }
  expect(await screen.findByText(/组合数量或全组结算区间不一致/)).toBeVisible();
  expect(screen.queryByLabelText('同批选中组合')).toBeNull();
  expect(request).toHaveBeenCalledTimes(4);
});
