import type { DailyInputs, OvernightAutomationJob, OvernightQuantEvaluation, OvernightQuantFactors, OvernightStockFactors } from './overnightTypes';

const originNames = { FORWARD: '当时冻结', REPLAY: '历史回放', LATE: '窗口结束后完成' };
const pct = (value?: number | null) => value == null ? '—' : `${(100 * value).toFixed(1)}%`;
const signed = (value: number | null, unit: string) => value == null ? '—'
  : `${value > 0 ? '+' : ''}${(value * 100).toFixed(unit ? 2 : 3)}${unit}`;
const ratio = (value?: number | null) => value == null ? '—' : `${value.toFixed(2)}×`;

const factorFields = ['relative_momentum_20', 'volatility_20', 'amount_ratio_20'] as const;

function factorReadings(row: NonNullable<OvernightQuantFactors['rows']>[number], daily: DailyInputs | undefined, day: string | null) {
  const pool = row.factors?.values;
  const hasDaily = daily?.status === 'AVAILABLE' && !!daily.day && (!day || daily.day === day);
  const individual = hasDaily ? daily.values : undefined;
  const value = (field: typeof factorFields[number]) => pool?.[field] ?? individual?.[field];
  const supplemented = factorFields.some(field => pool?.[field] == null && individual?.[field] != null);
  const complete = factorFields.every(field => value(field) != null);
  let source = '研究池快照';
  if (supplemented) {
    source = daily?.origin === 'REPLAY' ? '个股日线回放' : '个股日线';
    if (pool && factorFields.some(field => pool[field] != null)) {
      source = `研究池＋${source}`;
    }
  } else if (!pool) {
    source = daily?.status === 'MISSING_DAILY_INPUT' ? '完整日线不足'
      : daily?.status === 'DAILY_SOURCE_UNAVAILABLE' ? '日线来源暂不可用'
      : daily?.day && day && daily.day !== day ? '日线日期与窗口不符' : '本窗口缺少因子读数';
  }
  const weighted = row.factorScore != null;
  return { row, complete, source, basisDay: day ?? daily?.day, weighted,
    momentum: value('relative_momentum_20'), volatility: value('volatility_20'), amountRatio: value('amount_ratio_20') };
}

export function OvernightFactorRanking({ data, results, onSelect }: {
  data: OvernightQuantFactors; results: OvernightAutomationJob['results']; onSelect: (code: string) => void;
}) {
  const individual = new Map(results?.map(r => [r.instrumentCode, r.dailyInputs]));
  const rows = (data.rows ?? []).map(row => factorReadings(row, individual.get(row.code), data.poolDay ?? data.expectedPoolDay));
  return <section className="overnight-factor-panel" aria-label="量化因子排序">
    <header><b>{originNames[data.origin]}</b><span>{data.poolDay ? `研究池 ${data.poolDay} · ${data.poolSize} 只 · 发布于 ${data.availableAt?.slice(0, 16).replace('T', ' ')}`
      : '决策前缺少上一交易日研究池'}</span></header>
    <p>三项因子齐全 {rows.filter(r => r.complete).length} / {rows.length} 只，参与加权 {rows.filter(r => r.weighted).length} 只。
      参与加权的股票按原预测概率排名占 70%、研究池因子排名占 30% 计分。其余有预测的股票沿用原分，个股日线用于补充展示。</p>
    <table><thead><tr><th>股票</th><th>原名次 → 新名次</th><th>上涨概率</th><th>排序分 / 100</th><th>20 日动量</th><th>20 日日波动</th><th>成交额比</th></tr></thead>
      <tbody>{rows.map(({ row, source, basisDay, weighted, momentum, volatility, amountRatio }) => <tr key={row.code}><th scope="row"><button type="button" onClick={() => onSelect(row.code)}>{row.name}</button>
        <small title={basisDay ? `因子日期 ${basisDay}` : undefined}>{row.code} · {source} · {weighted ? '已加权' : row.baseRank != null ? '沿用原分' : '缺少可排名预测'}</small></th>
        <td>{row.baseRank != null ? `${row.baseRank} → ${row.quantRank}` : '—'}</td><td>{pct(row.probability)}</td>
        <td>{row.score == null ? '—' : (row.score * 100).toFixed(1)}</td>
        <td>{pct(momentum)}</td><td>{pct(volatility)}</td><td>{ratio(amountRatio)}</td></tr>)}</tbody></table>
  </section>;
}

