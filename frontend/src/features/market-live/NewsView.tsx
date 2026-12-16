import { useState } from 'react';
import { useAnalysis, type Context, type NewsFocus } from './analysis';
import { clock, minute, pct, sign, slot, wall } from './live';
import './pulseNews.css';

const labels = {
  PRICE_FIRST: '行情在先', NEWS_FIRST: '消息在先', SAME_MINUTE: '同分钟', OVERLAP: '窗口重叠',
  QUIET: '无明显异动', WAITING: '观察中', SHORT_SESSION: '时段不足', MISSING: '行情缺失',
};
type Timing = keyof typeof labels;
type Result = { move: number; excess: number | null } | null;
type Trigger = { minute: number; phase: string; move: number } | null;
type Link = {
  mention: { code: string; name: string; topic: string; evidence: string };
  timing: Timing; prior: Trigger; next: Trigger;
  before: Result; five: Result; fifteen: Result; thirty: Result;
  history: { count: number; minimum: number; up: number | null; median: number | null; excess: number | null };
};
type Story = {
  id: string; title: string; source: string; url: string | null; kind: string;
  published: string | null; seen: string; visible: string; anchor: number; links: Link[];
  comparison?: { count: number; up: number; down: number; median: number;
    peers: { code: string; name: string; move: number }[] } | null;
};
type News = { scanned: number; truncated: boolean; stories: Story[] };
type Props = Context & { focus?: NewsFocus; clear: () => void; revision: number };
const filters = ['全部', '行情在先', '消息在先', '同期', '无明显异动', '待确认'];

function group(timing: Timing) {
  if (timing === 'OVERLAP' || timing === 'SAME_MINUTE') {
    return '同期';
  }
  return ['WAITING', 'SHORT_SESSION', 'MISSING'].includes(timing) ? '待确认' : labels[timing];
}

function path(five: Result, fifteen: Result) {
  if (!five || !fifteen) {
    return '待完整观察';
  }
  const first = Math.abs(five.move);
  const later = Math.abs(fifteen.move);
  if (first < .05) {
    return later < .05 ? '变化较小' : '后段波动扩大';
  }
  if (five.move * fifteen.move < 0 && later >= .05) {
    return '方向反转';
  }
  if (five.move * fifteen.move <= 0 || later < first / 2) {
    return five.move > 0 ? '冲高回落' : '下探回升';
  }
  if (later === first) {
    return '幅度持平';
  }
  return later > first ? '同向扩大' : '同向收窄';
}

function stamp(value: string | null, day: string | null) {
  if (!value) {
    return '未知';
  }
  return (value.slice(0, 10) === day ? '' : value.slice(5, 10) + ' ') + value.slice(11);
}

function Reactions({ link, at, end }: { link: Link; at: number; end: number }) {
  const results = [link.before, link.five, link.fifteen, link.thirty];
  const max = Math.max(.05, ...results.map(r => Math.abs(r?.move || 0)));
  return <table aria-label="消息前后行情"><thead><tr>
    <th>相对起点</th><th>时刻</th><th>涨跌</th><th className="ml-lane">方向与幅度</th><th>超额 pp</th>
  </tr></thead><tbody>{[-5, 5, 15, 30].map((n, i) => {
    const result = results[i];
    const to = slot(at) + n;
    const valid = to <= 240 && (n > 0 || at + n >= (at > 690 ? 781 : 570));
    const absent = !valid ? '时长不足' : to > slot(end) ? '待到时' : '缺行情';
    return <tr key={n}><th>{n < 0 ? '此前 5 分' : '+' + n + ' 分'}</th>
      <td>{valid ? clock(wall(to)) : '—'}</td>
      <td className={sign(result?.move)}>{result ? pct(result.move) : absent}</td>
      <td><div className="ml-share">{result && <i className={sign(result.move)} style={{
        [result.move < 0 ? 'right' : 'left']: '50%', width: Math.abs(result.move) / max * 50 + '%'
      }} />}</div></td><td className={sign(result?.excess)}>{pct(result?.excess, '')}</td>
    </tr>;
  })}</tbody></table>;
}

