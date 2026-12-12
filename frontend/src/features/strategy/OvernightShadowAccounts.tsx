import { useState } from 'react';
import type { ShadowAccount } from './overnightShadowTypes';
import { percent } from './OvernightHorizons';

export function ShadowAccounts({ books, labels }: {
  books: Array<ShadowAccount & { method: string }>; labels: Record<string, string>;
}) {
  const [capital, setCapital] = useState(10000);
  const accounts = books.filter(a => a.capital === capital);
  return <><div className="overnight-window-filter" role="group" aria-label="模拟本金">
        <b>前三整手模拟 · 次日 10:00 退出</b>{[10000, 100000].map(v => <button type="button" key={v} aria-pressed={capital === v} onClick={() => setCapital(v)}>{v / 10000} 万元</button>)}
        {accounts.length > 0 && <span>估值截至 {accounts[0].end} · 含滑点、佣金和印花税</span>}</div>
        {accounts.length > 0 ? <table><thead><tr><th>独立账户</th><th>窗口数</th><th>累计收益</th><th>最大回撤</th><th>费用 / 元</th><th>成交 / 未成交</th><th>余仓 / 告警</th></tr></thead>
          <tbody>{accounts.map(a => <tr key={a.method}><th>{labels[a.method]}</th><td>{a.windows}</td><td data-change={Math.sign(a.return)}>{percent(a.return)}</td>
            <td>{percent(a.drawdown)}</td><td>{a.fees.toFixed(2)}</td><td>{a.fills} / {a.unfilled}</td><td>{a.remaining} / {a.warnings}</td></tr>)}</tbody></table> : <p>所选本金暂无账户记录。</p>}
        <p>每只分配可用资金的三分之一，受整手和五分钟成交量限制。未卖出则跨日持有，除权、权益未知或沿用估值会记录告警。</p></>;
}
