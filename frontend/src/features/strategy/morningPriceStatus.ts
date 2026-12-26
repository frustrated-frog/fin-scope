import type { MorningPriceStatus } from './overnightTailSelectionTypes';

const reasons = {
  NOT_DUE: '待十点结算',
  COLLECTING: '等待同批行情',
  NO_MARK: '缺同批行情',
  INVALID_MARK: '价格核验失败',
  EX_DATE: '除权日',
  NOT_TRACKED: '未跟踪实价',
  UNKNOWN_SESSION: '交易日待确认',
};

export function priceReason(status: MorningPriceStatus | undefined, fallback = '无有效实价') {
  return status && status !== 'PRICED' ? reasons[status] ?? fallback : fallback;
}

export function pendingPrice(status?: MorningPriceStatus) {
  return status === 'NOT_DUE' || status === 'COLLECTING';
}

export function changedOutcome(added: boolean, up: boolean | null, missing: string) {
  if (up == null) {
    return missing;
  }
  if (up) {
    return added ? '补回上涨' : '漏掉上涨';
  }
  return added ? '新增误报' : '减少误报';
}
