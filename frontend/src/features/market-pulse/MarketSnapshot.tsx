import { useState } from 'react';

import type { MarketBreadth, MarketPulseWorkspace, SectorRotation } from './marketPulseTypes';
import { comparisonIssue, difference, numberText, sameSample, shareText, validCount, validRatio } from './breadthAnalysis';
import { finite, pct } from './panoramaModel';
import { useBreadthComparison } from './useBreadthComparison';
import './MarketSnapshot.css';

type SnapshotProps = {
  workspace: MarketPulseWorkspace;
  dates: string[];
  onLoad: (date: string) => void;
  onOpenSector?: (code: string) => void;
  onOpenBreadth: () => void;
  onRefresh?: () => void;
  refreshing?: boolean;
};

const sourceLabels: Record<string, string> = {
  TDX_OFFICIAL_DAILY_PACKAGE: '通达信盘后包',
  TENCENT_BATCH_A_SPOT: '腾讯全 A',
  AKSHARE_EASTMONEY_A_SPOT: '东方财富全 A'
};

function source(breadth?: MarketBreadth) {
  return sourceLabels[breadth?.sourceCode ?? ''] ?? breadth?.sourceFamily ?? breadth?.sourceCode ?? '来源未标明';
}

function stamp(value?: string) {
  return value?.replace('T', ' ').slice(0, 16) ?? '时间未提供';
}

function changeText(value: number | undefined, unit = '个百分点') {
  if (!finite(value)) {
    return '—';
  }
  const rounded = Number(value.toFixed(2));
  return `${rounded > 0 ? '+' : ''}${rounded.toFixed(2)}${unit}`;
}

function Summary({ current, previous }: { current?: MarketBreadth; previous?: MarketBreadth }) {
  const trend = current?.trendBreadth;
  const baseTrend = previous?.trendBreadth;
  const equal = sameSample(trend?.ma20ValidCount, baseTrend?.ma20ValidCount);
  const amount = current?.totalAmount;
  const prior = previous?.totalAmount;
  const amountChange = finite(amount) && finite(prior) && prior > 0 ? 100 * (amount / prior - 1) : undefined;
  const shareDelta = (a?: number, b?: number) => validRatio(a) && validRatio(b) ? (a - b) * 100 : undefined;
  const rows = [
    { name: '上涨占比', value: shareText(current?.advanceRatio, 2), delta: shareDelta(current?.advanceRatio, previous?.advanceRatio),
      note: `有效 ${numberText(current?.validCount)} 只` },
    { name: '涨跌中位数', value: pct(current?.medianChangePct), delta: difference(current?.medianChangePct, previous?.medianChangePct),
      note: '按个股涨跌幅排序', sign: current?.medianChangePct },
    { name: '成交额 · 亿元', value: finite(amount) ? (amount / 1e8).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—',
      delta: amountChange, unit: '%', note: '全市场快照' },
    { name: '上涨成交额占比', value: shareText(current?.volumePressure?.advanceAmountRatio, 2),
      delta: shareDelta(current?.volumePressure?.advanceAmountRatio, previous?.volumePressure?.advanceAmountRatio), note: '剔除平盘成交额' },
    { name: 'MA20 上方占比', value: trend?.ma20ValidCount === 0 ? '—' : shareText(trend?.ma20Ratio, 2),
      delta: equal ? shareDelta(trend?.ma20Ratio, baseTrend?.ma20Ratio) : undefined,
      note: `日 K 样本 ${numberText(trend?.ma20ValidCount)} 只`,
      unavailable: previous && !equal ? `样本 ${numberText(baseTrend?.ma20ValidCount)} → ${numberText(trend?.ma20ValidCount)}，不比较` : undefined }
  ];
  return <dl className="mp-facts" aria-label="截面指标及较对照日变化">
    {rows.map(row => <div key={row.name}>
      <dt>{row.name}</dt>
      <dd data-sign={finite(row.sign) ? Math.sign(row.sign) : undefined}>{row.value}</dd>
      <small data-sign={finite(row.delta) ? Math.sign(row.delta) : undefined}>
        {finite(row.delta) ? changeText(row.delta, row.unit) : row.unavailable ?? row.note}
      </small>
    </div>)}
  </dl>;
}