function Evidence({ story, link, context, select }: {
  story: Story; link: Link; context: Context; select: (code: string) => void;
}) {
  const { panel, open } = context;
  const { prior, next, mention, history } = link;
  const peers = story.comparison;
  const trigger = (value: Trigger, fallback: string) => value ?
    <button onClick={() => open(mention.code, value.minute)}>
      {clock(value.minute)} {value.phase} <span className={sign(value.move)}>{pct(value.move)}</span> ↗
    </button> : <small>{fallback}</small>;
  const delayed = story.published && Date.parse(story.visible + '+08:00') - Date.parse(story.published + '+08:00') >= 300000;
  return <section className="ml-table ml-news-detail">
    <div className="ml-scroll">
      <header><strong>{story.source}　·　{story.kind}</strong>
        {story.url && /^https?:\/\//i.test(story.url) && <a href={story.url} target="_blank" rel="noopener noreferrer">查看原文 ↗</a>}</header>
      <h2>{story.title}</h2>
      <div className="ml-news-clocks">
        <span>来源发布<b>{stamp(story.published, panel.day)}</b></span>
        <span>首次收录<b className={delayed ? 'ml-warn' : ''}>{stamp(story.seen, panel.day)}</b></span>
        <span>本地可见<b>{stamp(story.visible, panel.day)}</b></span>
      </div>
      <nav aria-label="消息关联标的">{story.links.map(l => <button key={l.mention.code}
        aria-pressed={l.mention.code === mention.code} onClick={() => select(l.mention.code)}>
        {l.mention.name} <span className={sign(l.fifteen?.move)}>{pct(l.fifteen?.move)}</span>
      </button>)}<small>+15 分钟</small></nav>
      <p>{mention.evidence} · {mention.topic}　{story.kind === '行情报道' && '行情报道可能描述已有走势。'}
        {delayed && '消息较晚收录，按本地可见时间判定。'}</p>
      <div className="ml-news-order">
        <div><small>此前最近异动</small>{trigger(prior, '未检出')}</div>
        <div><small>{labels[link.timing]}</small><button onClick={() => open(mention.code, story.anchor)}>{clock(story.anchor)} 起点 ↗</button></div>
        <div><small>同期或随后首次异动</small>{trigger(next, '尚未检出')}</div>
      </div>
      <header><h3>{mention.name} · 价格反应</h3>
        <small title="比较消息后 5 分与 15 分的累计涨跌方向和幅度">{path(link.five, link.fifteen)}</small>
        <button onClick={() => open(mention.code)}>查看分时 ↗</button></header>
      <Reactions link={link} at={story.anchor} end={minute(panel.asOf!)} />
      {peers && <div className="ml-news-peers">
        <p>同期 15 分钟　{peers.count} 个行业　<span className="ml-up">涨 {peers.up}</span>　平 {peers.count - peers.up - peers.down}　<span className="ml-down">跌 {peers.down}</span>　中位 <b className={sign(peers.median)}>{pct(peers.median)}</b></p>
        {peers.peers.length > 0 && <nav aria-label="关联行业对照"><small>行业对照</small>
          {peers.peers.map(p => <button key={p.code} onClick={() => open(p.code, wall(slot(story.anchor) + 15))}>
            {p.name} <b className={sign(p.move)}>{pct(p.move)}</b> ↗
          </button>)}</nav>}
      </div>}
      <div className="ml-news-history">
        <h3>同类消息后 15 分钟</h3>
        <p>{mention.name} · {story.kind} · {mention.topic}，每个交易日取首次。</p>
        {history.count < history.minimum ? <p>有效样本 {history.count} / {history.minimum} 日，样本不足，暂不计算。</p> :
          <p>{history.count} 日中 {history.up} 日上涨　涨跌中位 {pct(history.median)}　超额中位 {pct(history.excess, ' pp')}</p>}
      </div>
    </div>
    <footer>按共用的 {panel.span} 分钟窗口识别异动。后续涨跌从起点计算，跳过午休，超额相对沪深 300。先后顺序不代表因果。</footer>
  </section>;
}

export function NewsView(props: Props) {
  const { focus, panel } = props;
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('');
  const [filter, setFilter] = useState('全部');
  const [picked, setPicked] = useState({ id: '', code: '' });
  const { value, pending } = useAnalysis<News>(props, 'news', '', props.revision);
  if (!value) {
    return pending;
  }
  const keyword = query.trim().toLowerCase();
  const items = value.stories.flatMap(story => {
    if (category && category !== story.kind) {
      return [];
    }
    const seen = minute(story.visible.slice(11));
    if (focus && (story.visible.slice(0, 10) !== panel.day || seen > focus.minute || seen < focus.minute - 30)) {
      return [];
    }
    const links = story.links.filter(({ mention, timing }) => (!focus || focus.code === mention.code) &&
      (filter === '全部' || group(timing) === filter) &&
      [story.title, story.source, mention.code, mention.name, mention.topic].some(s => s.toLowerCase().includes(keyword)));
    return links.length ? [{ story, links }] : [];
  });
  const latestComplete = panel.session === '交易中' ? undefined : items.find(i => i.links[0].fifteen);
  const active = items.find(i => i.story.id === picked.id) || latestComplete || items[0];
  const link = active && (active.story.links.find(l => active.story.id === picked.id && l.mention.code === picked.code) || active.links[0]);
  return <div className="ml-desk ml-news">
    <section className="ml-table">
      <header><h3>消息联动</h3><small>{items.length} 条</small>
        <input type="search" aria-label="搜索关联消息" placeholder="行业 / 新闻 / 代码" value={query} onChange={e => { setPicked({ id: '', code: '' }); setQuery(e.target.value); }} />
        <select aria-label="消息类别" value={category} onChange={e => setCategory(e.target.value)}>
          <option value="">全部类别</option>
          {['行情报道', '政策线索', '公告', '产业及公司'].map(item => <option key={item}>{item}</option>)}
        </select>
      </header>
      {focus && <button className="ml-cohort" onClick={props.clear}>{focus.name}　{clock(focus.minute - 30)}–{clock(focus.minute)} 可见　·　查看全部 ×</button>}
      <nav aria-label="消息先后" className="ml-counts">{filters.map(f =>
        <button key={f} aria-pressed={filter === f} onClick={() => { setFilter(f); setPicked({ id: '', code: '' }); }}>{f}</button>)}</nav>
      <div className="ml-scroll" key={query + category + filter}>
        {items.map(({ story, links }) => <button key={story.id} className="ml-story"
          aria-pressed={story.id === active.story.id} onClick={() => setPicked({ id: story.id, code: links[0].mention.code })}>
          <span><time>{stamp(story.visible, panel.day)}</time>{story.source} · {story.kind}
            <b>{labels[links[0].timing]}</b></span>
          <strong>{story.title}</strong>
          <span>{links.map(l => l.mention.name).join(' / ')}
            <small className={sign(links[0].fifteen?.move)}>+15 分　{pct(links[0].fifteen?.move)}</small></span>
        </button>)}
        {!items.length && <p className="ml-empty">截至 {panel.asOf}，没有符合条件的首版标题。</p>}
      </div>
      <footer>按本地可见时间倒序 · {value.truncated ? '已达读取上限 ' : '扫描 '}{value.scanned} 条首版 · 同标题合并。列表数据取首个匹配标的。</footer>
    </section>
    {active && link ? <Evidence story={active.story} link={link} context={props}
      select={code => setPicked({ id: active.story.id, code })} /> :
      <section className="ml-table ml-empty">可更换筛选或回看时刻。未匹配的消息不用于解释行情。</section>}
  </div>;
}
