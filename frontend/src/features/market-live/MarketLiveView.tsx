import { useEffect, useMemo, useState } from 'react';
import { useViewRevision } from '../../shared/api/useViewRevision';
import { NewsView } from './NewsView';
import { views, type View, type NewsFocus } from './analysis';
import { StructureView } from './StructureView';
import { TrackingView } from './TrackingView';
import { HistoryView } from './HistoryView';
import { MinuteChart } from './MinuteChart';
import { cash, clock, minute, pct, ratio, sign, slot, spans, typeOf, useLiveData, wall } from './live';
import type { Panel, Row, Signal } from './live';
import './marketLive.css';

const rotation = ['启动', '扩散', '退潮', '切换'];
const groups = ['行业', '自选', '指数'];
const orders = ['波动', '涨幅', '跌幅', '放量'];
const total = (p: Panel, key: 'ready' | 'expected') => p.sources.reduce((s, it) => s + it[key], 0);

function SourcePanel({ panel }: { panel: Panel }) {
  return <div className="ml-sources">
    <div>
      <h3>行情时间与覆盖</h3>
      {panel.session === '本地回放'
        ? <p>缓存读取于 {panel.sampledAt.replace('T', ' ')}，行情截至 {panel.day} {panel.target}（北京时间）。本轮未联网采集，行业覆盖以本地目录与缓存数量的较大值为准。</p>
        : <p>采集发起于 {panel.sampledAt?.replace('T', ' ')}，目标 {panel.target}（北京时间）。覆盖按本轮返回且含目标分钟的标的统计。</p>}
      {panel.sources.map(s => <p key={s.name}><strong>{s.name}　{s.ready} / {s.expected}</strong>
        {'　'}{s.oldest === s.newest ? s.newest || '无当日读数' : s.oldest + ' 至 ' + s.newest}
        {s.oldest && '　最慢落后 ' + (minute(panel.target) - minute(s.oldest)) + ' 分钟'}
        {!!s.missing.length && '　未到齐 ' + s.missing.map(code => code.slice(-6)).join('、')}</p>)}
      <p>所选窗口可对齐涨跌家数的行业 {panel.rows.filter(r => r.upBefore != null && r.upNow != null).length} 个。</p>
      <p>含同日缓存，{panel.asOf} 有 {panel.rows.length} 个标的可看。自选取前 100 只沪深 A 股。休市保留最近交易日分时，按分钟回放。点击异动可回到对应时点。同分钟、同类标的同向量价异动以最强一项代表，点击展开同组。</p>
    </div>
    <div>
      <h3>判读口径</h3>
      <p>区间涨跌与成交额均不含起点，不跨午休，缺分钟留空。成交倍数对比前一个等长区间。排名按日涨幅，配对覆盖至少 80% 且不少于 5 个行业。</p>
      <p>启动与退潮要求进出前 25%、位次变动至少占样本的 10%，并满足绝对和相对沪深 300 的涨跌门槛。两者并存时标出切换。扩散要求上涨家数占涨跌家数比例上穿 55%，增加至少 12 个百分点且价格走强。</p>
      <p>涨跌家数按采集分钟匹配，涨幅偏差超过 0.10 个百分点即舍弃。缺少采样时无法判断扩散。分时成交额不代表资金净流向。</p>
      <p>消息联动按发布、首次收录和首版检测三者的最晚时间对齐。取当日 09:00 起的新闻与前一自然日 15:01 起的自选公告。开盘前和午休消息从下一段首个分钟点起算。</p>
      <p>行业对照取相同 15 分钟内的完整样本，目录覆盖至少 80% 且不少于 5 个。对照行业来自产业关系和固定观察组，仅供横向比较，不计入标题命中。</p>
      <p>按同一场次前后各 30 分钟内的首次触发比较，有此前异动时优先标为行情在先。消息到达时异动窗口已开始则标记重叠。按行业词匹配只说明主题相关。比较后 5 分与 15 分涨跌，5 分绝对变化不足 0.05% 单独判断，回吐超过一半记为回落或回升。</p>
      <p>追踪以每段连续同类异动的首次触发为准。沿原方向变动达到触发涨跌幅的四分之一且不少于 0.05% 视为延续。15 分钟反向达标优先标为反向变化。5 分钟达标后回吐超过一半记为冲高回落或下探回升，仅 15 分钟达标记为二次启动，均未达标记为短暂脉冲。</p>
    </div>
  </div>;
}

