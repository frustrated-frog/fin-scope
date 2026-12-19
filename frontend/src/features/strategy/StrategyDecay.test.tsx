import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../../shared/api/client';
import { StrategyDecay } from './StrategyDecay';

const query = { job: 49, family: 'QUALITY', source: 'minute', initial: 'holdout' } as const;
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const phase = (name: string) => fireEvent.click(within(screen.getByLabelText('明细阶段')).getByText(name));
const summary = () => screen.findByLabelText('两段整手回测核对');
const rates = { buy: 0, carry: -.002, sell: 0, cash: 0, timing: 0, fees: -.0002, slippage: 0,
  net: -.0022, index: 0, excess: -.0022, control: 0, gap: -.0022 };

function sample(month: string) {
  const base = month + '-02', day = month + '-03', end = month + '-04';
  const stock = { code: '600001', stage: 'buy', shares: 100, basis: 1000, gross: 40, reference: .01,
    edge: 30, income: 0, fees: 5, slippage: -1, new: true, executionOpen: 10, holdingDay: 1, band: '新开仓',
    observation: { nextDay: end, overnight: -.005, session: .03, nextOpen: -.02 } };
  const row = { signal: base, day, opening: 10000, closing: 10034, net: 34, excess: -66, index: 100, fills: 1,
    missed: 0, exposure: 0, rates: { ...rates, carry: 0, buy: .003 }, parts: { buy: 30, carry: 0 },
    market: { trend: '下跌', rotation: '资料不足', rotationReason: '缺少行业截面' }, stocks: [stock] };
  const second = { ...row, signal: day, day: end, opening: 10034, closing: 10013, net: -21, index: 0,
    excess: -21, fills: 0, rates, parts: { buy: 0, carry: -21 }, stocks: [{ ...stock, stage: 'carry',
      code: '600002', new: false, gross: -21, edge: -21, fees: 0, slippage: 0, income: 3, observation: undefined,
      holdingDay: 2, band: '第 2 日' }] };
  const stage = { weight: .2, perUnit: -.01, days: 1, stockDays: 1 };
  const bought = { ...stage, mean: .0015 }, kept = { ...stage, mean: -.001 };
  return { base, end, days: 2, active: 2, fills: 1, missed: 0, opening: 10000, closing: 10013, net: .0013,
    gap: -.001, control: .0023, benchmark: .01, pnl: 13, fees: 5, slippage: -1, excess: -.0087, drawdown: .002,
    exposure: .15, mean: rates, stages: { buy: stage, carry: stage, sell: { ...stage, perUnit: null } },
    rebuilt: true, reconstructed: 1, rows: [row, second],
    details: { buy: { band: { '新开仓': bought }, code: { '600001': bought } },
      carry: { band: { '第 2 日': kept }, code: { '600002': kept } }, sell: { band: {}, code: {} } },
    entries: { total: 1, paired: 1, days: 1, missing: {}, mean: stock.observation } };
}

function report() {
  const bucket = { days: 2, mean: -.001, share: 1, contribution: -.001 };
  const trend = { groups: [{ label: '下跌', development: bucket, holdout: bucket, frequency: .001,
    within: -.0032, change: -.0022 }, { label: '上涨', development: bucket, holdout: { days: 0, mean: null },
    change: .0003, reason: '天数不足' }], frequency: .001, within: -.0032, unmatched: 0, developmentDays: 2, holdoutDays: 2 };
  const rotation = { ...trend, groups: [], frequency: null, within: null, unmatched: -.0022 };
  const effect = { weight: .0002, perUnit: -.0022 };
  const dates = (d: string) => ({ development: { start: '2026-08-' + d, end: '2026-08-' + d, mean: .001 },
    holdout: { start: '2026-11-' + d, end: '2026-11-' + d, mean: .002 } });
  return { ...query, asOf: '2026-12-18T20:10:00+08:00', minimum: 20, minActive: 10, regimeMinimum: 10,
    development: sample('2026-08'), holdout: sample('2026-11'),
    comparison: { delta: rates, reason: null, drag: 'carry', stages: { buy: effect, carry: effect,
      sell: { reason: '至少一段没有对应持仓或成交' } }, regimes: { trend, rotation },
      sensitivity: { days: 5, lower: { ...dates('03'), delta: -.01 }, upper: { ...dates('04'), delta: .01 } } } };
}

