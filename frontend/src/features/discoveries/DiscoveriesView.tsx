import { useEffect, useMemo, useRef, useState } from 'react';
import { useFeed } from './useFeed';
import { TransmissionBoard } from './TransmissionBoard';
import { ReviewBoard } from './ReviewBoard';
import type { Archive, Transmission } from './studyModel';
import { discover, selectFindings, topics as topicFindings } from './findings';
import { Evidence } from './Evidence';
import { indicatorFindings, radarFindings } from './radar';
import { groups, median, num, signed, valid } from './model';
import type { Company, Digest, Finding, Group, History, Industries, Radar, Tape } from './model';
import './discoveries.css';

type Tab = Group | '精选' | '产业传导' | '异象验证';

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
  const [group, setGroup] = useState<Tab>('市场异象');
  const [search, setSearch] = useState('');
  const [id, setId] = useState('');
  const [company, setCompany] = useState('');
  const [span, setSpan] = useState(5);
  const [revision, setRevision] = useState(0);
  const [limit, setLimit] = useState(30);
  const pane = useRef<HTMLDivElement>(null);
  const rail = useRef<HTMLDivElement>(null);
  const version = revision + refreshRevision;
  const focused = group === '市场异象';
  const overview = group === '精选';
  const tracking = group === '产业跟踪';
  const studying = group === '产业传导' || group === '异象验证';
  const chains = useFeed<Transmission>('transmission', version, group === '产业传导');
  const cases = useFeed<Archive>('reviews', version, group === '异象验证');
  const radar = useFeed<Radar>('radar', version, focused || overview);
  const tape = useFeed<Tape>('tape', version, !focused && !tracking && !studying);
  const topics = useFeed<Digest>('topics', version, overview || group === '宏观数据' || group === '主题演化');
  const industries = useFeed<Industries>('industries', version, overview || group === '行业财报' || group === '定价变化');
  const history = useFeed<History>('indicators', version, overview || tracking);
  const signals = useMemo(() => radar.data ? radarFindings(radar.data) : [], [radar.data]);
  const readings = useMemo(() => history.data ? indicatorFindings(history.data) : [], [history.data]);
  const all = useMemo(() => {
    if (focused || studying) {
      return signals;
    }
    const data = history.data;
    const extras = tracking ? (data ? topicFindings({ topics: data.topics, totals: {}, truncated: false }, data.sectors) : [])
      : discover(tape.data, topics.data, industries.data, span);
    return [...signals, ...readings, ...extras].sort((a, b) => b.rank - a.rank);
  }, [studying, focused, tracking, signals, readings, history.data, tape.data, topics.data, industries.data, span]);
  const list = useMemo(() => selectFindings(all, group, search), [all, group, search]);
  const selected = list.find(r => r.id === id) ?? list[0];
  const item = company && industries.data ? companyItem(industries.data, company) : selected;
  const feeds = [radar, tape, topics, industries, history, chains, cases];
  const pending = feeds.some(feed => feed.pending);
  const warnings = feeds.flatMap((feed, i) => feed.error ?
    [['市场异象', '市场行情', '新闻', '财报', '产业数据', '产业传导', '异象验证'][i] + ' · ' + feed.error + (feed.data ? '（保留上次结果）' : '')] : []);
  const study = group === '产业传导' ? chains.data : group === '异象验证' ? cases.data : undefined;
  useEffect(() => {
    if (!study || ('scannedAt' in study ? study.scannedAt : study.routes.length)) {
      return;
    }
    const timer = window.setTimeout(() => setRevision(n => n + 1), 8000);
    return () => window.clearTimeout(timer);
  }, [study]);
  if (study?.warnings.length) {
    warnings.push(...study.warnings);
  }
  const unavailable = focused ? radar.data?.unavailable : tracking || overview ? history.data?.unavailable : undefined;
  if (unavailable?.length) {
    warnings.push('产业序列未更新，已保留可用读数 · ' + unavailable.join('、'));
  }
  if ((overview || group === '行业财报' || group === '定价变化') && industries.data?.reason) {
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
  const choose = (next: Tab, query = '', key = '') => {
    setGroup(next);
    setSearch(query);
    setId(key);
    setCompany('');
  };
  const empty = search ? '没有匹配的发现，试试其他关键词。' : focused && radar.data?.checked ?
    '本次没有达到同向前 5% 的异象。' : '当前数据不足，暂时无法生成这类对照。';
  return <div className="fd">
    <div className="fd-controls">
      <nav aria-label="发现分类">{(['市场异象', '产业传导', '异象验证', '精选', ...groups.slice(1)] as const).map(g =>
        <button key={g} aria-pressed={group === g} onClick={() => choose(g)}>{g}</button>)}</nav>
      <button className="fd-reload" disabled={pending} onClick={() => setRevision(n => n + 1)}>
        {pending ? '正在读取' : '↻ 更新'}</button>
    </div>
    {focused && radar.data && <div className="fd-summary">
      <strong>{radar.data.signals.length} 条异象</strong>
      <span>已比较 {radar.data.checked} 项　·　跳过 {radar.data.skipped} 项</span>
      <span>至少 20 次历史对照　·　同向前 5%</span>
      <time>扫描于 {radar.data.scannedAt.replace('T', ' ')} 北京时间</time>
    </div>}
    {warnings.length > 0 && <div role="alert">{warnings.join('　')}</div>}
    {studying && pending && !study && <p role="status">正在读取产业和异象档案…</p>}
    {group === '产业传导' ? (chains.data && <TransmissionBoard data={chains.data} initial={id}
      review={query => choose('异象验证', query)} />) :
      group === '异象验证' ? (cases.data && <ReviewBoard data={cases.data} initial={id} query={search}
        version={version} setQuery={setSearch} />) :
    <div className="fd-board">
      <aside>
        <div className="fd-search">
          <input type="search" value={search} placeholder={focused ? '查板块、品种或异象类型' : '查行业、标的、主题或代码'} aria-label="搜索市场发现"
            onChange={e => choose(group, e.target.value)} />
          <span>{list.length} 条</span>
        </div>
        <div className="fd-rail" ref={rail}>
          {!list.length && <p>{pending ? '正在对照市场快照…' : empty}</p>}
          {list.slice(0, limit).map(row => <button className="fd-item" key={row.id}
            aria-current={selected?.id === row.id} onClick={() => { setId(row.id); setCompany(''); }}>
            <span><b>{row.badge ?? row.group}</b><time>{row.day}</time></span><strong>{row.title}</strong>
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
          select={r => choose(r.group, r.name, r.id)} /> : <p>{pending ? '正在读取市场发现…' : empty}</p>}
        {item?.group === '市场异象' && <button className="fd-more"
          onClick={() => choose('异象验证', item.name, item.id + '-' + item.day)}>查看后续验证 ↗</button>}
        {item?.drill && <button className="fd-more" onClick={() => choose('产业跟踪', item.drill)}>
          查看{item.drill}的产业数据 ↗</button>}
      </div>
    </div>}
  </div>;
}