function HeatTable({ rows, selected, span, pick, setSpan }: {
  rows: Row[]; selected?: Row; span: number; pick: (row: Row) => void; setSpan: (n: number) => void;
}) {
  return <div className="ml-scroll">
    <table aria-label="分钟涨跌矩阵">
      <thead><tr><th>名称</th><th>日涨跌</th>
        {spans.map(n => <th key={n} className={span === n ? 'ml-window' : ''}>
          <button aria-pressed={n === span} onClick={() => setSpan(n)}>{n}分</button>
        </th>)}<th>成交倍数</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.code} aria-selected={selected?.code === row.code} onClick={() => pick(row)}>
        <th><button onClick={e => { e.stopPropagation(); pick(row); }}>{row.name}</button>
          {row.phase && <small className={sign(row.moves[spans.indexOf(span)])}>{row.phase}</small>}</th>
        <td className={sign(row.daily)}>{pct(row.daily, '')}</td>
        {row.moves.map((n, i) => <td key={i} className={sign(n) + (spans[i] === span ? ' ml-window' : '')}
          style={{ backgroundColor: !n ? undefined : 'color-mix(in srgb, currentColor ' +
            Math.min(39, 4 + 105 * Math.abs(n) / Math.sqrt(spans[i])) + '%, transparent)' }}>
          {pct(n, '')}</td>)}
        <td>{ratio(row.multiple)}</td>
      </tr>)}</tbody>
    </table>
    {!rows.length && <p className="ml-empty">没有符合条件的标的。</p>}
  </div>;
}

function Focus({ panel, row, news }: { panel: Panel; row: Row; news: () => void }) {
  const move = row.moves[spans.indexOf(panel.span)];
  const breadth = row.upNow != null && row.upBefore != null;
  return <article className="ml-focus">
    <header><h2>{row.name}</h2><small>{row.code.slice(-6)}</small>
      {row.phase && <strong className={sign(move)}>{row.phase}{row.counterpart && ' · ' + row.counterpart + '退潮'}</strong>}
      <span>{panel.span} 分钟 <b className={sign(move)}>{pct(move)}</b></span>
    </header>
    <MinuteChart key={row.code} row={row} panel={panel} />
    <dl>
      <div><dt>相对沪深 300</dt><dd className={sign(row.excess)}>{pct(row.excess, ' pp')}</dd></div>
      <div><dt>区间成交</dt><dd>{cash(row.amount)}</dd></div>
      <div><dt>成交倍数</dt><dd>{ratio(row.multiple)}</dd></div>
      <div><dt>日涨幅排名</dt><dd>{row.before != null ? row.before + ' → ' + row.rank : '—'}</dd></div>
    </dl>
    <p><button className="ml-news-jump" onClick={news}>近 30 分钟消息 ↗</button>{move == null ? '区间尚未走完、跨午休或缺少连续行情。' : typeOf(row.code) === '行业' ?
      (breadth ? '上涨占比 ' + row.upBefore!.toFixed(1) + '% → ' + row.upNow!.toFixed(1) + '%' : '缺少配对的涨跌家数') +
      '　·　' + (panel.ranked ? panel.ranked + ' 个行业可比' : '可比行业不足') :
      '蓝色区间为所选窗口，悬停查看每分钟的价格和成交额。'}</p>
  </article>;
}

function Events({ signals, span, open }: { signals: Signal[]; span: number; open: (e: Signal) => void }) {
  const [filter, setFilter] = useState('全部');
  const items = signals.filter(e => filter === '全部' || (filter === '轮动' ? rotation.includes(e.phase) :
    filter === '量价' ? !rotation.includes(e.phase) : typeOf(e.code) === '自选'));
  return <section className="ml-events">
    <header><h3>异动时间线</h3><small>近 60 分钟</small>
      <nav aria-label="异动筛选">{['全部', '轮动', '量价', '自选'].map(f => <button key={f} aria-pressed={f === filter} onClick={() => setFilter(f)}>{f}</button>)}</nav>
    </header>
    <div className="ml-scroll">
      {!items.length && <p className="ml-empty">这一时段没有符合条件的异动。</p>}
      {items.map(e => <button key={e.code + e.time} className="ml-event" onClick={() => open(e)}>
        <time>{e.time}</time><strong>{e.name}</strong>
        <span className={sign(e.move)}>{e.phase}</span>
        <small>{e.related?.length ? (e.related.length + 1) + ' 个' + typeOf(e.code) + '同向' :
          e.counterpart ? e.counterpart + '退潮' : rotation.includes(e.phase) && e.rank ?
          '第 ' + e.before + ' → ' + e.rank : e.multiple == null ? '—' : '成交 ' + ratio(e.multiple)}</small>
        <b className={sign(e.move)}>{span}分 {pct(e.move)}</b>
      </button>)}
    </div>
  </section>;
}

