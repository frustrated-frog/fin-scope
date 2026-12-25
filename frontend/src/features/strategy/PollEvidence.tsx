export const pollPhases: Record<string, string> = { SELECTING: '选择订阅', FETCHING: '请求行情', EVALUATING: '行情已汇总', COMPLETE: '轮询完成', FAILED: '轮询异常' };
export const accountOutcomes: Record<string, string> = { NO_FRESH_BAR: '没有可用当期行情', WAITING_FOR_QUOTES: '等待更多报价',
  WINDOW_EXPIRED: '超出五分钟决策窗口，未入账',
  IN_PROGRESS: '上一轮账户计算中', ALREADY_PROCESSED: '该时点已处理', WAITING_FOR_ACTIONS: '等待核验公司行为',
  STRATEGY_ERROR: '策略运行失败', REVISION_CONFLICT: '账户状态已变更', COMMITTED: '决策已入账' };

export type PollWindow = {
  at: string; polls: number; firstPoll?: string; previous?: string; next?: string; suspendedMs?: number;
};

export function PollColumns() {
  return <>
    <th title="收线后第 3 秒至第 300 秒之间启动的轮询">窗口内启动</th>
    <th>前后两轮启动</th>
    <th>两轮间休眠</th>
  </>;
}

export function PollEvidence({ evidence }: { evidence?: PollWindow }) {
  if (!evidence) {
    return <td colSpan={3}>无轮询证据</td>;
  }
  const { polls, firstPoll, previous, next, suspendedMs } = evidence;
  if (polls) {
    return <>
      <td>{polls} 次</td>
      <td colSpan={2}>首轮 {firstPoll?.slice(11, 19) ?? '时刻缺失'}，需核对当期行情和账户</td>
    </>;
  }
  const measured = previous && next && suspendedMs != null;
  return <>
    <td>{previous || next ? '0 次' : '无启动记录'}</td>
    <td>{previous?.slice(11, 19) ?? '缺前轮'} → {next?.slice(11, 19) ?? '缺后轮'}</td>
    <td>{measured ? (suspendedMs / 1000).toFixed(1) + ' 秒' : '未测量'}</td>
  </>;
}

export function PollNote() {
  return <p>统计收线后第 3 至 300 秒内启动的共同轮询。前后两轮只在同一交易时段内查找。休眠时长覆盖两轮之间的整段，多个漏点可能共用同一段，不能累加。缺少测量时无法据此判定休眠。</p>;
}