afterEach(() => vi.restoreAllMocks());

it('首选主要拖累，分项、交易日、图表和成交共用选择，键盘与阶段切换同步', async () => {
  const request = vi.spyOn(client, 'api').mockResolvedValue(report());
  render(<StrategyDecay {...query} />);
  expect(await summary()).toHaveTextContent('2026-11-02 至 2026-11-04');
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
    mode: 'alphaDecay', version: 1, researchJob: 49, researchFamily: 'QUALITY', trialSource: 'minute',
  });
  expect(screen.getByRole('status')).toHaveTextContent('最大拖累');
  expect(screen.getByRole('status')).toHaveTextContent('包含零');
  expect(screen.getByRole('button', { name: '续持' })).toHaveAttribute('aria-pressed', 'true');
  const plot = screen.getByRole('slider');
  expect(plot).toHaveAttribute('aria-valuetext', '2026-11-04');
  expect(plot.querySelector('rect')).toHaveAttribute('fill', 'var(--st-down)');
  expect(screen.getByLabelText('当日个股贡献明细')).toHaveTextContent('含股息 3.00');
  fireEvent.keyDown(plot, { key: 'Home' });
  expect(screen.getByLabelText('当日个股贡献明细')).toHaveTextContent('600001');
  click('最低日');
  expect(screen.getByLabelText('核对收益日')).toHaveValue('1');
  click('买入当日');
  click('最高日');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-03');
  phase('开发段');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-08-04');
  click('卖出前隔夜');
  expect(screen.getByText(/无法分离资金占比/)).toBeVisible();
  expect(request).toHaveBeenCalledTimes(1);
});

it('连续持仓与证券贡献定位到参与日期，缺席时没有单位表现，返回保留原分项', async () => {
  const data = report();
  const development = data.development;
  const earlier = development.details.carry.code['600002'];
  Object.assign(development.details.carry, { code: { '600003': earlier } });
  development.rows[1].stocks[0].code = '600003';
  vi.spyOn(client, 'api').mockResolvedValue(data);
  render(<StrategyDecay {...query} />);
  await summary();
  click('按持仓天数');
  click('第 2 日');
  expect(screen.getByLabelText('续持持仓天数贡献')).toHaveTextContent('1 个股日');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuemax', '1');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-04');
  click('证券');
  click('600003');
  expect(screen.queryByRole('slider')).toBeNull();
  expect(screen.getByText(/单位资金超额/)).toHaveTextContent('-100.00 → —');
  phase('开发段');
  expect(screen.getByLabelText('当日个股贡献明细')).toHaveTextContent('600003');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-08-04');
  const filter = screen.getByRole('searchbox', { name: '筛选证券代码' });
  fireEvent.change(filter, { target: { value: '999999' } });
  expect(screen.getByText(/没有匹配的证券/)).toBeVisible();
  fireEvent.change(filter, { target: { value: '600002' } });
  expect(screen.queryByRole('slider')).toBeNull();
  phase('留出段');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-04');
  const bar = screen.getByRole('slider').querySelector('rect')!;
  expect(Number(bar.getAttribute('x')) + Number(bar.getAttribute('width')) / 2).toBeCloseTo(354.5);
  phase('开发段');
  click('← 七项分解');
  expect(screen.getByRole('button', { name: '续持' })).toHaveAttribute('aria-pressed', 'true');
  click('买入当日');
  click('区分新开与加仓');
  click('新开仓');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-08-03');
});

it('无此环境的日期不借用别组，配对入场与剔除日期独立展示', async () => {
  vi.spyOn(client, 'api').mockResolvedValue(report());
  render(<StrategyDecay {...query} />);
  await summary();
  click('趋势');
  expect(screen.getByLabelText('趋势分组核对')).toHaveTextContent('-32.00');
  click('上涨');
  expect(screen.queryByRole('slider')).toBeNull();
  expect(screen.queryByLabelText('当日个股贡献明细')).toBeNull();
  click('行业轮动');
  expect(screen.getByText(/没有共同达标/)).toBeVisible();
  click('入场时点');
  click('买入开盘至次日开盘');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuemax', '1');
  expect(screen.getByLabelText('新开仓观察明细')).toHaveTextContent('-200.00');
  click('五日影响');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-04');
  click('下界');
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-11-03');
});

