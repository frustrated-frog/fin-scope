import { amount, pct } from './deskPerformance';

export interface ContinuousComparisonGroup {
  capital: number;
  dates: string[];
  cashNet: number | null;
  benchmark: number | null;
  accounts: {
    id: number;
    mode: 'LOTS' | 'LOTS_GATE' | 'ORIGINAL';
    net: number | null;
    started: string;
    fills: number;
    fees: number;
    minCommissionExtra?: number | null;
    closes: number;
    lifecycle: string;
  }[];
}

export function ContinuousAllocationComparison({ groups, onAccount }: {
  groups: ContinuousComparisonGroup[];
  onAccount: (id: number) => void;
}) {
  return <section className="rw-panel paper-glass" aria-label="连续建仓对照">
    <header><h4>连续建仓对照</h4><span>同一信号规则 · 两档虚拟本金</span></header>
    <div className="rw-body">
      <p>每组独立持仓、换仓和退出。原规则组保留预期净增益门槛，两组使用相同整手分配，分别保留和移除预期净增益门槛。表中收益均扣费并截至共同收盘日。</p>
      {groups.map(group => <article key={group.capital}>
        <p>本金 {amount(group.capital)} 元 · {group.dates.length
          ? group.dates[0] + ' 至 ' + group.dates[group.dates.length - 1] + ' · ' + group.dates.length + ' 个共同收盘日'
          : '等待首个共同收盘日'}</p>
        <table>
          <thead><tr>{['方案','累计收益','相对沪深 300','费用 / 元','最低佣金额外支出 / 元','成交','收盘日'].map(x => <th key={x}>{x}</th>)}</tr></thead>
          <tbody>
            <tr><th>空仓基准</th><td>{pct(group.cashNet)}</td>
              <td>{pct(group.cashNet == null || group.benchmark == null ? null : group.cashNet - group.benchmark)}</td>
              <td>{group.cashNet == null ? '—' : '0'}</td><td>{group.cashNet == null ? '—' : '0'}</td>
              <td>{group.cashNet == null ? '—' : '0'}</td><td>{group.dates.length}</td></tr>
            {group.accounts.map(account => <tr key={account.id}>
              <th><button onClick={() => onAccount(account.id)}>{account.mode === 'LOTS' ? '整手分配' : account.mode === 'LOTS_GATE' ? '整手分配（保留门槛）' : '原规则'} #{account.id} ↗</button></th>
              <td>{pct(account.net)}</td>
              <td>{pct(account.net == null || group.benchmark == null ? null : account.net - group.benchmark)}</td>
              <td>{account.net == null ? '—' : amount(account.fees)}</td>
              <td>{account.minCommissionExtra == null ? '—' : amount(account.minCommissionExtra)}</td>
              <td>{account.net == null ? '—' : account.fills}</td><td>{account.closes}</td>
            </tr>)}
          </tbody>
        </table>
      </article>)}
    </div>
  </section>;
}
