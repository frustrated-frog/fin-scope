import { dateTime, signed, subtypeLabels } from './reactionTypes';

type Value = number | null;
export interface Lead {
  id: number;
  code: string;
  name: string | null;
  title: string;
  subtype: string;
  publishedAt: string;
  registeredAt: string;
  capturedAt: string | null;
  backfill: boolean;
  relation: string | null;
  watched: boolean;
  followed: boolean;
  sameWindow: number;
  failed: boolean;
  firstSession: string | null;
  lastSession: string | null;
  sessions: number;
  beforePp: Value;
  relativePp: Value;
  volumeRatio: Value;
  sector?: { name: string; membershipDate: string; date: string; return5d: Value; excess5d: Value; netInflow: Value } | null;
  scan?: { date: string; rank: Value; admitted: boolean } | null;
  accounts?: { period: string; published: string; revenueGrowth: Value; profitGrowth: Value; cashConversion: Value } | null;
  flow?: { date: string; netInflow: Value } | null;
}

export interface Opportunities {
  from: string; asOf: string; revision: number; truncated: boolean; leads: Lead[];
}

export interface StudyDay {
  entryDate: string; exitDate: string; samples: number; fullPp: number; netPct: number; indexPct: number; netPp: number;
  examples: { id: number; name: string | null; code: string; netPct: number; netPp: number }[];
}

export type StudyOptions = { exit: number; afternoon: boolean; isolated: boolean; costBp: number };
export type Study = StudyOptions & {
  id: number; subtype: string; from: string; asOf: string; total: number; repeats: number; late: number;
  mixed: number; pending: number; missing: number; included: number; dates: number; positiveDates: Value;
  meanFullPp: Value; meanNetPct: Value; meanIndexPct: Value; meanNetPp: Value; medianNetPp: Value; daily: StudyDay[];
};

export const lanes = {
  all: '全部线索', lag: '强行业 · 股价滞后', active: '放量走强', caution: '反向线索', waiting: '待首日收盘', mine: '自选与关注',
};
export type Lane = keyof typeof lanes;
export const laneNotes: Record<Lane, string> = {
  all: '合同、业绩、回购和自选标题主体 · 同股集中展示',
  lag: '行业近五日上涨且领先行业均值，个股披露前五日落后沪深300。两个窗口分别标注。',
  active: '最近已观察日的成交量至少为事前五日均量的 1.5 倍，事件后累计跑赢沪深300。',
  caution: '合同澄清或终止、回购终止、归母利润同比为负、个股资金净流出，或披露后落后沪深300至少 2 个百分点。',
  waiting: '首个观察日尚未收盘。已到期但缺行情的记录单独标注。',
  mine: '来自当前自选股票或已关注的事件。',
};

export function contrary(row: Lead) {
  const reasons: string[] = [];
  if (['CONTRACT_DENIED', 'CONTRACT_TERMINATED', 'REPURCHASE_TERMINATED'].includes(row.subtype)) {
    reasons.push(subtypeLabels[row.subtype]);
  }
  if ((row.accounts?.profitGrowth ?? 0) < 0) {
    reasons.push('归母利润同比下降');
  }
  if ((row.flow?.netInflow ?? 0) < 0) {
    reasons.push('个股资金净流出');
  }
  if (!row.failed && (row.relativePp ?? 0) <= -2) {
    reasons.push('披露后相对落后至少 2 pp');
  }
  return reasons;
}

export function matches(row: Lead, lane: Lane, asOf: string) {
  switch (lane) {
    case 'lag': return !row.failed && (row.sector?.excess5d ?? 0) > 0 && (row.sector?.return5d ?? 0) > 0 && (row.beforePp ?? 0) < 0;
    case 'active': return !row.failed && (row.relativePp ?? 0) > 0 && (row.volumeRatio ?? 0) >= 1.5;
    case 'waiting': return !row.failed && row.sessions === 0 && !!row.firstSession && row.firstSession + 'T15:00' > asOf;
    case 'mine': return row.watched || row.followed;
    case 'caution': return contrary(row).length > 0;
    case 'all': return true;
  }
}

