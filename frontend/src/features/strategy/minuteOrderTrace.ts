export const orderIssues: Record<string, string> = {
  ORDER_GAP: '可撮合收线均缺账', ORDER_NO_WINDOW: '发单时已无完整窗口', ORDER_EXPIRED: '委托过期',
  ORDER_CONFLICT: '信号与结果不能唯一匹配', ORDER_INVALID_FILL: '成交不在合规窗口',
  ORDER_UNVERIFIED: '委托时间或结果缺证', ORDER_NO_RESULT: '可撮合窗口已结束，未见结果',
};

export const orderResults = {
  FILLED: '有成交', EXPIRED: '过期', UNFILLED: '其他未成交', REPLACED: '计划替换', WAITING: '待截止',
  INACTIVE: '未持续运行', NO_RESULT: '未见结果', UNVERIFIED: '缺证',
};

export type Opportunity = {
  at: string; state: 'RECORDED' | 'MISSING' | 'INACTIVE' | 'PENDING'; reason?: string | null;
};
export type OrderRow = {
  id: number; at: string; code: string; side: 'BUY' | 'SELL'; availableAt?: string; planAt?: string; entryAt?: string;
  windows: Opportunity[]; outcome: keyof typeof orderResults; issue: string | null; resultAt?: string;
  quantity?: number; price?: number; reason?: string; nextAt?: string | null;
};
export type OrderReport = {
  source: 'CHECKPOINT' | 'LEDGER'; unreadablePoints: number;
  rows: OrderRow[]; blocks: { id: number; at: string; codes: string[] }[];
};

export const scopes = ['related', 'review', 'all', 'blocked'] as const;
export type OrderScope = typeof scopes[number];
export function isOrderScope(scope: string): scope is OrderScope {
  return scopes.some(key => scope === key);
}

export function orderSelection(data: OrderReport | undefined, book: number, active: string) {
  if (!data || !Array.isArray(data.rows) || !Array.isArray(data.blocks)) {
    return undefined;
  }
  const all = data.rows.filter(r => !book || r.id === book).map(row => {
    const { resultAt, windows } = row;
    // A scheduled close after a recorded result no longer belongs to the order. Keep disputed evidence intact.
    if (!row.issue && resultAt && windows.some(w => w.at > resultAt)) {
      return { ...row, windows: windows.filter(w => w.at <= resultAt) };
    }
    return row;
  });
  const review = all.filter(r => r.issue);
  const related = all.filter(r => r.at === active || r.resultAt === active || r.nextAt === active
    || r.windows.some(w => w.at === active));
  const blocks = data.blocks.filter(r => !book || r.id === book);
  const blocked = blocks.reduce((n, b) => n + b.codes.length, 0);
  const outcomes = new Map<keyof typeof orderResults, number>();
  for (const row of all) {
    outcomes.set(row.outcome, (outcomes.get(row.outcome) ?? 0) + 1);
  }
  return { all, review, related, blocks, blocked, outcomes, source: data.source, unreadable: data.unreadablePoints };
}

export type OrderSelection = ReturnType<typeof orderSelection>;