export function HoldingFactorContext({ context, stock }: { context: OvernightQuantFactors; stock?: OvernightStockFactors }) {
  return <p className="overnight-auto-detail-note">量化研究池 · {originNames[context.origin]} · {context.poolDay ?? '缺少已发布快照'} · {stock ? `20 日动量 ${pct(stock.values.relative_momentum_20)}　20 日日波动 ${pct(stock.values.volatility_20)}　成交额比 ${ratio(stock.values.amount_ratio_20)}`
      : context.poolDay ? '本期研究池未覆盖这只持仓' : '等待因子数据'}</p>;
}

export function OvernightFactorPerformance({ study }: { study: OvernightQuantEvaluation }) {
  return <>{study.sourceHistory && <section className="overnight-factor-panel"><header><b>量化池补选后的实际收益</b><span>{study.start} — {study.end}</span></header>
    {study.sourceHistory.length ? <table><thead><tr><th>尾盘 → 次日退出</th><th>完整配对 / 冻结窗口</th><th>原扫描前三</th><th>扩展前三</th></tr></thead>
      <tbody>{study.sourceHistory.map(g => <tr key={g.cutoff + g.target + g.poolVersion}><th>{g.poolVersion === 'overnight-diverse-v2' ? '多策略' : '动量低波'} · {g.cutoff} → {g.target === 'OPEN' ? '开盘' : g.target === 'CLOSE' ? '收盘' : g.target}</th>
        <td>{g.paired} / {g.windows}</td><td data-change={Math.sign(g.base ?? 0)}>{signed(g.base, '%')}</td><td data-change={Math.sign(g.expanded ?? 0)}>{signed(g.expanded, '%')}</td></tr>)}</tbody></table>
      : <p>等待首个按新名单冻结的尾盘窗口。两组按同一时点、相同费用和前三等权计算。</p>}</section>}
    <section className="overnight-factor-panel" aria-label="量化因子选股对照"><header><b>量化因子改善了前三名的收益吗？</b>
    <span>{study.start} — {study.end}</span></header>
    <p>两组使用同批候选，在决策后 5 分钟按开盘价代理入场，前三名等权，扣除原预测档案的往返成本。表中收益为完整配对窗口的平均值。只有两组入选股票均有可核验价格才计入当列期限。</p>
    {study.groups.length > 0 && <table><thead><tr><th>来源</th><th>决策 → 次日退出</th><th>配对 / 可排序窗口</th><th>更换前三成员</th><th>原预测扣费</th><th>因子排序扣费</th><th>差额 / 百分点</th></tr></thead>
      <tbody>{study.groups.map(g => <tr key={`${g.origin}-${g.cutoff}-${g.target}`}><th scope="row">{originNames[g.origin]}</th>
        <td>{g.cutoff} → {g.target === 'CLOSE' ? '收盘' : g.target}</td><td>{g.paired} / {g.windows}</td><td>{g.changed} 个窗口</td>
        <td data-change={Math.sign(g.base ?? 0)}>{signed(g.base, '%')}</td><td data-change={Math.sign(g.quant ?? 0)}>{signed(g.quant, '%')}</td><td data-change={Math.sign(g.delta ?? 0)}>{signed(g.delta, '')}</td></tr>)}</tbody></table>}
    {!study.groups.some(g => g.origin === 'FORWARD' && g.paired > 0) && <p>当时冻结的新排序尚无完整配对收益。</p>}
  </section></>;
}
