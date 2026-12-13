import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { type Board, type BoardFilters, type DeskView, type EventRow, type ResearchGroup, chinaDay, dayOffset, tone } from './reactionBoardModel';
import { type EventType, dateTime, eventLabels, signed, subtypeLabels } from './reactionTypes';
import { ReactionActivity } from './ReactionActivity';

const PAGE_SIZE = 20;
const fmt = (n: number) => n.toLocaleString('zh-CN');
const baseFilters: BoardFilters = { day: '', type: '', search: '', subtype: '', sessions: 5, primaryOnly: false, ascending: false, page: 1 };
type Open = (id: number) => void;

export function ReactionBoard({ view, navigate, onOpen, revision, onRevision }: {
  view: DeskView; navigate: (next: DeskView) => void; onOpen: Open; revision: number; onRevision: (revision: number) => void;
}) {
  const [filters, setFilters] = useState(baseFilters);
  const [search, setSearch] = useState('');
  const [result, setResult] = useState<{ key: string; data: Board }>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [activity, setActivity] = useState(false);
  const [lastAvailable, setLastAvailable] = useState<{ day: string; revision: number; today: string }>();
  const [today, setToday] = useState(chinaDay);
  useEffect(() => {
    const timer = window.setInterval(() => setToday(chinaDay()), 60000);
    return () => window.clearInterval(timer);
  }, []);
  const fallback = lastAvailable?.revision === revision && lastAvailable.today === today ? lastAvailable.day : '';
  const requestedDay = filters.day || fallback || today;
  const params = new URLSearchParams({ view, page: String(filters.page), size: String(PAGE_SIZE),
    sessions: String(filters.sessions), ascending: String(filters.ascending), primaryOnly: String(filters.primaryOnly) });
  if (view === 'DAY') {
    params.set('date', requestedDay);
  }
  for (const key of ['search', 'type', 'subtype'] as const) {
    if (filters[key]) {
      params.set(key, filters[key]);
    }
  }
  const path = '/api/investment-reactions/board?' + params;
  const request = path + '#' + revision + ':' + attempt;
  const data = result?.key === request ? result.data : undefined;
  useEffect(() => {
    const abort = new AbortController();
    setError('');
    void api<Board>(path, { signal: abort.signal }).then(next => {
      if (abort.signal.aborted) {
        return;
      }
      if (!next?.totals || !Array.isArray(next.rows) || !Array.isArray(next.days)
          || !Array.isArray(next.movers) || !Array.isArray(next.distributions) || !/^\d{4}-\d\d-\d\d$/.test(next.date)
          || (view === 'DAY' && next.date !== requestedDay)) {
        throw new Error('事件日期或数据格式异常，请重新读取');
      }
      const last = next.days.filter(item => item.events > 0 && item.date < today).pop();
      if (view === 'DAY' && !filters.day && !fallback && !next.totals.dayEvents && last) {
        setLastAvailable({ day: last.date, revision, today });
        return;
      }
      setResult({ key: request, data: next });
      onRevision(next.revision);
    }).catch(reason => {
      if (!abort.signal.aborted) {
        setError(reason instanceof Error ? reason.message : '无法读取事件');
      }
    });
    return () => abort.abort();
  }, [path, request, filters.day, view, onRevision, requestedDay, today, fallback, revision]);

  function update(patch: Partial<BoardFilters>) {
    setFilters(prev => ({ ...prev, page: 1, ...patch }));
  }
  const current = view === 'DAY';
  const history = view === 'HISTORY';
  const performance = view === 'PERFORMANCE';
  const day = requestedDay;
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const heading = { DAY: '披露明细', RADAR: '跟踪中', HISTORY: '已结束的样本', PERFORMANCE: '窗口表现排行',
    FAILED: '行情异常记录', STOCK: '股票', FOLLOWING: '关注事件' }[view];
  return <div className="io-desk">
    {current && <div className="io-summary">
      <div className="io-date"><label>披露日期 · 北京时间<input type="date" aria-label="披露日期" value={day} max={today}
        onChange={event => update({ day: event.target.value || today })} /></label>
        <div><button aria-label="前一天" onClick={() => update({ day: dayOffset(day, -1) })}>‹</button>
          <button onClick={() => update({ day: today })}>今天</button>
          <button aria-label="后一天" disabled={day >= today} onClick={() => update({ day: dayOffset(day, 1) })}>›</button></div></div>
      {data && <>
        <div className="io-count"><small>当日事件</small><strong>{fmt(data.totals.dayEvents)}</strong><span>{fmt(data.totals.dayStocks)} 只股票</span></div>
        <CalendarStrip data={data} select={date => update({ day: date })} />
        <button className="io-count" onClick={() => navigate('RADAR')}><small>全库跟踪 ↗</small><strong>{fmt(data.totals.tracking)}</strong><span>件事件</span></button>
        <button className="io-count" onClick={() => navigate('STOCK')}><small>覆盖股票 ↗</small><strong>{fmt(data.totals.stocks)}</strong><span>只证券</span></button>
        <button className="io-count" data-warn={data.totals.failed > 0} onClick={() => navigate('FAILED')}><small>行情异常 ↗</small><strong>{data.totals.failed}</strong><span>条样本</span></button>
      </>}
    </div>}
    {current && !filters.day && fallback && <div className="io-notice">
      {today} 暂无已收录的披露，正在查看最近有记录的 {fallback}。
      <button onClick={() => update({ day: today })}>查看今天</button>
    </div>}
    <form className="io-filter" onSubmit={event => { event.preventDefault(); update({ search: search.trim() }); }}>
      <input aria-label="搜索当前视图事件" type="search" maxLength={200} value={search} placeholder="公司、代码或标题" onChange={event => setSearch(event.target.value)} />
      <button type="submit">搜索</button>
      <select aria-label="筛选事件类型" value={filters.type} onChange={event => update({ type: event.target.value as EventType, subtype: '' })}>
        <option value="">全部类型</option>{Object.entries(eventLabels).map(([k, label]) => <option value={k} key={k}>{label}</option>)}
      </select>
      <select aria-label="筛选事件子类" value={filters.subtype} onChange={event => update({ subtype: event.target.value, type: '' })}>
        <option value="">全部子类</option>{Object.entries(subtypeLabels).map(([k, label]) => <option value={k} key={k}>{label}</option>)}
      </select>
      <button type="button" aria-pressed={filters.primaryOnly} onClick={() => update({ primaryOnly: !filters.primaryOnly })}>仅专项与标题主体</button>
      {(history || performance) && <select aria-label="统计交易日窗口" value={filters.sessions} onChange={e => update({ sessions: Number(e.target.value) })}>
        {[1, 3, 5].map(n => <option key={n} value={n}>T+{n} 交易日</option>)}</select>}
      {performance && <button type="button" onClick={() => update({ ascending: !filters.ascending })}>{filters.ascending ? '低到高 ↑' : '高到低 ↓'}</button>}
      <button type="button" onClick={() => { setSearch(''); update({ ...baseFilters, day: filters.day }); }}>重置筛选</button>
      {view === 'FOLLOWING' && <button type="button" aria-pressed={activity} onClick={() => setActivity(value => !value)}>每日变化记录</button>}
      <span>基准 · 沪深300</span>
    </form>
    {error ? <p role="alert">{error} <button onClick={() => setAttempt(value => value + 1)}>重试</button></p>
      : !data ? <div role="status" className="io-wait">正在读取观察数据…</div> : <>
        {activity && <ReactionActivity revision={revision} onOpen={onOpen} />}
        {history && <Distribution groups={data.distributions} filters={filters} select={subtype => {
          setSearch(''); update({ ...baseFilters, sessions: filters.sessions, subtype });
        }} />}
        <div className={current ? 'io-columns' : ''}>
          <section className="io-stream">
            <header><h4>{heading} <span>{fmt(data.total)} 条</span></h4>
              <small>{current ? '专项优先 · 每行一条事件与股票关联' : performance ? '已完成窗口 · 相对沪深300 / 百分点' :
                view === 'RADAR' ? fmt(data.totals.tracking) + ' 件全库事件 · 同一事件可关联多股' : '按事件公开时间排列'}</small></header>
            {!data.rows.length ? <div className="io-wait">{view === 'FOLLOWING' ? '暂无符合筛选的关注记录。打开事件详情即可关注。' : '该范围暂无记录，试试其他日期或筛选条件。'}</div> :
              <div className="io-list" key={request}><table aria-label={heading}><thead><tr><th>公开</th><th>股票 / 关联</th><th>事件与证据</th>
                {!current && <><th>T+1</th><th>T+3</th><th>T+5</th><th>收盘回撤</th></>}<th>最新反应</th></tr></thead>
                <tbody>{data.rows.map(row => <ObservationRow key={row.id} row={row} compact={current} onOpen={onOpen} />)}</tbody></table></div>}
            <footer><span>相对表现为收益差 · 单位为百分点</span>
              <button disabled={filters.page <= 1} onClick={() => update({ page: filters.page - 1 })}>上一页</button>
              <b>{filters.page} / {totalPages}</b>
              <button disabled={filters.page >= totalPages} onClick={() => update({ page: filters.page + 1 })}>下一页</button></footer>
          </section>
          {current && <MoverPanel data={data} onOpen={onOpen} />}
        </div>
      </>}
  </div>;
}

