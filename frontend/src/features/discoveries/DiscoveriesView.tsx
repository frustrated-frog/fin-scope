import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../../shared/api/client';
import { discover, selectFindings } from './findings';
import { Evidence } from './Evidence';
import { groups, median, num, signed, valid } from './model';
import type { Company, Digest, Finding, Group, Industries, Tape } from './model';
import './discoveries.css';

type Feed<T> = { data?: T; pending: boolean; error?: string };
function useFeed<T>(path: string, revision: number) {
  const [feed, setFeed] = useState<Feed<T>>({ pending: true });
  useEffect(() => {
    const controller = new AbortController();
    setFeed(previous => ({ pending: true, data: previous.data }));
    api<T>('/api/discoveries/' + path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) {
        setFeed({ pending: false, data });
      }
    }).catch(error => {
      if (!controller.signal.aborted) {
        setFeed(previous => ({ data: previous.data, pending: false, error: error.message || '读取失败' }));
      }
    });
    return () => controller.abort();
  }, [path, revision]);
  return feed;
}

function companyItem(data: Industries, code: string): Finding | undefined {
  const c = data.companies.find(row => row.code === code);
  if (!c) {
    return;
  }
  const peers = data.companies.filter(r => r.sector === c.sector);
  const fields: [string, (row: Company) => number | null | undefined][] = [
    ['营收同比', r => r.revenue], ['利润同比', r => r.profit], ['前期利润同比', r => r.priorProfit],
    ['加权 ROE', r => r.roe], ['总市值变化', r => r.capChange], ['PE 变化', r => r.peChange], ['隐含盈利变化', r => r.earningsChange]
  ];
  return {
    id: 'stock-' + code, name: c.name + ' · ' + c.code, sector: c.sector, group: '行业财报',
    day: data.day, title: c.name + '与' + c.sector + '的行业中位数', rank: 0,
    note: (data.quarter || '无共同报告期') + ' 累计财报，披露日 ' + (c.announced || '未知') + '。估值区间 ' +
      (data.base || '历史不足') + ' 至 ' + data.day + '。',
    metrics: [['利润同比', signed(c.profit)], ['营收同比', signed(c.revenue)], ['PE TTM', num(c.pe)], ['PB', num(c.pb)]],
    source: '东方财富 · 对照组含本公司。每项按有效公司计算，少于 5 家隐藏中位数。缺失项、非正 PE 的变化显示为 —。隐含盈利为市值除以 PE TTM。',
    table: { title: '逐项比较', columns: ['指标', '公司', '行业中位数', '差距', '有效公司'], rows: fields.map(([label, get]) => {
      const values = peers.map(get).filter(valid);
      const mid = values.length >= 5 ? median(values) : null;
      const v = get(c);
      return [label, signed(v), signed(mid), valid(v) && valid(mid) ? signed(v - mid, ' pp') : '—', String(values.length)];
    }) }
  };
}

export function DiscoveriesView({ refreshRevision = 0 }: { refreshRevision?: number }) {
  const [group, setGroup] = useState<Group | '精选'>('精选');
  const [search, setSearch] = useState('');
  const [id, setId] = useState('');
  const [company, setCompany] = useState('');
  const [span, setSpan] = useState(5);
  const [revision, setRevision] = useState(0);
  const [limit, setLimit] = useState(30);
  const pane = useRef<HTMLDivElement>(null);
  const rail = useRef<HTMLDivElement>(null);
  const tape = useFeed<Tape>('tape', revision + refreshRevision);
  const topics = useFeed<Digest>('topics', revision + refreshRevision);
  const industries = useFeed<Industries>('industries', revision + refreshRevision);
  const all = useMemo(() => discover(tape.data, topics.data, industries.data, span),
    [tape.data, topics.data, industries.data, span]);
  const list = useMemo(() => selectFindings(all, group, search), [all, group, search]);
  const selected = list.find(r => r.id === id) ?? list[0];
  const item = company && industries.data ? companyItem(industries.data, company) : selected;
  const pending = tape.pending || topics.pending || industries.pending;
  const warnings = [tape, topics, industries].flatMap((feed, i) => feed.error ?
    [['市场行情', '新闻', '财报'][i] + ' · ' + feed.error + (feed.data ? '（保留上次结果）' : '')] : []);
  if (industries.data?.reason) {
    warnings.push(industries.data.reason);
  }
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) {
        setRevision(n => n + 1);
      }
    }, 300000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    if (pane.current) {
      pane.current.scrollTop = 0;
    }
  }, [item?.id, span]);
  useEffect(() => {
    if (rail.current) {
      rail.current.scrollTop = 0;
    }
    setLimit(30);
  }, [group, search]);
  const related = item?.sector ? all.filter(r => r.sector === item.sector && r.id !== item.id).slice(0, 5) : [];
  const choose = (next: Group | '精选', query = '', key = '') => {
    setGroup(next);
    setSearch(query);
    setId(key);
    setCompany('');
  };
  const empty = search ? '没有匹配的发现，试试行业名称或股票代码。' : '当前数据不足，暂时无法生成这类对照。';
  return <div className="fd">
    <div className="fd-controls">
      <nav aria-label="发现分类">{(['精选', ...groups] as const).map(g =>
        <button key={g} aria-pressed={group === g} onClick={() => choose(g)}>{g}</button>)}</nav>
      <button className="fd-reload" disabled={pending} onClick={() => setRevision(n => n + 1)}>
        {pending ? '正在读取' : '↻ 更新'}</button>
    </div>
    {warnings.length > 0 && <div role="alert">{warnings.join('　')}</div>}
    <div className="fd-board">
      <aside>
        <div className="fd-search">
          <input type="search" value={search} placeholder="查行业、标的、主题或代码" aria-label="搜索市场发现"
            onChange={e => choose(group, e.target.value)} />
          <span>{list.length} 条</span>
        </div>
        <div className="fd-rail" ref={rail}>
          {!list.length && <p>{pending ? '正在对照市场快照…' : empty}</p>}
          {list.slice(0, limit).map(row => <button className="fd-item" key={row.id}
            aria-current={selected?.id === row.id} onClick={() => { setId(row.id); setCompany(''); }}>
            <span><b>{row.group}</b><time>{row.day}</time></span><strong>{row.title}</strong>
          </button>)}
          {limit < list.length && <button className="fd-more" onClick={() => setLimit(n => n + 30)}>显示更多发现</button>}
        </div>
      </aside>
      <div className="fd-body" ref={pane}>
        {item && (item.group === '跨市联动' || item.group === '历史规律') && <div className="fd-range">
          {item.group === '跨市联动' ? '比较区间' : '后续观察'}
          {[1, 5, 10, 20].map(n => <button key={n} aria-pressed={span === n} onClick={() => setSpan(n)}>{n} 期</button>)}
        </div>}
        {company && <button className="fd-back" onClick={() => setCompany('')}>← 返回行业</button>}
        {item ? <Evidence key={item.id} item={item} filter={search.trim()} open={setCompany} related={related}
          select={r => choose(r.group, r.name, r.id)} /> : <p>{pending ? '正在读取新闻、行情与财报…' : empty}</p>}
      </div>
    </div>
  </div>;
}
