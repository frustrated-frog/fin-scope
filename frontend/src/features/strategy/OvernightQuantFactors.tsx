import type { OvernightQuantEvaluation, OvernightQuantFactors, OvernightStockFactors } from './overnightTypes';

const originNames = { FORWARD: '当时冻结', REPLAY: '历史回放', LATE: '窗口结束后完成' };
const pct = (value?: number | null) => value == null ? '—' : `${(100 * value).toFixed(1)}%`;
const signed = (value: number | null, unit: string) => value == null ? '—'
  : `${value > 0 ? '+' : ''}${(value * 100).toFixed(unit ? 2 : 3)}${unit}`;
const ratio = (value?: number | null) => value == null ? '—' : `${value.toFixed(2)}×`;

export function OvernightFactorRanking({ data, onSelect }: { data: OvernightQuantFactors; onSelect: (code: string) => void }) {
  return <section className="overnight-factor-panel" aria-label="量化因子排序">
    <header><b>{originNames[data.origin]}</b><span>{data.poolDay ? `研究池 ${data.poolDay} · ${data.poolSize} 只 · 发布于 ${data.availableAt?.slice(0, 16).replace('T', ' ')}`
      : '决策前缺少上一交易日研究池'}</span></header>
    <p>候选 {data.rows?.length ?? 0} 只，研究池覆盖 {data.matchedCount} 只，{data.scoredCount} 只参与因子加权。
      排序分中，原预测概率的候选内百分位占 70%，研究池内动量、低波动和成交额比的平均百分位占 30%。缺因子沿用原分，缺模型概率留空。</p>
    <table><thead><tr><th>股票</th><th>原名次 → 新名次</th><th>上涨概率</th><th>排序分 / 100</th><th>20 日动量</th><th>20 日日波动</th><th>成交额比</th></tr></thead>
      <tbody>{data.rows?.map(row => <tr key={row.code}><th scope="row"><button type="button" onClick={() => onSelect(row.code)}>{row.name}</button>
        <small>{row.code} · {row.factors ? row.factorScore != null ? '已加权' : '因子或预测不全' : '未覆盖'}</small></th>
        <td>{row.baseRank != null ? `${row.baseRank} → ${row.quantRank}` : '—'}</td><td>{pct(row.probability)}</td>
        <td>{row.score == null ? '—' : (row.score * 100).toFixed(1)}</td>
        <td>{pct(row.factors?.values.relative_momentum_20)}</td><td>{pct(row.factors?.values.volatility_20)}</td>
        <td>{ratio(row.factors?.values.amount_ratio_20)}</td></tr>)}</tbody></table>
  </section>;
}

export function HoldingFactorContext({ context, stock }: { context: OvernightQuantFactors; stock?: OvernightStockFactors }) {
  return <p className="overnight-auto-detail-note">量化研究池 · {originNames[context.origin]} · {context.poolDay ?? '缺少已发布快照'} · {stock ? `20 日动量 ${pct(stock.values.relative_momentum_20)}　20 日日波动 ${pct(stock.values.volatility_20)}　成交额比 ${ratio(stock.values.amount_ratio_20)}`
      : context.poolDay ? '本期研究池未覆盖这只持仓' : '等待因子数据'}</p>;
}

export function OvernightFactorPerformance({ study }: { study: OvernightQuantEvaluation }) {
  return <>{study.sourceHistory && <section className="overnight-factor-panel"><header><b>量化池补选后的实际收益</b><span>{study.start} — {study.end}</span></header>
    {study.sourceHistory.length ? <table><thead><tr><th>尾盘 → 次日退出</th><th>完整配对 / 冻结窗口</th><th>原扫描前三</th><th>扩展前三</th></tr></thead>
      <tbody>{study.sourceHistory.map(g => <tr key={g.cutoff + g.target}><th>{g.cutoff} → {g.target === 'OPEN' ? '开盘' : g.target === 'CLOSE' ? '收盘' : g.target}</th>
        <td>{g.paired} / {g.windows}</td><td>{signed(g.base, '%')}</td><td>{signed(g.expanded, '%')}</td></tr>)}</tbody></table>
      : <p>等待首个按新名单冻结的尾盘窗口。两组按同一时点、相同费用和前三等权计算。</p>}</section>}
    <section className="overnight-factor-panel" aria-label="量化因子选股对照"><header><b>量化因子改善了前三名的收益吗？</b>
    <span>{study.start} — {study.end}</span></header>
    <p>两组使用同批候选，在决策后 5 分钟按开盘价代理入场，前三名等权，扣除原预测档案的往返成本。表中收益为完整配对窗口的平均值。只有两组入选股票均有可核验价格才计入当列期限。</p>
    {study.groups.length > 0 && <table><thead><tr><th>来源</th><th>决策 → 次日退出</th><th>配对 / 可排序窗口</th><th>更换前三成员</th><th>原预测扣费</th><th>因子排序扣费</th><th>差额 / 百分点</th></tr></thead>
      <tbody>{study.groups.map(g => <tr key={`${g.origin}-${g.cutoff}-${g.target}`}><th scope="row">{originNames[g.origin]}</th>
        <td>{g.cutoff} → {g.target === 'CLOSE' ? '收盘' : g.target}</td><td>{g.paired} / {g.windows}</td><td>{g.changed} 个窗口</td>
        <td>{signed(g.base, '%')}</td><td>{signed(g.quant, '%')}</td><td data-change={Math.sign(g.delta ?? 0)}>{signed(g.delta, '')}</td></tr>)}</tbody></table>}
    {!study.groups.some(g => g.origin === 'FORWARD' && g.paired > 0) && <p>当时冻结的新排序尚无完整配对收益。</p>}
  </section></>;
}