function Participation({ workspace, compare, choose, onOpenBreadth }: {
  workspace: MarketPulseWorkspace; compare: string; choose: (date: string) => void; onOpenBreadth: () => void;
}) {
  const [hover, setHover] = useState('');
  const date = workspace.businessDate ?? '';
  const b = workspace.breadth;
  const points = [...(workspace.historyPoints ?? [])]
    .filter(point => !!point.businessDate && point.businessDate! < date && !['STALE', 'UNAVAILABLE'].includes(point.qualityStatus ?? ''))
    .sort((a, b) => a.businessDate!.localeCompare(b.businessDate!)).slice(-19);
  points.push({ businessDate: date, advanceRatio: b?.advanceRatio, totalAmount: b?.totalAmount, medianChangePct: b?.medianChangePct });
  const active = points.find(point => point.businessDate === (hover || compare)) ?? points[points.length - 1];
  const counts = [b?.advanceCount, b?.flatCount, b?.declineCount];
  const consistent = counts.every(validCount) && counts.reduce((sum, count) => sum + count, 0) === b?.validCount && b.validCount > 0;
  const indices = (b?.indices ?? []).filter(index => index.businessDate === date && !['STALE', 'UNAVAILABLE'].includes(index.qualityStatus ?? ''));
  return <section className="mp-sheet" aria-label="参与度与指数对照">
    <header><h3>个股参与度</h3><button type="button" onClick={onOpenBreadth}>市场宽度 ↗</button></header>
    {consistent ? <div className="mp-split">
      <div><span data-sign="1">上涨 {numberText(b?.advanceCount)}</span><span>平盘 {numberText(b?.flatCount)}</span><span data-sign="-1">下跌 {numberText(b?.declineCount)}</span></div>
      <div aria-hidden="true">{counts.map((value, i) => <i key={i} style={{ flexGrow: value }} />)}</div>
    </div> : <p className="mpa-note">涨平跌家数缺失或与有效家数不符，暂不绘制分布。</p>}
    <div className="mp-sequence">
      <header><strong>上涨占比 · {points.length} 个观测日</strong><span>横线为 50% · 点击柱形切换对照日</span></header>
      <div className="mp-bars" onMouseLeave={() => setHover('')}>
        {points.map((point, i) => {
          const value = point.advanceRatio;
          const key = point.businessDate!;
          return <button key={key} type="button" aria-label={`${key} 上涨占比 ${shareText(value, 2)}`}
            aria-pressed={key === compare} aria-current={key === date ? 'date' : undefined}
            onFocus={() => setHover(key)} onBlur={() => setHover('')} onMouseEnter={() => setHover(key)}
            onClick={() => choose(key === date ? 'none' : key)}>
            {validRatio(value) ? <i style={{ height: `${value * 100}%` }} data-up={value >= .5} /> : <em>—</em>}
            {(i === 0 || i === points.length - 1 || (i % 5 === 0 && i < points.length - 2)) && <small>{key.slice(5)}</small>}
          </button>;
        })}
      </div>
      <div className="mp-legend">
        <time>{active.businessDate}</time><b>{shareText(active.advanceRatio, 2)}</b>
        <span>中位数 {pct(active.medianChangePct)}</span>
        <span>{finite(active.totalAmount) ? numberText(active.totalAmount / 1e8, 2) + ' 亿元' : '成交额缺失'}</span>
      </div>
    </div>
    {indices.length > 0 ? <table aria-label="主要指数涨跌幅">
      <thead><tr><th>指数</th><th>收盘点位</th><th>当日</th><th>5 日</th><th>20 日</th></tr></thead>
      <tbody>{indices.map(index => <tr key={index.code} title={index.sourceCode}>
        <th scope="row">{index.name}</th><td>{numberText(index.close, 2)}</td>
        {[index.return1d, index.return5d, index.return20d].map((value, i) =>
          <td key={i} data-sign={finite(value) ? Math.sign(value) : undefined}>{pct(value)}</td>)}
      </tr>)}</tbody>
    </table> : <p className="mpa-note">缺少同日有效指数。</p>}
  </section>;
}

