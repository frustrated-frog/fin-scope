import { useState } from 'react';

type Price = {
  raw: number[];
  adjusted: number[];
  rebased: number[];
  factor: number;
  anchorFactor: number;
};
type Change = { original: (number | null)[]; replay: (number | null)[] };
export type ReviewBasis = {
  format: string; anchor: string; retrievedAt: string; source: string; digest: string;
  codes: string[]; prices: Record<string, Price>; changes: Record<string, Change[]>;
};

function countChanges(changes: Change[] = []) {
  return changes.reduce((n, c) => n + c.original.filter((v, i) => v !== c.replay[i]).length, 0);
}

function pair(prices: number[], places: number) {
  return prices.map(price => price.toFixed(places)).join(' / ');
}

function readable(data: ReviewBasis) {
  if (data.format !== 'REVIEW_BASIS_V1' || !data.prices || !data.changes || !Array.isArray(data.codes) ||
    !data.codes.length || !/^[a-f0-9]{64}$/.test(data.digest) || !Number.isFinite(Date.parse(data.retrievedAt)) ||
    !Number.isFinite(Date.parse(data.anchor)) || !data.source) {
    return false;
  }
  const rows = Object.entries(data.prices);
  const positive = (v: number) => Number.isFinite(v) && v > 0;
  return rows.length > 0 && rows.every(([key, p]) =>
    /^\d{4}-\d{2}-\d{2}\/\d{6}$/.test(key) && data.codes.includes(key.slice(11)) &&
    p && positive(p.factor) && positive(p.anchorFactor) && [p.raw, p.adjusted, p.rebased].every(
      prices => Array.isArray(prices) && prices.length === 2 && prices.every(positive))) &&
    Object.values(data.changes).every(changes => Array.isArray(changes) && changes.every((c: Change) =>
      Array.isArray(c?.original) && Array.isArray(c.replay) && c.original.length === c.replay.length));
}

export function ReviewBasisEvidence({ data, phase }: { data: ReviewBasis; phase: 'development' | 'holdout' }) {
  const [expanded, expand] = useState(false);
  if (!readable(data)) {
    return <p>归因复权证据缺失或格式无法识别。</p>;
  }
  const rows = Object.entries(data.prices).sort(([a], [b]) => a.localeCompare(b));
  const main = countChanges(data.changes[phase + '/tradeReview']);
  const control = countChanges(data.changes[phase + '/controlReview']);
  const label = phase === 'development' ? '开发段' : '留出段';
  return <section aria-label="事后归因复权核验">
    <div className="tr-line">
      <strong>事后归因核验</strong>
      <span>原研究复权基准 {data.anchor}</span>
      <span>{label}{main || control ? `重算观察值 · 策略 ${main} 项 · 对照 ${control} 项` : '观察值无变化'}</span>
      <small>不改变委托、成交或净值</small>
      <button className="tr-revision-toggle" type="button" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        {expanded ? '收起复权明细' : '查看全期复权明细'}
      </button>
    </div>
    {expanded && <>
      <div className="tr-line">
        <strong>全期核验 · {data.codes.length} 只 · {rows.length} 股日</strong>
        <span>{data.source === 'SINA_QFQ_FACTOR' ? '新浪前复权系数' : data.source} · {data.retrievedAt.slice(0, 19).replace('T', ' ')} 采集</span>
        <small>先复现采集时的开收盘价，再按原研究基准重算两组进出场前后的涨跌幅。所有价格均为开盘 / 收盘，单位为元。</small>
      </div>
      <div className="tr-scroll"><table aria-label="全期归因复权价格">
        <thead><tr><th>交易日</th><th>证券</th><th>未复权</th><th>采集时前复权</th>
          <th>原研究基准</th><th>当日系数</th><th>基准日系数</th></tr></thead>
        <tbody>{rows.map(([key, price]) => {
          const [day, code] = key.split('/');
          return <tr key={key}><th>{day}</th><td>{code}</td><td>{pair(price.raw, 2)}</td>
            <td>{pair(price.adjusted, 6)}</td><td>{pair(price.rebased, 6)}</td>
            <td>{price.factor}</td><td>{price.anchorFactor}</td></tr>;
        })}</tbody>
      </table></div>
      <div className="tr-line"><span>系数文件 SHA-256</span><code>{data.digest}</code></div>
    </>}
  </section>;
}
