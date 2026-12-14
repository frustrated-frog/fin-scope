type Phase = 'development' | 'holdout';

export type OpeningStudy = {
  job: number;
  rule: 'KEEP_LOTS_V1';
  comparison: Record<Phase, {
    retained: number; reviewed: number; fills: number; turnover: number;
    exposure: number; drawdown: number; net: number; saved: number; other: number;
  }>;
};

export type LotDecision = {
  day: string; decision: string; code: string; before: number; planned: number;
  weight: number; target: number; close: number; opening: number; retained: boolean; reason: string;
};

const signed = (v: number) => (v > 0 ? '+' : '') + v.toFixed(2);

function amount(v: number) {
  return <b className={v > 0 ? 'positive' : v < 0 ? 'negative' : undefined}>{signed(v)} 元</b>;
}

export function OpeningEffects({ study, phase }: { study: OpeningStudy; phase: Phase }) {
  const d = study.comparison[phase];
  return <section aria-label="开盘整手执行效果">
    <div className="tr-line">
      <strong>保留整手较原主策略 #{study.job}</strong>
      <span>{phase === 'development' ? '开发段' : '留出段'} · 扣费后权益差 {amount(d.net)}</span>
      <span>税费节省 {amount(d.saved)}</span>
      <span>其余盈亏差 {amount(d.other)}</span>
      <small>两组独立持仓，其余盈亏差包含价格变动、滑点及后续交易的影响。</small>
    </div>
    <div className="tr-line">
      <span>保留 {d.retained} / 核查 {d.reviewed} 次</span>
      <span>成交 {d.fills > 0 && '+'}{d.fills} 笔</span>
      <span>双边成交额 {signed(d.turnover)} 元</span>
      <span>平均仓位 {signed(d.exposure * 100)} 个百分点</span>
      <span>最大回撤幅度 {signed(d.drawdown * 100)} 个百分点</span>
      {!d.retained && <small>本段未触发保留，无法验证增益。</small>}
    </div>
  </section>;
}

export function OpeningDecisions({ rows, names, effects, code, select }: {
  rows: LotDecision[]; names: Record<string, string>; effects: { code: string; net: number }[];
  code: string; select: (code: string) => void;
}) {
  const filtered = rows.filter(r => !code || r.code === code);
  const stock = (key: string) => names[key] ? names[key] + ' ' + key : key;
  const selected = effects.find(e => e.code === code);
  return <>
    {!!effects.length && <div className="tr-line">
      <strong>本段个股扣费盈亏差</strong>
      {(code ? (selected ? [selected] : []) : effects.slice(0, 5)).map(e =>
        <button className="tr-stock-effect" type="button" key={e.code} aria-pressed={code === e.code}
          onClick={() => select(code === e.code ? '' : e.code)}>
          {stock(e.code)} {amount(e.net)}
        </button>)}
      <small>{code ? (selected ? '再次点击可查看全部证券' : '该证券无个股盈亏差额') : '按差额绝对值列前五只，点击筛选'}</small>
    </div>}
    {!!filtered.length && <>
      <div className="tr-line"><strong>开盘减仓核查</strong>
        <small>按保留组自己的持仓计算拟卖股数。同一持仓可连续触发，实际成交见两组委托。</small></div>
      <div className="tr-scroll"><table aria-label="开盘减仓核查">
        <thead><tr><th>证券</th><th>决策日</th><th>实持 → 目标</th><th>开盘日</th>
          <th>前收 → 开盘 / 元</th><th>隔夜涨跌</th><th>持有 / 拟卖股数</th><th>处理依据</th></tr></thead>
        <tbody>{filtered.map(r => {
          const gap = (r.opening / r.close - 1) * 100;
          return <tr key={r.day + r.code}>
            <th>{stock(r.code)}</th><td>{r.decision}</td>
            <td>{(r.weight * 100).toFixed(2)}% → {(r.target * 100).toFixed(2)}%</td>
            <td>{r.day}</td><td>{r.close.toFixed(2)} → {r.opening.toFixed(2)}</td>
            <td className={gap > 0 ? 'positive' : gap < 0 ? 'negative' : undefined}>{signed(gap)}%</td>
            <td>{r.before} / {r.planned}</td><td>{r.retained ? r.reason : '按原计划 · ' + r.reason}</td>
          </tr>;
        })}</tbody>
      </table></div>
    </>}
  </>;
}
