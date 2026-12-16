import { useEffect, useMemo, useState } from 'react';
import { tone } from './Evidence';
import { num, signed, valid } from './model';
import { useFeed } from './useFeed';
import type { Archive, Comparison, FollowUp, Review, Trigger } from './studyModel';

const replay = (e: Trigger) => e.day !== e.seen.slice(0, 10);
const key = (e: Trigger) => 'anomaly-' + e.kind + '-' + e.name + '-' + e.day;
const value = (e: Trigger) => e.kind === '板块广度' ? num(e.value, '%') :
  e.kind === '仓单增减' ? signed(e.value, '', 0) : signed(e.value, e.kind === '板块分化' || e.kind === '跨市涨跌差' ? ' pp' : '%');

function gap(w: FollowUp) {
  const r = w.outcome;
  const reference = r?.right ?? r?.benchmark;
  return r && valid(reference) ? r.left - reference : null;
}

function stats(s: Comparison) {
  return s.count ? signed(s.median, ' pp') + ' · ' + s.count + ' 次' : '无样本';
}

function delta(value: string) {
  return <td className={tone(value)}>{value}</td>;
}

function ReviewDetail({ record, version }: { record: Trigger; version: number }) {
  const detail = useFeed<Review>('reviews/' + record.id, version, true);
  const report = detail.data;
  if (!report) {
    return <p>{detail.error || '正在读取后续表现…'}</p>;
  }
  const { event, left, right, crossMarket, windows, indicator, warrant } = report;
  const reference = right || '沪深300';
  const unit = crossMarket ? '期' : '日';
  const done = windows.filter(w => w.outcome);
  const latest = done[done.length - 1];
  const inFront = event.value > (event.kind === '板块广度' ? 50 : 0);
  const move = latest ? gap(latest) : null;
  const label = right && valid(move) && move !== 0 ?
    ((move > 0) === inFront ? '原领先一方继续领先' : '原落后一方反超') : '';
  return <article className="fd-detail">
    <header><span>{event.kind}　/　{replay(event) ? '历史回放' : '当日捕获'}</span><time>首次记录 {event.seen.replace('T', ' ')}</time></header>
    {detail.error && <div role="alert">{detail.error}，保留上轮结果</div>}
    <h2>{event.name}　{value(event)}</h2>
    <p>{event.day} 的{event.kind}，此前 {event.prior} 次有 {event.matches} 次同向达到该水平。
      {replay(event) && '由历史数据回放，未在当日捕获。'}</p>
    <dl>
      <div><dt>完成窗口</dt><dd>{done.length} / 5</dd></div>
      <div><dt>{latest ? '最近完成' : '首个窗口'}</dt><dd>{latest ? '+' + latest.span + ' ' + unit : '尚未完成'}</dd></div>
      <div><dt>{left} − {reference}</dt><dd className={tone(signed(move))}>{signed(move, ' pp')}</dd></div>
      <div><dt>截止日期</dt><dd>{latest?.end || '—'}</dd></div>
    </dl>
    <h3>后续表现 <small>{label || (done.length ? '收盘至收盘' : '等待到期或补齐行情')}</small></h3>
    <div className="fd-scroll"><table>
      <thead><tr><th>窗口</th><th>截止日</th><th>{left}</th>{right && <th>{right}</th>}
        <th>沪深300</th><th>{right ? '两者差值' : '相对沪深300'}</th></tr></thead>
      <tbody>{windows.map(w => <tr key={w.span}>
        <td>+{w.span} {unit}</td><td>{w.end || (w.end === null ? '待到期' : '缺少起点')}</td>
        {w.outcome ? <>
          {delta(signed(w.outcome.left))}{right && delta(signed(w.outcome.right))}
          {delta(signed(w.outcome.benchmark))}{delta(signed(gap(w), ' pp'))}
        </> : <td colSpan={right ? 4 : 3}>{w.end ? '到期行情缺失' : '—'}</td>}
      </tr>)}</tbody>
    </table></div>
    <p className="fd-source">{crossMarket ? '按两市场共同收盘日计期，存在时差。沪深 300 缺少对应日期时留空。' :
      '同花顺行业指数与沪深 300 收盘价，按沪深 300 交易日计。'}差值为{left}减{reference}，单位为百分点。</p>
    <h3>过去同类与普通日期 <small>同一收益差的中位数</small></h3>
    <div className="fd-scroll"><table>
      <thead><tr><th>窗口</th><th>同向异象</th><th>未触发日</th><th>同向样本差值为正</th></tr></thead>
      <tbody>{windows.map(w => <tr key={w.span}><td>+{w.span} {unit}</td>
        {delta(stats(w.similar))}{delta(stats(w.ordinary))}
        <td>{w.similar.count < 10 ? '少于 10 次' : num(100 * w.similar.positive / w.similar.count, '%', 1)}</td>
      </tr>)}</tbody>
    </table></div>
    <p className="fd-source">只比较本次异象当天已走完的历史窗口。同向指同一指标落在同一侧，普通日也需具备足够历史。窗口可能重叠，单次表现不能代表规律。</p>
    {!crossMarket && <>
      <h3>资金与产业对照 <small>不含起始日</small></h3>
      <div className="fd-scroll"><table>
        <thead><tr><th>窗口</th><th>{left}净额</th>{right && <th>{right}净额</th>}
          {indicator && <th>{indicator}涨跌</th>}{warrant && <th>{warrant}仓单增减</th>}</tr></thead>
        <tbody>{windows.map(w => <tr key={w.span}><td>+{w.span} 日</td>
          {delta(signed(w.outcome?.leftFlow, ' 亿'))}{right && delta(signed(w.outcome?.rightFlow, ' 亿'))}
          {indicator && delta(signed(w.outcome?.material))}{warrant && delta(signed(w.outcome?.stock, '', 0))}
        </tr>)}</tbody>
      </table></div>
      <p className="fd-source">主力净额按区间累计，缺任一天不展示。产业价格为期货连续合约或运价指数，仓单保留来源数量。未到期或读数缺失显示 —。</p>
    </>}
  </article>;
}

