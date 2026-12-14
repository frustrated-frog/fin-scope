import { useState } from 'react';

type Episode = {
  code: string; start: string; end: string; net: number; fees: number; peak: number; giveback: number;
};
type Order = {
  at: string; code: string; side: string; action: string; quantity?: number; price?: number;
  fee?: number; reason?: string; quantityRequested?: number;
};
type Account = {
  net: number; fees: number; fills: number; unfilled: number; maximumDrawdown: number;
  closed: number; closedNet: number; openNet: number; lossFromEntry: number; turnedLoss: number;
  feeLoss: number; giveback: number; losses: Episode[]; recentOrders: Order[]; recentRejected: Order[];
};
type Phase = 'development' | 'holdout';
export type Revision = {
  job: number; kind: 'FORWARD' | 'DEVELOPMENT'; hypothesis: string; falsifier: string; observe?: boolean;
  comparison: Record<Phase, { net: number; fees: number; drawdown: number; changed: number }>;
  evidence: {
    start: string; end: string; days: number; strategy: Account; control: Account;
    onlyControl: { count: number; net: number; examples: Episode[] };
  };
};

function signed(value: number, percent = false) {
  const number = (percent ? value * 100 : value).toFixed(2);
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {value > 0 && '+'}{number}{percent && '%'}
  </span>;
}

function difference(value: number) {
  return (value > 0 ? '+' : '') + value.toFixed(2);
}

function Episodes({ rows }: { rows: Episode[] }) {
  return rows.length ? <div className="tr-scroll"><table aria-label="原研究清仓交易">
    <thead><tr><th>证券</th><th>建仓</th><th>清仓</th><th>净额 / 元</th>
      <th>累计净利峰值 / 元</th><th>回吐 / 元</th><th>税费 / 元</th></tr></thead>
    <tbody>{rows.map(t => <tr key={t.code + t.start}>
      <th>{t.code}</th><td>{t.start}</td><td>{t.end}</td><td>{signed(t.net)}</td>
      <td>{signed(t.peak)}</td><td>{t.giveback.toFixed(2)}</td><td>{t.fees.toFixed(2)}</td>
    </tr>)}</tbody>
  </table></div> : <p>该组没有符合条件的清仓交易。</p>;
}

function Orders({ rows }: { rows: Order[] }) {
  return rows.length ? <div className="tr-scroll"><table aria-label="原主策略委托">
    <thead><tr><th>北京时间</th><th>证券</th><th>方向</th><th>成交 / 委托股数</th><th>成交价 / 元</th><th>税费 / 元</th><th>结果</th></tr></thead>
    <tbody>{rows.map((r, i) => <tr key={r.at + r.code + i}>
      <th>{r.at.slice(0, 19).replace('T', ' ')}</th><td>{r.code}</td>
      <td>{r.side === 'BUY' ? '买入' : r.side === 'SELL' ? '卖出' : '未记录'}</td>
      <td>{r.quantity ?? (r.action === '未成交' ? 0 : '未知')} / {r.quantityRequested ?? '未知'}</td>
      <td>{r.price?.toFixed(4) ?? '未成交'}</td><td>{r.fee?.toFixed(2) ?? '—'}</td><td>{r.reason || r.action}</td>
    </tr>)}</tbody>
  </table></div> : <p>该组没有委托记录。</p>;
}

const filters = ['主策略亏损', '仅对照持有', '最近委托', '未成交'] as const;

export function RevisionEvidence({ data, phase }: { data: Revision; phase: Phase }) {
  const [expanded, expand] = useState(false);
  const [filter, select] = useState<typeof filters[number]>('主策略亏损');
  const diff = data.comparison[phase];
  const { strategy, control, onlyControl, start, end, days } = data.evidence;
  return <section aria-label="Astra 迭代复盘">
    <div className="tr-line">
      <strong>新版本较原主策略 #{data.job}</strong>
      <span>{phase === 'development' ? '开发段' : '留出段'} · 决策差异 {diff.changed} 日</span>
      <span>扣费收益 {signed(diff.net * 100)} 个百分点</span>
      <span>最大回撤幅度 {difference(diff.drawdown * 100)} 个百分点</span>
      <span>税费 {difference(diff.fees)} 元</span>
      <button className="tr-revision-toggle" type="button" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        {expanded ? '收起迭代依据' : '查看迭代依据'}
      </button>
    </div>
    {expanded && <>
      <div className="tr-line">
        <strong>原研究 #{data.job} · {data.kind === 'FORWARD' ? '配对模拟已结算' : '历史开发段'}</strong>
        <span>{start} 至 {end} · {days} 个交易日</span>
        <small>下表为形成假设时的原始两组。新版本复用历史区间，按同一初筛及开盘五分钟撮合复验。</small>
      </div>
      <div className="tr-scroll"><table aria-label="原研究两组复盘">
        <thead><tr><th>原研究</th><th>扣费收益</th><th>最大回撤</th><th>成交 / 未成</th><th>税费 / 元</th>
          <th>清仓净额 / 元</th><th>持仓净额 / 元</th><th>清仓回吐 / 元</th><th>从未盈利 / 盈转亏 / 计费后转亏</th></tr></thead>
        <tbody>{[strategy, control].map((r, i) => <tr key={i}>
          <th>{i ? '原对照' : '原主策略'}</th><td>{signed(r.net, true)}</td><td>{signed(-r.maximumDrawdown, true)}</td>
          <td>{r.fills} / {r.unfilled} 笔</td><td>{r.fees.toFixed(2)}</td><td>{signed(r.closedNet)}</td>
          <td>{signed(r.openNet)}</td><td>{r.giveback.toFixed(2)}</td>
          <td>{r.lossFromEntry} / {r.turnedLoss} / {r.feeLoss} 笔</td>
        </tr>)}</tbody>
      </table></div>
      <div className="tr-line">
        <div className="dr-phase" role="group" aria-label="原研究复盘明细">{filters.map(f =>
          <button type="button" key={f} aria-pressed={filter === f} onClick={() => select(f)}>{f}</button>)}</div>
        {filter === '仅对照持有' ? <small>原主策略全期未持有 · 原对照清仓 {onlyControl.count} 笔，净额 {signed(onlyControl.net)} 元 · 列出绝对盈亏最大的四笔，不能直接加到主策略收益。</small> :
          <small>{filter === '主策略亏损' ? '原主策略清仓亏损最大的三笔。亏损原因可能重叠。' :
            filter === '最近委托' ? '原主策略最近六笔委托' : '原主策略最近三笔未成交委托'}</small>}
      </div>
      {filter === '主策略亏损' || filter === '仅对照持有' ?
        <Episodes rows={filter === '主策略亏损' ? strategy.losses : onlyControl.examples} /> :
        <Orders rows={filter === '最近委托' ? strategy.recentOrders : strategy.recentRejected} />}
      <p><strong>改动假设</strong>　{data.hypothesis}</p>
      <p><strong>证伪条件</strong>　{data.falsifier}</p>
    </>}
  </section>;
}