export default function MarketLiveView({ refreshRevision }: { refreshRevision: number }) {
  const [view, setView] = useState<View>('行情矩阵');
  const [newsFocus, setNewsFocus] = useState<NewsFocus>();
  const [newsRevision, setNewsRevision] = useState(0);
  const [span, setSpan] = useState(5);
  const [at, setAt] = useState<number>();
  const [drag, setDrag] = useState<number>();
  const [code, setCode] = useState('');
  const [group, setGroup] = useState('行业');
  const [wave, setWave] = useState<Signal>();
  const [order, setOrder] = useState(orders[0]);
  const [query, setQuery] = useState('');
  const [info, setInfo] = useState(false);
  const [revision, setRevision] = useState(0);
  const [maxAt, setMaxAt] = useState(900);
  const [now, setNow] = useState(Date.now);
  const retry = () => setRevision(i => i + 1);
  useViewRevision(view === '消息联动' ? ['market-live', 'news'] : ['market-live'], scope => {
    if (at != null) {
      return;
    }
    if (scope === 'news') {
      setNewsRevision(value => value + 1);
    } else {
      retry();
    }
  });
  const { data, error } = useLiveData<Panel>('?span=' + span + (at == null ? '' : '&minute=' + at), refreshRevision + '/' + revision);
  useEffect(() => {
    if (data?.asOf && at == null) {
      setMaxAt(minute(data.asOf));
    }
    if (at != null) {
      return;
    }
    const follow = data?.session === '交易中' || data?.session === '本地回放';
    const timer = window.setTimeout(retry, !data?.day ? 6000 : follow ? 73000 : 300000);
    return () => window.clearTimeout(timer);
  }, [data, at, revision]);
  useEffect(() => {
    if (drag == null) {
      return;
    }
    const id = window.setTimeout(() => { setAt(drag); setDrag(undefined); }, 140);
    return () => window.clearTimeout(id);
  }, [drag]);
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 15000);
    return () => window.clearInterval(id);
  }, []);
  const cohort = wave?.related?.length && at === minute(wave.time) && typeOf(wave.code) === group ? wave : undefined;
  const rows = useMemo(() => {
    const index = spans.indexOf(span);
    const score = (r: Row) => {
      const n = order === '放量' ? r.multiple : r.moves[index];
      if (n == null) {
        return -Infinity;
      }
      return order === '跌幅' ? -n : order === '波动' ? Math.abs(n) : n;
    };
    const members = cohort ? new Set([cohort.code, ...(cohort.related || [])]) : null;
    return (data?.rows ?? []).filter(r => typeOf(r.code) === group && (!members || members.has(r.code)) &&
      (r.name + r.code).toLowerCase().includes(query.trim().toLowerCase())).sort((a, b) => score(b) - score(a));
  }, [data, span, group, order, query, cohort]);
  const selected = rows.find(r => r.code === code) || rows[0];
  const chooseSpan = (n: number) => { setSpan(n); setWave(undefined); };
  const select = (r: Row | Signal) => {
    setView('行情矩阵');
    setWave('time' in r ? r : undefined);
    setCode(r.code);
    setGroup(typeOf(r.code));
    setQuery('');
  };
  const latest = () => { setNewsFocus(undefined); setWave(undefined); setAt(undefined); setDrag(undefined); retry(); };
  if (!data) {
    return <div className="ml ml-empty">{error || '正在读取分钟快照…'} {error && <button onClick={latest}>重试最新行情</button>}</div>;
  }
  const open = (key: string, time?: number) => {
    setView('行情矩阵');
    setWave(undefined);
    setQuery('');
    setGroup(typeOf(key));
    setCode(key);
    if (time != null) {
      setAt(time);
    }
  };
  const inspect = (focus: NewsFocus) => {
    setNewsFocus(focus);
    setView('消息联动');
  };
  const context = { panel: data, open, sync: retry, inspect };
  const moves = data.rows.filter(r => typeOf(r.code) === '行业').map(r => r.moves[spans.indexOf(span)]);
  const advances = moves.filter(n => n != null && n > 0).length;
  const declines = moves.filter(n => n != null && n < 0).length;
  const live = at == null && data.session === '交易中';
  const ready = total(data, 'ready');
  const expected = total(data, 'expected');
  const late = live && data.asOf && (data.target !== data.asOf ||
    now - Date.parse(data.day + 'T' + data.asOf + ':00+08:00') > 105000);
  const visible = drag ?? at ?? (data.asOf ? minute(data.asOf) : 570);
  const delay = data.asOf && data.target ? minute(data.target) - minute(data.asOf) : 0;
  return <div className="ml">
    <div className="ml-tools">
      <strong className={late ? 'ml-warn' : ''}>{at != null ? '回看' : late ? '行情延迟' : data.session}</strong>
      <time>{data.day}　{data.asOf || '—'}{drag != null && ' → ' + clock(drag)}</time>
      <nav aria-label="异动窗口">{spans.map(n => <button key={n} aria-pressed={n === span} onClick={() => chooseSpan(n)}>{n} 分钟</button>)}</nav>
      <button className={ready < expected ? 'ml-warn' : ''} aria-expanded={info} onClick={() => setInfo(!info)}>
        行情源 {data.session === '本地回放' ? '离线' : ready + '/' + expected}　{info ? '收起 ▴' : '口径 ▾'}</button>
    </div>
    {info && <SourcePanel panel={data} />}
    {(error || data.warnings.length > 0 || (live && late)) && <p role="alert" className="ml-warn">
      {error ? error + '，保留上轮快照。' : ''}{data.warnings.join(' ')}{ready < expected && data.asOf && ` ${data.asOf} 含缓存可用 ${data.rows.length}/${expected}。`}
      {late && (delay > 0 ? ' 落后目标 ' + delay + ' 分钟。' : ' 采集已延迟，请以标注时点为准。')} <button onClick={latest}>重新读取</button></p>}
    {data.asOf && <>
      <div className="ml-clock">
        <span>09:30</span>
        <input type="range" aria-label="回看交易分钟" aria-valuetext={clock(visible)} min={0} max={slot(maxAt)} value={slot(visible)}
          onChange={e => { setNewsFocus(undefined); setWave(undefined); setDrag(wall(Number(e.target.value))); }} />
        <span>{clock(maxAt)}</span><button onClick={latest}>{at == null ? '刷新' : '返回最新'}</button>
      </div>
      <div className="ml-tape">{data.rows.filter(r => typeOf(r.code) === '指数').map(r =>
        <button key={r.code} onClick={() => select(r)}><strong>{r.name}</strong><b>{r.price.toFixed(2)}</b>
          <span className={sign(r.daily)}>日 {pct(r.daily)}</span>
          <span className={sign(r.moves[spans.indexOf(span)])}>{span}分 {pct(r.moves[spans.indexOf(span)])}</span>
        </button>)}</div>
      <div className="ml-sections">
        <nav aria-label="盘中分析">{views.map(item =>
          <button key={item} aria-pressed={view === item} onClick={() => { setNewsFocus(undefined); setView(item); }}>{item}</button>)}</nav>
        {data.ranked > 0 && <small>行业 {span} 分钟　<span className="ml-up">涨 {advances}</span>　平 {data.ranked - advances - declines}　<span className="ml-down">跌 {declines}</span></small>}
      </div>
      {view === '消息联动' ? <NewsView {...context} focus={newsFocus} clear={() => setNewsFocus(undefined)}
        revision={newsRevision + refreshRevision} /> :
        view === '异动追踪' ? <TrackingView {...context} /> : view === '历史异常' ? <HistoryView {...context} /> :
        view !== '行情矩阵' ? <StructureView {...context} migration={view === '成交迁移'} replay={setAt} /> :
      <div className="ml-desk">
        <section className="ml-table">
          <header><nav aria-label="行情范围">{groups.map(g => <button key={g} aria-pressed={group === g} onClick={() => { setGroup(g); setQuery(''); setCode(''); setWave(undefined); }}>{g}</button>)}</nav>
            <input type="search" aria-label="搜索名称或代码" value={query} placeholder="名称 / 代码" onChange={e => setQuery(e.target.value)} />
            <select value={order} aria-label="排序" onChange={e => setOrder(e.target.value)}>{orders.map(o => <option key={o}>{o}</option>)}</select>
          </header>
          {cohort && <button className="ml-cohort" onClick={() => setWave(undefined)}>
            {cohort.time}　{cohort.phase}同组　·　查看全部{group} ×</button>}
          <HeatTable rows={rows} selected={selected} span={span} setSpan={chooseSpan} pick={r => setCode(r.code)} />
          <footer>{rows.length} 个{group}　·　涨跌单位 %　·　颜色越深，窗口波动越大</footer>
        </section>
        <div className="ml-right">
          {selected ? <Focus panel={data} row={selected} news={() => inspect({
            code: selected.code, name: selected.name, minute: minute(data.asOf!)
          })} /> : <p className="ml-empty">当前范围没有可展示的行情。</p>}
          <Events signals={data.signals} span={span} open={e => { select(e); setAt(minute(e.time)); }} />
        </div>
      </div>}
    </>}
  </div>;
}
