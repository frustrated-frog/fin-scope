import { useState } from 'react';
import './TradeReview.css';

type Sector = { name: string; count: number; before: number; after: number; breadth: number; crossed: boolean };
type Stock = { industry: string; before: number; after: number };
type Migration = { market: [number, number]; members: number; sectors: Sector[]; stocks?: Record<string, Stock> };
type Notice = {
  code: string; title: string; id: string; kind: string; source: string; version: number;
  published: string; at: string; reports?: number; reason?: string | null;
};
type Contracts = { since: string; cutoff: string; feeds: string[]; events: Notice[]; blocked: Notice[] };
export type SignalEvidence = {
  migration?: Migration;
  contracts?: Contracts;
  flowCoverage?: { complete: number; screened: number; dates: string[] };
};

export function FlowRate({ value }: { value: number }) {
  return <span className={value > 0 ? 'positive' : value < 0 ? 'negative' : undefined}>
    {value > 0 && '+'}{(100 * value).toFixed(2)}%
  </span>;
}

function Sectors({ data, dates }: { data: Migration; dates: string[] }) {
  const [onlyNew, filter] = useState(false);
  const crossed = data.sectors.filter(s => s.crossed);
  const rows = onlyNew ? crossed : data.sectors;
  return <>
    <div className="tr-line">
      <strong>行业净流入强度</strong>
      <span>{data.members} 只可比股票 · 每行业至少 4 只</span>
      <div className="dr-phase" role="group" aria-label="行业资金流筛选">
        <button type="button" aria-pressed={!onlyNew} onClick={() => filter(false)}>全部行业 {data.sectors.length}</button>
        <button type="button" aria-pressed={onlyNew} onClick={() => filter(true)}>转为领先 {crossed.length}</button>
      </div>
      <small>三日净流入 ÷ 三倍近 20 日均成交额，按相同股票取中位数</small>
    </div>
    <div className="tr-line">
      <span>前窗 {dates[0]} 至 {dates[2]} · 样本中位数 <FlowRate value={data.market[0]} /></span>
      <span>近窗 {dates[3]} 至 {dates[5]} · 样本中位数 <FlowRate value={data.market[1]} /></span>
      <small>转为领先表示从不高于样本中位数变为高于中位数，仍需通过正流入和广度条件。</small>
    </div>
    <div className="tr-scroll"><table aria-label="行业资金流双窗口比较">
      <thead><tr><th>行业</th><th>成员数</th><th>前窗强度</th><th>近窗强度</th><th>近窗净流入占比</th><th>相对变化</th></tr></thead>
      <tbody>{rows.map(s => <tr key={s.name}>
        <th>{s.name}</th><td>{s.count}</td><td><FlowRate value={s.before} /></td><td><FlowRate value={s.after} /></td>
        <td>{(100 * s.breadth).toFixed(1)}%</td>
        <td>{s.crossed ? '转为领先' : s.after > data.market[1] ? '持续领先' : s.before > data.market[0] ? '失去领先' : '未领先'}</td>
      </tr>)}</tbody>
    </table></div>
    {!rows.length && <p>本日没有行业转为领先。</p>}
  </>;
}

const sources: Record<string, string> = {
  EASTMONEY_NEWS_FLASH: '东方财富快讯', EASTMONEY_ANNOUNCEMENT: '东方财富公告', CLS_NEWS_FLASH: '财联社快讯',
  THS_NEWS_FLASH: '同花顺快讯', THS_NEWS_DIGEST: '同花顺摘要',
};
const stamp = (s: string) => s.slice(0, 19).replace('T', ' ');

function Orders({ data }: { data: Contracts }) {
  const rows = [...data.events, ...data.blocked];
  return <>
    <div className="tr-line">
      <strong>订单与风险消息</strong><span>{stamp(data.since)} 后至 {stamp(data.cutoff)} · 北京时间</span>
      <small>区间内收到 {data.feeds.length} 个来源的更新。风险回看五个交易日。可用时间取发布、首次入库、版本发现三者最晚。</small>
    </div>
    {rows.length ? <div className="tr-scroll"><table aria-label="订单事件版本证据">
      <thead><tr><th>证券</th><th>标题与来源</th><th>发布时间</th><th>可用时间</th><th>筛查结果</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.id}>
        <th>{r.code}</th><td className="tr-news">{r.title}
          <small>{sources[r.source] ?? r.source} · 版本 {r.version}{r.reports && r.reports > 1 ? ' · 同公司合并 ' + r.reports + ' 条' : ''}</small>
        </td>
        <td>{stamp(r.published)}</td><td>{stamp(r.at)}</td>
        <td>{r.reason ?? (r.kind === '合同订单' ? '进入价格筛查' : r.kind)}</td>
      </tr>)}</tbody>
    </table></div> : <p>本次观察未识别出新的订单或风险消息。</p>}
  </>;
}

export function DatedSignalEvidence({ data, live = false }: { data: SignalEvidence; live?: boolean }) {
  const flow = data.flowCoverage;
  return <div className="tr-panel">
    {flow && data.migration && <div className="tr-line">
      {live ? '前向留存' : '事后补取'} · 连续六日资金流齐全 {flow.complete}/{flow.screened} 只
    </div>}
    {data.migration && flow && <Sectors data={data.migration} dates={flow.dates} />}
    {data.contracts && <Orders data={data.contracts} />}
  </div>;
}