function CalendarStrip({ data, select }: { data: Board; select: (date: string) => void }) {
  const peak = Math.max(1, ...data.days.map(day => day.events));
  const [hover, setHover] = useState('');
  const days = Array.from({ length: 14 }, (_, i) => dayOffset(data.date, i - 13));
  const count = (day: string) => data.days.find(item => item.date === day)?.events ?? 0;
  return <div className="io-calendar" onMouseLeave={() => setHover('')} onBlur={() => setHover('')}>
    <div><span>近 14 天披露数量</span><b>{hover ? hover.slice(5) + ' · ' + count(hover) + ' 件' : '按公开日 · 点击查看'}</b></div>
    <section>{days.map(day => <button key={day} aria-label={day + ' 公开 ' + count(day) + ' 件事件'} aria-pressed={day === data.date}
      onFocus={() => setHover(day)} onMouseEnter={() => setHover(day)} onClick={() => select(day)}>
      <i style={{ height: Math.max(1, Math.round(32 * count(day) / peak)) }} /><span>{day.slice(-2)}</span>
    </button>)}</section>
  </div>;
}

function ObservationRow({ row, onOpen, compact }: { row: EventRow; onOpen: Open; compact: boolean }) {
  const label = subtypeLabels[row.subtype ?? ''] || '未分类';
  const name = row.name || row.code;
  const clock = dateTime(row.publishedAt);
  const role = row.linked > 1 ? row.role + ' · ' + row.linked + ' 股' : row.role;
  const direction = tone(row.relativePp);
  const progress = row.failed ? '行情异常' : row.sessions ? 'T+' + row.sessions : row.ended ? '缺少行情' : row.firstSession ? '待首日收盘' : '待核验';
  return <tr onClick={() => onOpen(row.id)}>
    <td><time title={clock}>{row.publishedAt ? clock.slice(11) : '—'}</time>{!compact && <small>{clock.slice(0, 10)}</small>}</td>
    <td><strong>{name}</strong><small title={row.relation}>{role}</small></td>
    <td><span data-kind={row.subtype?.split('_')[0]}>{label}</span> <small>{row.code}{row.followed && ' · 已关注'}</small>
      <button type="button" title={row.title} aria-label={name + ' · ' + row.title}>{row.title}</button></td>
    {!compact && <>{[row.pp1, row.pp3, row.pp5].map((value, index) => <td key={index} data-tone={tone(value)}>{signed(value)}</td>)}
      <td>{row.drawdownPct == null ? '—' : row.drawdownPct.toFixed(2) + '%'}</td></>}
    <td>{row.sessions && !row.failed ? <><b data-tone={direction}>{signed(row.relativePp)}</b><small>{progress} · {row.lastSession?.slice(5)}</small></>
      : <><b data-warn={row.failed}>{progress}</b><small>{row.failed ? '查看原因' : row.firstSession?.slice(5) ?? '—'}</small></>}</td>
  </tr>;
}

