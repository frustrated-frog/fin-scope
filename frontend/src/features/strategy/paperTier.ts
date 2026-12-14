export const paperTierLabels = { CORE: '核心模拟', EXPLORATORY: '探索模拟' } as const;
export type PaperTier = keyof typeof paperTierLabels;

export function paperTierNote(tier: PaperTier, reasons?: string[]) {
  if (tier === 'CORE') {
    return '两段回测扣费盈利且领先对照，留出期跑赢沪深 300。';
  }
  return reasons?.length ? reasons.join('、') + '。' : '回测表现未达到核心模拟条件，独立核算。';
}
