import type { OpeningRotationRow } from './overnightTailSelectionTypes';

// Preserve the side of the strict decision boundary when rounding the displayed probability.
export function openingProbability(value: number) {
  const shown = `${(value * 100).toFixed(2)}%`;
  if (shown === '50.00%' && value !== .5) {
    return (value > .5 ? '>' : '<') + shown;
  }
  return shown;
}

const unscored = { CONFLICT: '两档结算冲突', EX_DATE: '除权剔除', PENDING: '等待十点', MISSING_EXIT: '缺结算' };

export function openingOutcome(status: OpeningRotationRow['status'], move: number | null | undefined,
  before: boolean, after: boolean) {
  if (status !== 'SETTLED') {
    return unscored[status];
  }
  if (move == null) {
    return '缺结算';
  }
  if (before !== after) {
    return after ? (move > 0 ? '补回漏涨' : '新增误报') : (move > 0 ? '新增漏涨' : '避免误报');
  }
  if (after) {
    return move > 0 ? '判涨命中' : '误报';
  }
  return move > 0 ? '漏涨' : '未涨命中';
}