// 保留同股所有事项。默认优先近期、有跨来源材料的专项事件，不按事后收益挑选。
export function companies(rows: Lead[], sort: string) {
  const byCode = new Map<string, Lead[]>();
  for (const row of rows) {
    const group = byCode.get(row.code);
    if (group) {
      group.push(row);
    } else {
      byCode.set(row.code, [row]);
    }
  }
  const evidence = (row: Lead) => Number(!!row.sector) + Number(!!row.accounts) + Number(row.flow?.netInflow != null);
  const compare = (a: Lead, b: Lead) => {
    const time = b.publishedAt.localeCompare(a.publishedAt) || b.id - a.id;
    if (sort === 'recent') {
      return time;
    }
    if (sort === 'relative') {
      return ((b.failed ? null : b.relativePp) ?? -Infinity) - ((a.failed ? null : a.relativePp) ?? -Infinity) || time;
    }
    return b.publishedAt.slice(0, 10).localeCompare(a.publishedAt.slice(0, 10))
      || Number(a.subtype === 'DIRECT_COMPANY_ACTION') - Number(b.subtype === 'DIRECT_COMPANY_ACTION')
      || evidence(b) - evidence(a) || time;
  };
  return Array.from(byCode.values(), group => group.sort(compare)).sort((a, b) => compare(a[0], b[0]));
}

export function verification(row: Lead) {
  if (row.subtype === 'CONTRACT_AWARDED' || row.subtype === 'CONTRACT_PROPOSED') {
    return '核对是否已正式签约、履约期限及公司实际承担份额。';
  }
  if (row.subtype.startsWith('CONTRACT_')) {
    return '核对合同买卖方、约束性和实际履约进度，采购额不能直接计作收入。';
  }
  if (row.subtype.startsWith('REPURCHASE_')) {
    return '对照回购预案、实际支付和股份用途，区分融资支持、股东披露与已执行回购。';
  }
  if (row.subtype.startsWith('EARNINGS_')) {
    return '核对同口径单季盈利、非经常损益与经营现金流，查找预告到正式财报的变化。';
  }
  return '查证公司在事件中的角色、直接影响及相反证据。';
}

export function researchDraft(row: Lead, asOf: string, study?: Study) {
  const warnings = contrary(row);
  const data = row.accounts;
  return [
    `请研究${row.name || row.code}（${row.code}）的${subtypeLabels[row.subtype]}，原始标题为《${row.title}》。`,
    `北京时间公开于${dateTime(row.publishedAt)}，捕获于${dateTime(row.capturedAt ?? undefined)}，登记于${dateTime(row.registeredAt)}。`,
    row.backfill && '此条为历史补录。',
    row.relation && `关联依据为${row.relation.replace(/[。；]+$/, '')}。`,
    `以下是截至${dateTime(asOf)}的研究材料，请区分披露当时可知的信息与后续变化。`,
    row.sector && `${row.sector.date} 的${row.sector.name}近五日${signed(row.sector.return5d, '%')}，相对行业均值${signed(row.sector.excess5d, ' pp')}。`,
    data && `${data.period}合并报表营收同比${signed(data.revenueGrowth, '%')}，归母利润同比${signed(data.profitGrowth, '%')}。`,
    row.flow?.netInflow != null && `${row.flow.date}个股主力净流入${row.flow.netInflow}元。`,
    !row.failed && row.beforePp != null && `披露前五日相对沪深300为${signed(row.beforePp, ' pp')}。`,
    !row.failed && row.volumeRatio != null && `最近观察日成交量为事前五日均量的${row.volumeRatio.toFixed(2)}倍。`,
    row.failed ? '行情更新失败，请重新核实。' : row.relativePp != null
      ? `截至${row.lastSession}收盘，相对沪深300为${signed(row.relativePp, ' pp')}。` : '事件后暂无可用收盘表现。',
    row.sameWindow > 1 && `搜索区间内同股同首日有${row.sameWindow}条披露，需排查共同影响。`,
    warnings.length && `反向线索包括${warnings.join('、')}。`,
    study && study.id === row.id && study.meanNetPp != null &&
      `公开前180日同类样本按首日${study.afternoon ? '14:45' : '09:30'}前已知、${study.isolated ? '剔除' : '保留'}共现事项，首日收盘至T+${study.exit}收盘、往返${study.costBp}bp假设，${study.included}条、${study.dates}个首日等权，扣费相对均值${signed(study.meanNetPp, ' pp')}。仅为日线代理，非成交收益。`,
    verification(row), '列出可追溯的证据、反证与下一验证时间。不要将同现解释为因果。',
  ].filter(Boolean).join('');
}