function MoverPanel({ data, onOpen }: { data: Board; onOpen: Open }) {
  const max = Math.max(1, ...data.movers.map(row => Math.abs(row.pp5 ?? 0)));
  return <aside className="io-movers">
    <header><h4>五日反应 <span>偏离幅度</span></h4><small>截至 {data.totals.latestClose || '—'}</small></header>
    <section><div className="io-labels"><span>个股</span><span>跑输</span><span>跑赢</span><span>相对 pp</span></div>
      {data.movers.map(row => <button key={row.id} title={row.title} onClick={() => onOpen(row.id)}>
        <span>{row.name || row.code}<small>{subtypeLabels[row.subtype ?? ''] || '待分类'}</small></span>
        <i><em data-tone={tone(row.pp5)} style={{ width: 50 * Math.abs(row.pp5 ?? 0) / max + '%' }} /></i>
        <b data-tone={tone(row.pp5)}>{signed(row.pp5)}</b>
      </button>)}
      {!data.movers.length && <p>暂无完整窗口</p>}
    </section>
    <p>全库最新到期日 · 每股保留最早披露，按相对沪深300的收益差绝对值取前 8。同期事件可能重叠。</p>
  </aside>;
}

function Distribution({ groups, filters, select }: { groups: ResearchGroup[]; filters: BoardFilters; select: (subtype: string) => void }) {
  return <section className="io-distribution">
    <header><h4>全库专项事件 <span>T+{filters.sessions} · 已结束样本</span></h4><small>点击子类筛选下方明细 · 分布不随明细筛选改变</small></header>
    <div><table aria-label="历史事件收益差分布"><thead><tr><th>事件子类</th><th>事件数</th><th>股票样本</th><th>跑赢比例</th>
      <th>中位数 pp</th><th>中间 50% 区间 pp</th>{filters.sessions === 5 && <th>收盘回撤中位数</th>}</tr></thead>
      <tbody>{groups.map(g => <tr key={g.subtype} onClick={() => select(g.subtype)}>
        <td><button aria-pressed={filters.subtype === g.subtype}>{subtypeLabels[g.subtype] || g.subtype}</button></td>
        <td>{g.events}</td><td>{g.samples}</td>
        <td>{g.median == null ? '—' : (100 * g.positive / g.samples).toFixed(1) + '%'}</td>
        <td data-tone={tone(g.median)}>{signed(g.median)}</td>
        <td>{g.median == null ? '样本不足' : signed(g.lower) + ' 至 ' + signed(g.upper)}</td>
        {filters.sessions === 5 && <td>{g.medianDrawdown == null ? '—' : g.medianDrawdown.toFixed(2) + '%'}</td>}
      </tr>)}</tbody></table></div>
    <p>按同事项同股最早披露去重，剔除异常与不完整窗口。少于 3 件事件不展示分布。按股票样本统计，关联样本可能重叠，历史比例不代表未来概率。</p>
  </section>;
}
