import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { RevisionEvidence, type Revision } from './RevisionEvidence';

const exit = { code: '600001', start: '2026-10-14', end: '2026-10-15', net: -21, fees: 10, peak: 2, giveback: 23 };
const leg = { net: .01, fees: 18, fills: 3, unfilled: 1, maximumDrawdown: .03, closed: 1, closedNet: -21,
  openNet: 121, lossFromEntry: 0, turnedLoss: 1, feeLoss: 0, giveback: 23, losses: [exit],
  recentOrders: [{ at: '2026-11-13T09:30:00+08:00', code: '600003', side: 'BUY', action: '成交', price: 5, quantity: 100 }],
  recentRejected: [{ at: '2026-11-13T09:30:00+08:00', code: '600004', side: 'BUY', action: '未成交', reason: '停牌' }] };
const data: Revision = {
  job: 54, kind: 'DEVELOPMENT', hypothesis: '修改入场确认条件', falsifier: '连续区间没有改善则拒绝',
  comparison: { development: { net: -.01, fees: -10, drawdown: .03, changed: 3 },
    holdout: { net: .02, fees: 5, drawdown: -.01, changed: 2 } },
  evidence: { start: '2026-09-28', end: '2026-11-13', days: 30, strategy: leg, control: leg,
    onlyControl: { count: 5, net: -28, examples: [{ ...exit, code: '600002' }] } },
};

it('切换新版验证阶段时仍保留原研究的证据来源，不把对照独有成交计入主策略', () => {
  const { rerender } = render(<RevisionEvidence data={data} phase="holdout" />);
  const panel = screen.getByLabelText('Astra 迭代复盘');
  expect(panel).toHaveTextContent('留出段 · 决策差异 2 日');
  expect(panel).toHaveTextContent('扣费收益 +2.00 个百分点');
  expect(screen.queryByText('600001')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '查看迭代依据' }));
  expect(panel).toHaveTextContent('原研究 #54 · 历史开发段');
  expect(screen.getByText('600001')).toBeVisible();
  fireEvent.click(screen.getByText('仅对照持有'));
  expect(screen.queryByText('600001')).toBeNull();
  expect(panel).toHaveTextContent('原对照清仓 5 笔，净额 -28.00 元');
  expect(screen.getByText('600002')).toBeVisible();
  rerender(<RevisionEvidence data={data} phase="development" />);
  expect(panel).toHaveTextContent('扣费收益 -1.00 个百分点');
  expect(panel).toHaveTextContent('最大回撤幅度 +3.00 个百分点');
  expect(screen.getByText('600002')).toBeVisible();
  fireEvent.click(screen.getByText('最近委托'));
  expect(panel).toHaveTextContent('600003买入');
  fireEvent.click(screen.getByText('未成交'));
  expect(panel).toHaveTextContent('600004买入');
  expect(panel).toHaveTextContent('停牌');
  expect(panel).toHaveTextContent(data.falsifier);
});

it('前向复盘明确区分未成交和没有委托', () => {
  render(<RevisionEvidence data={{ ...data, kind: 'FORWARD', evidence: { ...data.evidence,
    strategy: { ...leg, unfilled: 0, recentRejected: [] } } }} phase="holdout" />);
  fireEvent.click(screen.getByText('查看迭代依据'));
  expect(screen.getByText(/配对模拟已结算/)).toBeVisible();
  fireEvent.click(screen.getByText('未成交'));
  expect(screen.getByText('该组没有委托记录。')).toBeVisible();
});
