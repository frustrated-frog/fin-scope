import { amount, pct } from './deskPerformance';

const arms = [
  ['cash', '空仓'],
  ['original', '原规则建仓'],
  ['lots', '整手分配'],
] as const;

interface ObservationLeg {
  net: number | null;
  fees: number;
  fills: number;
  status: string;
  targets: Record<string, number>;
  events: { at: string; code: string; side: string; action: string; reason?: string; fee?: number; quantity?: number }[];
}

export interface AllocationCohort {
  formed: string;
  due: string;
  signalAt?: string;
  capital: number;
  settled: boolean;
  originalBlocks: Record<string, string | null>;
  originalLimits: Record<string, Record<string, string>>;
  arms: Record<(typeof arms)[number][0], ObservationLeg>;
  candidates: Record<string, ObservationLeg>;
}

function stamp(value: string) {
  return value.slice(0, 16).replace('T', ' ');
}

export function AllocationObservation({ rows, name }: { rows: AllocationCohort[]; name: (code: string) => string }) {
  const comparable = rows.filter(row => row.settled && arms.every(([key]) => row.arms[key].net != null));
  return <section className="rw-panel paper-glass" aria-label="独立建仓对照">
    <header><h4>独立建仓对照</h4><span>{comparable.length} / {rows.length} 批已取得可比结果</span></header>
    <div className="rw-body">
      <p>每天尾盘以同批信号和等额现金开立独立观察批次，到期退出。整手组按原候选排序分配，
        检查整手、资金、费用和波动率。原规则组保留预期收益门槛，整手组观察被该门槛拦下的机会。各批收益单独计算。</p>
      {!rows.length && <p>等待下一次有效的 14:45 决策。收益在该批次完成退出后显示。</p>}
      {!!comparable.length && <table>
        <thead><tr><th>同批已结算样本</th>{arms.map(([key, label]) => <th key={key}>{label}</th>)}</tr></thead>
        <tbody><tr><th>平均扣费收益</th>{arms.map(([key]) =>
          <td key={key}>{pct(comparable.reduce((sum, row) => sum + (row.arms[key].net ?? 0), 0) / comparable.length)}</td>)}</tr></tbody>
      </table>}
      {rows.map((row, i) => <details key={row.formed} open={i === 0 || undefined}>
        <summary>{stamp(row.formed)} · {row.settled ? '已结束' : '观察中'} · 计划到期 {stamp(row.due)}</summary>
        <p>每组本金 {amount(row.capital)} 元{row.signalAt && ' · 信号 ' + stamp(row.signalAt)}</p>
        <table>
          <thead><tr><th>对照</th><th>扣费收益</th><th>费用 / 元</th><th>成交</th><th>状态</th></tr></thead>
          <tbody>{arms.map(([key, label]) => {
            const leg = row.arms[key];
            return <tr key={key}><th>{label}</th><td>{pct(leg.net)}</td><td>{amount(leg.fees)}</td>
              <td>{leg.fills} 笔</td><td>{leg.status}</td></tr>;
          })}</tbody>
        </table>
        <details><summary>候选、目标股数与撮合结果</summary>
          {Object.entries(row.candidates).map(([code, leg]) => {
            const ruleLimit = row.originalLimits.FULL?.[code] ?? row.originalBlocks.FULL;
            return <div key={code}>
              <p>{name(code)} {code} · 原组目标 {row.arms.original.targets[code] ?? 0} 股 · 整手组目标 {row.arms.lots.targets[code] ?? 0} 股
                {ruleLimit && ' · ' + ruleLimit}</p>
              <p>单股独立观察 {pct(leg.net)} · 费用 {amount(leg.fees)} 元 · {leg.status}</p>
              {leg.events.map((event, j) => <p key={j}>{stamp(event.at)} · {event.side === 'BUY' ? '买入' : '卖出'} · {event.action}
                {event.quantity && ' ' + event.quantity + ' 股'}{event.action !== '成交' && event.reason && ' · ' + event.reason}</p>)}
            </div>;
          })}
        </details>
      </details>)}
    </div>
  </section>;
}
