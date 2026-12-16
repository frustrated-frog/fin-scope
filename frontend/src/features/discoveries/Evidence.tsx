import { useState } from 'react';
import type { Company, Finding, Story } from './model';
import { num, signed, valid } from './model';
import { EvidenceChart } from './EvidenceChart';

export const tone = (value: string) => value.startsWith('+') ? 'fd-up' : value.startsWith('-') ? 'fd-down' : '';

function Stories({ stories }: { stories: Story[] }) {
  const [all, setAll] = useState(false);
  return <section>
    <h3>原始报道 <small>{stories.length} 条</small></h3>
    {stories.slice(0, all ? stories.length : 4).map((s, i) => <details key={i}>
      <summary><time>{s.published.slice(5, 16).replace('T', ' ')}</time><strong>{s.title}</strong><span>{s.source}</span></summary>
      <p>{s.excerpt}{s.excerpt.length === 200 ? '…' : ''}　
        {s.url && /^https?:\/\//i.test(s.url) && <a href={s.url} target="_blank" rel="noopener noreferrer">阅读原文 ↗</a>}</p>
    </details>)}
    {stories.length > 4 && <button className="fd-more" onClick={() => setAll(!all)}>{all ? '收起报道' : '显示更多报道'}</button>}
  </section>;
}

function EvidenceRows({ table, filter }: { table: NonNullable<Finding['table']>; filter: string }) {
  const [limit, setLimit] = useState(8);
  const matches = filter ? table.rows.filter(r => r.join(' ').includes(filter)) : [];
  const rows = matches.length ? matches : table.rows;
  return <section>
    <h3>{table.title}<small>{rows.length} 条</small></h3>
    <div className="fd-scroll"><table>
      <thead><tr>{table.columns.map(c => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{rows.slice(0, limit).map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={tone(v)}>{v}</td>)}</tr>)}</tbody>
    </table></div>
    {rows.length > limit && <button className="fd-more" onClick={() => setLimit(limit + 20)}>继续查看</button>}
  </section>;
}

type Field = Exclude<keyof Company, 'code' | 'name' | 'sector' | 'announced' | 'effective'>;
const pricing: [string, Field][] = [['市值变化','capChange'], ['PE 变化','peChange'], ['隐含盈利','earningsChange'], ['PE TTM','pe'], ['PB','pb']];
const earnings: [string, Field][] = [['利润同比','profit'], ['前期同比','priorProfit'], ['营收同比','revenue'], ['加权 ROE','roe'], ['PE TTM','pe']];

function Companies({ rows, valuation, filter, open }: {
  rows: Company[]; valuation: boolean; filter: string; open: (code: string) => void;
}) {
  const fields = valuation ? pricing : earnings;
  const [sort, setSort] = useState<Field>(fields[0][1]);
  const [desc, setDesc] = useState(true);
  const [limit, setLimit] = useState(12);
  const hits = filter ? rows.filter(r => (r.code + r.name).toLowerCase().includes(filter.toLowerCase())) : [];
  const sorted = [...(hits.length ? hits : rows)].sort((a, b) => {
    const x = a[sort];
    const y = b[sort];
    return valid(x) && valid(y) ? (desc ? y - x : x - y) : Number(valid(y)) - Number(valid(x));
  });
  return <section>
    <h3>公司明细 <small>{sorted.length} 家 · 点列名排序，点公司看个股</small></h3>
    <div className="fd-scroll"><table>
      <thead><tr><th>公司</th>{fields.map(([name, key]) => <th key={key}>
        <button onClick={() => { setSort(key); setDesc(sort === key ? !desc : true); }}>{name}{sort === key ? (desc ? ' ↓' : ' ↑') : ''}</button>
      </th>)}{!valuation && <th>披露日</th>}</tr></thead>
      <tbody>{sorted.slice(0, limit).map(r => <tr key={r.code}>
        <td><button onClick={() => open(r.code)}>{r.name} <small>{r.code}</small></button></td>
        {fields.map(([, k]) => {
          const v = k === 'pe' || k === 'pb' ? num(r[k]) : signed(r[k]);
          return <td key={k} className={tone(v)}>{v}</td>;
        })}
        {!valuation && <td title={'本版本可用时间 ' + (r.effective || '缺失')}>{r.announced || '—'}</td>}
      </tr>)}</tbody>
    </table></div>
    {sorted.length > limit && <button className="fd-more" onClick={() => setLimit(limit + 25)}>更多公司</button>}
  </section>;
}

export function Evidence({ item, filter, open, related, select }: {
  item: Finding; filter: string; open: (code: string) => void; related: Finding[]; select: (item: Finding) => void;
}) {
  return <article className="fd-detail">
    <header><span>{item.group}　/　{item.name}</span><time>{item.id.startsWith('stock-') ? '估值日 ' : item.group === '行业财报' ? '报告期 ' : ''}{item.day}</time></header>
    <h2>{item.title}</h2>
    <p>{item.note}</p>
    <dl>{item.metrics.map(([name, value]) => <div key={name}><dt>{name}</dt><dd className={tone(value)}>{value}</dd></div>)}</dl>
    {item.chart && <EvidenceChart plot={item.chart} />}
    <p className="fd-source">{item.source}</p>
    {related.length > 0 && <div className="fd-related">关联发现{related.map(r =>
      <button key={r.id} onClick={() => select(r)}>{r.group} · {r.name} ↗</button>)}</div>}
    {item.companies && <Companies rows={item.companies} filter={filter} open={open} valuation={item.group === '定价变化'} />}
    {item.table && <EvidenceRows table={item.table} filter={item.group === '市场异象' ? '' : filter} />}
    {item.stories && <Stories stories={item.stories} />}
  </article>;
}