it('有一段未通过核对时保留其余明细，不能切换到缺失段或计算分组', async () => {
  vi.spyOn(client, 'api').mockResolvedValue({ ...report(), holdout: { reason: '公司权益待核' },
    comparison: { reason: '需要两段都通过核对' } });
  render(<StrategyDecay {...query} />);
  expect(await summary()).toHaveTextContent('公司权益待核');
  expect(screen.getByRole('button', { name: '趋势' })).toBeDisabled();
  expect(within(screen.getByLabelText('明细阶段')).getByText('留出段')).toBeDisabled();
  expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '2026-08-03');
  expect(screen.queryByText(/最大拖累/)).toBeNull();
});

it('样本不足不展示主要拖累，不能把整段当作剔除的五天', async () => {
  const value = report();
  vi.spyOn(client, 'api').mockResolvedValue({ ...value, comparison: { ...value.comparison, reason: '持仓日不足',
    drag: null, sensitivity: { reason: '交易日太少' } } });
  render(<StrategyDecay {...query} />);
  await summary();
  expect(screen.queryByText(/最大拖累/)).toBeNull();
  click('五日影响');
  expect(screen.getByText(/未剔除任何交易日/)).toBeVisible();
  expect(screen.queryByRole('slider')).toBeNull();
});

it('换研究取消旧请求，错配结果需重试，刷新期间不沿用之前的结论', async () => {
  const request = vi.spyOn(client, 'api').mockReturnValueOnce(new Promise<never>(() => {}))
    .mockResolvedValueOnce(report()).mockResolvedValueOnce({ ...report(), job: 81, source: 'daily' })
    .mockRejectedValueOnce(new Error('档案读取失败'));
  const { rerender } = render(<StrategyDecay {...query} />);
  rerender(<StrategyDecay {...query} job={81} source="daily" />);
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  expect(await screen.findByText(/撮合来源或区间不一致/)).toBeVisible();
  expect(screen.queryByRole('slider')).toBeNull();
  click('重试');
  expect(await summary()).toBeVisible();
  click('刷新');
  expect(screen.queryByRole('slider')).toBeNull();
  expect(await screen.findByText(/档案读取失败/)).toBeVisible();
});


it('标出两个阶段的事后补核来源，切换成交明细时保留原待核次数和研发边界', async () => {
  const value = report();
  const recheck = { original: [23, 21], historyDays: 9, asOf: value.asOf };
  vi.spyOn(client, 'api').mockResolvedValue({ ...value,
    development: { ...value.development, recheck: { ...recheck, original: [56, 55], historyDays: 0 } },
    holdout: { ...value.holdout, recheck },
  });
  render(<StrategyDecay {...query} />);
  const table = await summary();
  expect(within(table).getAllByText('补核')).toHaveLength(2);
  const note = screen.getByText(/事后补核/);
  expect(note).toHaveTextContent(/开发段 56 \/ 55.*留出段 23 \/ 21.*仅供复盘/);
  fireEvent.click(note);
  expect(screen.getByText(/补核段不进入 Astra/)).toBeVisible();
  expect(screen.getByText(/开发段 · 原有分段权益档案/)).toBeVisible();
  expect(screen.getByText(/留出段 · 另用扶摇完整历史确认 9 个证券交易日/)).toBeVisible();
  fireEvent.click(within(table).getByRole('button', { name: '开发段' }));
  expect(note).toBeVisible();
  expect(within(table).getByRole('button', { name: '开发段' })).toHaveAttribute('aria-pressed', 'true');
});

it('原始档案不显示补核标志，刷到时间错配的事后证据时隐藏结论', async () => {
  const value = report();
  vi.spyOn(client, 'api').mockResolvedValueOnce(value).mockResolvedValueOnce({ ...value,
    holdout: { ...value.holdout, recheck: { original: [7, 8], historyDays: 8, asOf: '2026-12-20' } },
  });
  render(<StrategyDecay {...query} />);
  await summary();
  expect(screen.queryByText(/事后补核/)).toBeNull();
  click('刷新');
  expect(await screen.findByText(/研究编号、撮合来源或区间不一致/)).toBeVisible();
  expect(screen.queryByLabelText('两段整手回测核对')).toBeNull();
});