const fields = { return1d: '当日', return5d: '5 日', return20d: '20 日', mainNetInflow: '净流入', breadthRatio: '上涨占比' };
type Field = keyof typeof fields;

function SectorBoard({ sectors, prior, onOpenSector }: {
  sectors: SectorRotation[]; prior?: SectorRotation[]; onOpenSector?: (code: string) => void;
}) {
  const [field, setField] = useState<Field>('return1d');
  const [ascending, setAscending] = useState(false);
  const [query, setQuery] = useState('');
  const byCode = new Map(prior?.map(sector => [sector.sectorCode, sector]));
  const present = sectors.filter(row => field === 'breadthRatio' ? validRatio(row[field]) : finite(row[field]));
  const sorted = present.sort((a, b) => (ascending ? 1 : -1) * (a[field]! - b[field]!));
  const rows = sorted.filter(row => (row.sectorName + row.sectorCode).toLowerCase().includes(query.trim().toLowerCase()));
  const max = Math.max(...sorted.map(row => Math.abs(row[field]!)), 1e-8);
  const isFlow = field === 'mainNetInflow';
  const isShare = field === 'breadthRatio';
  const format = (value?: number) => isShare ? shareText(value, 1) : isFlow && finite(value) ? changeText(value / 1e8, '') : pct(value);
  const sign = (value?: number) => finite(value) && !isShare ? Math.sign(value) : undefined;
  return <section className="mp-sheet mp-sectors" aria-label="行业横向比较">
    <header><h3>行业强弱 <small>{rows.length} / {sectors.length}</small></h3>
      <input type="search" value={query} placeholder="行业名称或代码" aria-label="筛选行业排行" onChange={event => setQuery(event.target.value)} />
    </header>
    <div className="mp-field">
      {(Object.keys(fields) as Field[]).map(key => <button type="button" key={key} aria-pressed={field === key} onClick={() => setField(key)}>{fields[key]}</button>)}
      <button type="button" onClick={() => setAscending(value => !value)}>{ascending ? '低到高 ↑' : '高到低 ↓'}</button>
    </div>
    <div className="mp-sector-list">
      <table aria-label="行业指标排行">
        <thead><tr><th>行业</th><th>对照日</th><th>所选日</th><th>变化</th></tr></thead>
        <tbody>{rows.map(row => {
          const now = row[field]!;
          const base = byCode.get(row.sectorCode)?.[field];
          const then = isShare && !validRatio(base) ? undefined : base;
          const delta = finite(then) ? (now - then) * (isFlow ? 1e-8 : isShare ? 100 : 1) : undefined;
          return <tr key={row.sectorCode}>
            <th scope="row"><button type="button" disabled={!onOpenSector} onClick={() => onOpenSector?.(row.sectorCode)}>
              {row.sectorName}<span aria-hidden="true"> ↗</span>
            </button></th>
            <td data-sign={sign(then)}>{format(then)}</td>
            <td data-sign={sign(now)}><i style={{ width: `${Math.abs(now) / max * 100}%` }} />{format(now)}</td>
            <td data-sign={sign(delta)}>{changeText(delta, '')}</td>
          </tr>;
        })}</tbody>
      </table>
      {!rows.length && <p className="mpa-note">没有匹配且指标有效的行业。</p>}
    </div>
    <footer>{isFlow ? '主力净流入及变化均以亿元计' : '变化为两日所列指标之差，单位为百分点'} · 按行业代码匹配，缺失显示 —</footer>
  </section>;
}