export function ReviewBoard({ data, initial, query, setQuery, version }: {
  data: Archive; initial: string; query: string; setQuery: (text: string) => void; version: number;
}) {
  const [pick, setPick] = useState(initial);
  const [filter, setFilter] = useState('全部');
  const [count, setCount] = useState(35);
  const text = query.toLowerCase().trim();
  const completed = useMemo(() => new Set(data.completed), [data.completed]);
  const list = useMemo(() => data.events.filter(e => {
    if (filter === '已有结果' && !completed.has(e.id)) {
      return false;
    }
    if ((filter === '历史回放' && !replay(e)) || (filter === '当日捕获' && replay(e))) {
      return false;
    }
    return !text || [e.name, e.kind, e.sector, e.day].join(' ').toLowerCase().includes(text);
  }), [filter, text, data.events, completed]);
  const selected = list.find(e => key(e) === pick) ?? (initial && pick === initial ? undefined : list[0]);
  useEffect(() => setCount(35), [text, filter]);
  return <>
    <div className="fd-summary">
      <strong>{data.events.length} 次异象</strong>
      <div className="fd-range">{['全部', '已有结果', '当日捕获', '历史回放'].map(f =>
        <button key={f} aria-pressed={filter === f} onClick={() => { setFilter(f); setPick(''); }}>{f}</button>)}</div>
      <time>沪深 300 截至 {data.asOf || '缺失'}　·　扫描于 {data.scannedAt?.replace('T', ' ') || '准备中'}</time>
    </div>
    <div className="fd-board">
      <aside>
        <div className="fd-search">
          <input type="search" placeholder="查行业、品种、类型或日期" aria-label="搜索异象档案" value={query}
            onChange={e => { setQuery(e.target.value); setPick(''); }} />
          <span>{list.length} 条</span>
        </div>
        <div key={filter + text} className="fd-rail">
          {!list.length && <p>{text ? '没有匹配的记录。' : '该分类下还没有记录。'}</p>}
          {list.slice(0, count).map(e => <button className="fd-item" key={e.id} aria-current={selected === e}
            onClick={() => setPick(key(e))}>
            <span><b>{e.kind} · {replay(e) ? '回放' : '当日捕获'} · {completed.has(e.id) ? '已有结果' : '待验证'}</b>
              <time>{e.day}</time></span>
            <strong>{e.name}　{value(e)}</strong>
          </button>)}
          {count < list.length && <button className="fd-more" onClick={() => setCount(n => n + 35)}>显示更多记录</button>}
        </div>
      </aside>
      <div className="fd-body" key={selected?.id}>{selected ?
        <ReviewDetail record={selected} version={version} /> : <p>{initial && pick === initial ?
          '所选异象尚未归档，下一轮扫描后可重新查看。' : '没有可对照的异象。可更换分类或清空搜索。'}</p>}</div>
    </div>
  </>;
}
