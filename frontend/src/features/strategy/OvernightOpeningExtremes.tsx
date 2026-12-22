import type { OpeningExtremes, OpeningExtremeScore } from './overnightTailSelectionTypes';

function Scores({ label, scores }: { label: string; scores: [string, OpeningExtremeScore][] }) {
  return <table className="on-extreme-scores" aria-label={label}>
    <thead><tr>
      <th>依据</th><th>入选</th><th>结算</th><th>强涨</th><th>误报</th>
      <th>未涨</th><th>跌 ≥1%</th><th>已核强涨</th>
    </tr></thead>
    <tbody>{scores.map(([name, s]) => <tr key={name}>
      <th scope="row">{name}</th><td>{s.alerts}</td><td>{s.settled}</td>
      <td>{s.settled ? s.hits : '—'}</td><td>{s.settled ? s.falseAlarms : '—'}</td>
      <td>{s.settled ? s.nonUp : '—'}</td><td>{s.settled ? s.drops : '—'}</td>
      <td>{s.verified ? `${s.verifiedHits} / ${s.verified}` : '—'}</td>
    </tr>)}</tbody>
  </table>;
}

export function OvernightOpeningExtremes({ stats }: { stats?: OpeningExtremes }) {
  if (!stats) {
    return <p className="on-check-empty">取价中，09:40 后按当时有效报价确定名次和同量对照。</p>;
  }
  const { quarter } = stats;
  return <div className="on-check-grid">
    <section className="on-check-block">
      <h5>每日前 25%<span>{stats.days} 日结算 {stats.samples} 只次 · {stats.samples ? `强涨 ${stats.strong}` : '待结算'}</span></h5>
      <Scores label="强涨与波动排序对照" scores={[
        ['上涨概率', quarter.direction], ['双向波动', quarter.swing], ['强涨概率', quarter.trial],
      ]} />
      <p>强涨指后 25 分钟涨幅 ≥1%。双向波动合计同幅上涨和下跌的概率。每日至少 6 只才排名，名额向下取整，缺价不补位。</p>
    </section>
    <section className="on-check-block">
      <h5>严格条件检验<span>按日同量 · 仅作研究</span></h5>
      <Scores label="强涨严格条件同量对照" scores={[['上涨概率', stats.direction], ['严格条件', stats.trial]]} />
      <p>强涨概率须同时超过历史强涨率和当股同幅下跌概率。入选后未达 1% 计为误报，包含小涨。已核列仅计除权已核验样本。</p>
      {stats.brier != null && stats.priorBrier != null && <p>强涨 Brier · 历史频率 {stats.priorBrier.toFixed(4)} · 模型 {stats.brier.toFixed(4)}，按日等权，越低越好。</p>}
    </section>
  </div>;
}
