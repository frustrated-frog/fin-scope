import { CashStressPanel } from './CashStressPanel';
import { money, signed, tone, type CashStarts } from './longHorizonReport';
import { allNames, followupNames, type Attribution, type CashStress, type QualityGrowth } from './qualityGrowthReport';

type Selection = { data: QualityGrowth; rule: string };
type Row = Attribution['rows'][string];

export function CoverageEffect({ data, rule }: Selection) {
  const { signals, excluded, selections } = data.followup!;
  const keys = ['EP_ONLY', 'REPORT', ...Object.keys(followupNames)];
  const count = signals.map(s => s.vetoed);
  return <section className="lh-panel lh-q-table">
    <header><h4>缺少可比数据的股票</h4><span>{signals.length} 次调仓 · 按席次累计</span></header>
    <table aria-label="排序与最终目标中的缺数席次">
      <thead><tr><th>规则</th><th>前 20 缺数</th><th>前 40 缺数</th><th>目标缺数</th><th>其中非通用报表</th></tr></thead>
      <tbody>{keys.map(k => <tr key={k} data-active={k === rule}>
        <th scope="row">{k === 'EP_ONLY' ? '原组合' : allNames[k]}</th>
        <td>{money(signals.reduce((n, s) => n + s.raw[k].top20, 0))}</td>
        <td>{money(signals.reduce((n, s) => n + s.raw[k].top40, 0))}</td>
        <td>{money(selections[k].missing)}</td><td>{money(excluded[k].scope ?? 0)}</td>
      </tr>)}</tbody>
    </table>
    <p>前两列看初始排序。经过留仓缓冲和相关性限制后，共有 {money(selections.EP_ONLY.total)} 个目标席次。
      {rule === 'CASH_VETO' ? '现金流筛查每月排除 ' + Math.min(...count) + ' 至 ' + Math.max(...count) + ' 只备选股。' :
        '给缺数股打中性分仍会改变名次。保留原名次也无法保证最终入选。'}</p>
  </section>;
}

function Leaders({ entries, label }: { entries: Row['positive']; label: string }) {
  return <section className="lh-panel lh-q-table">
    <header><h4>{label}</h4><span>按股票汇总 · 最多 5 只</span></header>
    <table aria-label={label}>
      <thead><tr><th>证券</th><th>最后入账日</th><th>损益差 / 元</th><th>贡献 / 百分点</th></tr></thead>
      <tbody>{entries.map(item => <tr key={item.code}>
        <th scope="row"><code>{item.code}</code>　{item.name ?? '当日缺名称'}</th>
        <td>{item.at}</td><td className={tone(item.pnl)}>{item.pnl > 0 && '+'}{money(item.pnl)}</td>
        <td className={tone(item.contribution)}>{signed(item.contribution)}</td>
      </tr>)}
        {!entries.length && <tr><td colSpan={4}>没有这个方向的贡献</td></tr>}
      </tbody>
    </table>
  </section>;
}

function Breakdown({ row, rule }: { row: Row; rule: string }) {
  const top = row.positive.slice(0, 3);
  const rest = row.full.net - top.reduce((n, s) => n + s.contribution, 0);
  const lines = { ...row.annual, '全期': row.full };
  return <section className="lh-panel lh-q-table">
    <header><h4>{allNames[rule]} 相对原组合</h4><span>贡献按初始本金计 · 百分点</span></header>
    <table aria-label="逐年损益差归因">
      <thead><tr><th>期间</th><th>仅所选</th><th>仅原组合</th><th>两者共有</th><th>总差额</th></tr></thead>
      <tbody>{Object.entries(lines).map(([year, v]) => <tr key={year} data-active={year === '全期'}>
        <th scope="row">{year}</th>
        {[v.added, v.omitted, v.shared, v.net].map((n, i) => <td key={i} className={tone(n)}>{signed(n)}</td>)}
      </tr>)}</tbody>
    </table>
    <p>逐日按股票分组，所选损益减去原组合损益。仅原组合持有的股票赚钱时，这一项为负。
      费用节省 {signed(row.costSaving)}、分红应收差 {signed(row.distribution)} 已含在合计中。</p>
    {!!top.length && <p>暂扣前 {top.length} 只的正贡献，剩余差额为 <b className={tone(rest)}>{signed(rest)} 个百分点</b>。
      此处只减账面贡献，没有剔除股票重跑。</p>}
  </section>;
}

export function QualityChanges({ data, rule, stress, original }: Selection & {
  stress?: CashStress; original: CashStarts;
}) {
  const row = data.attribution!.rows[rule];
  const chosen = (rule in followupNames ? data.followup! : data).selections[rule];
  return <>
    <div className="lh-pair lh-q-pair">
      <Breakdown row={row} rule={rule} />
      {rule === 'CASH_VETO' && stress ? <CashStressPanel report={stress} original={original} /> :
        <CoverageEffect data={data} rule={rule} />}
      <Leaders entries={row.positive} label="正贡献最大" />
      <Leaders entries={row.negative} label="负贡献最大" />
    </div>
    <div className="lh-line">
      <span>{allNames[rule]} 与原组合有 {money(chosen.changed)} 个目标席次不同，共 {money(chosen.total)} 个。证券名取最后入账日行情。</span>
      <span>仅比较全期基准成本账户 · 归因 {data.attribution!.digest.slice(0, 12)}</span>
    </div>
  </>;
}
