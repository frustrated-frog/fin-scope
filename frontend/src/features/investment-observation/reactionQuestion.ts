import { dateTime, signed, statusLabels, type ReactionSample, type RelatedEvent } from './reactionTypes';

const excerpt = (text: string, size: number) => text.length <= size ? text : text.slice(0, size) + '…';

export function reactionQuestion(sample: ReactionSample, overlaps?: RelatedEvent[]) {
  const calculation = sample.calculation;
  const relation = sample.relationNote?.split('；新闻原文')[0].split('。公司资料')[0];
  const context = overlaps === undefined ? '同期事件未核实' : overlaps.length
    ? `同期另有${overlaps.length === 100 ? '至少' : ''}${overlaps.length}件登记事项，包括` +
      overlaps.slice(0, 3).map(item => dateTime(item.publishedAt) + '《' + excerpt(item.title, 42) + '》').join('、')
    : '库内未见其他同期登记事项，仍需核查外部信息';
  const windows = calculation?.windows.map(item => {
    const result = item.status === 'READY' && item.relativeReturnPp != null
      ? `个股${signed(item.stockReturnPct, '%')}，相对基准${signed(item.relativeReturnPp, '个百分点')}`
      : item.status === 'READY' ? '相对表现缺失' : statusLabels[item.status];
    return `T+${item.sessions}（${item.endDate}）${result}`;
  }).join('，');
  return [
    `研究${sample.instrumentName ?? ''}（${sample.instrumentCode}）与《${excerpt(sample.title, 120)}》的关系。`,
    `来源公开于${dateTime(sample.publishedAt)}，系统捕获于${dateTime(sample.firstCapturedAt)}（北京时间）。`,
    `登记依据为“${excerpt(relation || '待核验', 100)}”。请核查公司角色及直接影响的证据。`,
    calculation && `以${calculation.baselineDate}收盘为起点，对照${calculation.benchmarkName}。${windows}。`,
    sample.refreshError && '本次行情更新失败，已有数据可能过时。',
    calculation?.warnings.find(warning => warning.includes('盘中')),
    context + '。',
    '请区分已知事实、可能机制与反证，说明其他同期解释和后续可验证的条件，避免将价格变化直接归因于单一事件。',
  ].filter(Boolean).join('');
}