export function MarketSnapshot({ workspace, dates, onLoad, onOpenSector, onOpenBreadth, onRefresh, refreshing }: SnapshotProps) {
  const comparison = useBreadthComparison(workspace, dates);
  const date = workspace.businessDate ?? '';
  const current = workspace.breadth;
  const issue = workspace.qualityStatus === 'STALE' ? '所选行情过期，暂停比较' : comparisonIssue(current, comparison.previous);
  const previous = issue ? undefined : comparison.previous;
  const updatedLater = workspace.generatedAt && workspace.generatedAt.slice(0, 10) > date;
  const changedSource = previous && previous.sourceCode !== current?.sourceCode;
  const options = [...new Set([date, ...dates])].filter(Boolean).sort().reverse();
  const warnings = [...new Set([...(workspace.warnings ?? []), ...(current?.warnings ?? [])])];
  return <>
    <header className="mdr-header">
      <div className="mdr-header-title">
        <h2>全市场快照</h2>
        <p>{source(current)} · {numberText(current?.validCount)} 只 · 生成于 {stamp(workspace.generatedAt)} 北京时间</p>
      </div>
      <div className="mdr-header-actions">
        <label>交易日<select aria-label="速读交易日" value={date} onChange={event => onLoad(event.target.value)}>
          {options.map(item => <option key={item}>{item}</option>)}
        </select></label>
        <label>对照<select aria-label="速读对照日" value={comparison.date || 'none'} onChange={event => comparison.choose(event.target.value)}>
          <option value="none">不对照</option>
          {comparison.options.map(item => <option key={item}>{item}</option>)}
        </select></label>
        {date !== options[0] && <button type="button" onClick={() => onLoad(options[0])}>回到最新</button>}
        {onRefresh && <button type="button" aria-label="立即补刷新" disabled={refreshing} onClick={onRefresh}>
          {refreshing ? '更新中…' : date === options[0] ? '更新行情' : '重算当日快照'}
        </button>}
      </div>
    </header>
    <div className="mp-checkline">
      <span role="status">
        {updatedLater && <strong>快照生成于交易日之后 · </strong>}
        {issue || (comparison.status === 'loading' ? '正在读取对照日行情…' : comparison.status === 'error'
          ? <>对照日快照缺失或日期不符 <button type="button" onClick={comparison.retry}>重试对照</button></>
          : previous ? <><b>较 {comparison.date}</b> · {source(previous)} · {numberText(previous.validCount)} 只
            {changedSource && <strong>来源有变化，请留意统计差异</strong>}</> : '仅显示所选交易日')}
      </span>
      <details><summary>数据来源与口径</summary>
        <div><p>行情采集于 {stamp(current?.retrievedAt)} · {current?.sourceCode ?? '来源未提供'}</p>
          <p>全市场对照要求两日有效家数均至少 100 只，数量差不超过所选日的 2%。上涨成交额占比剔除平盘。均线宽度按日 K 样本统计，仅比较相同样本数，成分可能不同。</p>
          <p>市场状态规则分反映输入数据的完整程度。关键特征不足为 30 分，缺少市场宽度为 72 分，数据齐全为 84 分。该分数不代表预测准确率。</p>
          {(current?.indices ?? []).map(index => <p key={index.code}>{index.name} · {index.businessDate} · {index.sourceCode ?? '来源缺失'} · {index.qualityStatus}</p>)}
          {warnings.map(note => <p key={note}>{note}</p>)}
        </div>
      </details>
    </div>
    <Summary current={current} previous={previous} />
    <div className="mp-pair">
      <Participation workspace={workspace} compare={comparison.date} choose={comparison.choose} onOpenBreadth={onOpenBreadth} />
      <SectorBoard sectors={workspace.sectors ?? []} prior={issue ? undefined : comparison.sectors} onOpenSector={onOpenSector} />
    </div>
  </>;
}
