import { useState } from 'react';
import { orderText, type Signal } from './MinuteLedger';

type DeadlineRow = {
  id: number; at: string; started: string; finished: string; overtimeMs: number;
  outcome: 'COMMITTED' | 'WINDOW_EXPIRED';
  signals?: (Signal & { code: string; availableAt: string })[];
  unverifiedSignals?: number;
};
export type DeadlineAudit = {
  accounts: number; committed: number; late: number; expired: number; unverified: number; rows: DeadlineRow[];
};

function clock(value: string, day: string) {
  const prefix = value.startsWith(day) ? '' : value.slice(0, 10) + ' ';
  return prefix + value.slice(11, value[19] === '.' ? 23 : 19);
}

function Releases({ row, day }: { row: DeadlineRow; day: string }) {
  if (row.outcome === 'WINDOW_EXPIRED') {
    return <>已回滚，未入账</>;
  }
  if (!row.signals) {
    return <>缺少可核对的账本事件</>;
  }
  return <>
    {row.signals.map((signal, index) => <div key={index} title={signal.availableAt}>
      <b className="mn-alert">{signal.code} · {clock(signal.availableAt, day)}</b> {orderText(signal)}
    </div>)}
    {row.unverifiedSignals ? <div>另有 {row.unverifiedSignals} 条信号时间待核实</div>
      : !row.signals.length && '未见晚发信号'}
  </>;
}

export function MinuteDeadlines({ audit, day, active, locate }: {
  audit: DeadlineAudit; day: string; active: string; locate: (at: string) => void;
}) {
  const [open, setOpen] = useState(() => {
    const linked = new URLSearchParams(window.location.search).get('minuteAt');
    return audit.rows.some(row => row.at === linked);
  });
  if (!audit.accounts) {
    return <p className="mn-note">全账户时限 · 当日缺少入账或过期回滚的轮询记录</p>;
  }
  const signals = audit.rows.reduce((count, row) => count + (row.signals?.length ?? 0), 0);
  return <details className="mn-deadlines" open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>普通模拟时限 · {audit.accounts} 个账户 · 可核对入账 {audit.committed.toLocaleString('zh-CN')} 次
      {audit.late > 0 && <span className="mn-alert"> · 其中结束偏晚 {audit.late} 次</span>}
      {signals > 0 && <span className="mn-alert"> · 确认晚发 {signals} 条信号</span>}
      <span className={audit.expired ? 'mn-alert' : ''}> · 过期回滚 {audit.expired} 次</span>
      {audit.unverified > 0 && <span> · 时间待核实 {audit.unverified} 次</span>}
    </summary>
    {audit.rows.length > 0 && <div className="mn-table">
      <table aria-label="普通模拟各账户跨窗口记录">
        <thead><tr><th>收线</th><th>账户</th><th>轮次启动</th><th>处理结束</th>
          <th>超出（秒）</th><th>账本结果</th><th>晚发信号可用时刻与当日结果</th>
        </tr></thead>
        <tbody>{audit.rows.map(row => <tr key={row.id + '-' + row.started} aria-current={row.at === active}>
          <th scope="row"><button type="button" onClick={() => locate(row.at)}
            aria-label={'定位 #' + row.id + ' 收线 ' + row.at}>{row.at}</button></th>
          <td>#{row.id}</td>
          <td title={row.started}>{clock(row.started, day)}</td>
          <td title={row.finished}>{clock(row.finished, day)}</td>
          <td>{(row.overtimeMs / 1000).toFixed(3)}</td>
          <td>{row.outcome === 'WINDOW_EXPIRED' ? '过期回滚' : '已入账'}</td>
          <td><Releases row={row} day={day} /></td>
        </tr>)}</tbody>
      </table>
    </div>}
    <p className="mn-note">这里统计当天所有普通模拟账户有记录的入账和过期回滚。处理结束可能晚于入账，只有信号可用时刻超过收线后 300 秒才标为晚发。点击收线可查看当时的共同轮询。</p>
  </details>;
}
