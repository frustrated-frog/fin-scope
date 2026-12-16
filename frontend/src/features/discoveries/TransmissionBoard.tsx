import { useState } from 'react';
import { EvidenceChart } from './EvidenceChart';
import { tone } from './Evidence';
import { change, last, num, signed, valid } from './model';
import type { Leg, Period, Route, Transmission } from './studyModel';

const sector = (s: Leg) => s.source === '同花顺行业指数';
const stock = (s: Leg) => s.unit === '原值';
const windowFor = (route: Route, span: number) => route.periods.find(p => p.span === span) ?? last(route.periods);

function direction(route: Route, period: Period) {
  const i = route.stages.findIndex(sector);
  const j = route.stages.length - 1;
  const a = period.changes[i];
  const b = period.changes[j];
  if (!valid(a) || !valid(b)) {
    return '两端暂缺共同收盘价';
  }
  const left = route.stages[i].name;
  const right = route.stages[j].name;
  return right + '较' + left + (b > a ? '强 ' : b < a ? '弱 ' : '持平') +
    (b === a ? '' : num(Math.abs(b - a), ' 个百分点'));
}

function chart(route: Route, period: Period) {
  const labels = route.dates.slice(-period.span - 1);
  const series = route.stages.flatMap(s => {
    const values = s.values.slice(-labels.length);
    if (stock(s) || !values.every(valid) || values[0] <= 0) {
      return [];
    }
    return [{ name: s.name, values: values.map(v => change(values[0], v)) }];
  });
  return series.length ? { labels, series, unit: '%' } : undefined;
}

function contrast(route: Route, period: Period) {
  const i = route.stages.findIndex(sector);
  const j = route.stages.length - 1;
  const x = period.changes[0];
  const a = period.changes[i];
  const b = period.changes[j];
  const flowA = period.flows[i];
  const flowB = period.flows[j];
  if (!valid(x) || !valid(a) || !valid(b)) {
    return '对应区间的收盘数据不全，暂不能判断各环节是否同步。';
  }
  const first = route.stages[i].name;
  const end = route.stages[j].name;
  const names = [a * x < 0 ? first : '', b * x < 0 ? end : ''].filter(Boolean);
  const moves = names.length ? names.join('、') + '与它反向变化。' :
    x * a * b === 0 ? '至少一个环节持平。' : '两端板块与其同向变化。';
  const flows = valid(flowA) && valid(flowB) && (a - b) * (flowA - flowB) < 0 ?
    '表现更强的板块主力净额反而更低。' : '';
  return route.stages[0].name + ' ' + signed(x) + '，' + moves + flows;
}

function evidence(route: Route, p: Period) {
  const stages = route.stages;
  const i = stages.findIndex(sector);
  const j = stages.length - 1;
  const x = p.changes[i];
  const y = p.changes[j];
  const items: string[] = [];
  const quantity = stages.findIndex(stock);
  const price = p.changes[0];
  const count = p.changes[quantity];
  if (valid(price) && valid(count) && quantity === 1 && price * count !== 0) {
    items.push(stages[0].name + (price > 0 ? '期货上涨' : '期货下跌') + '，仓单' +
      (count > 0 ? '增加 ' : '减少 ') + Math.abs(count) + '。' +
      (price > 0 && count < 0 ? '登记库存下降与价格走强同时出现，仍需区分实际消耗和仓单注销。' :
        price < 0 && count > 0 ? '价格走弱与仓单增加同时出现，需核对供给变化。' : '价格与仓单同向，不能只用去库存解释。'));
  }
  if (!valid(x) || !valid(y) || x === y) {
    return items;
  }
  const leader = x > y ? i : j;
  const other = x > y ? j : i;
  const a = stages[leader];
  const b = stages[other];
  const flow = p.flows[leader];
  if (valid(flow) && flow !== 0) {
    items.push(a.name + '区间表现更强，主力净额为 ' + signed(flow, ' 亿') + '。' +
      (flow < 0 ? '价格相对走强与资金净流出并存。' : '可继续观察净流入能否持续。'));
  }
  if (valid(a.earnings?.profit) && valid(b.earnings?.profit) && a.earnings.profit !== b.earnings.profit) {
    const gap = a.earnings.profit - b.earnings.profit;
    items.push('已披露的利润同比中位数，' + a.name + '比' + b.name + (gap < 0 ? '低 ' : '高 ') +
      num(Math.abs(gap)) + ' 个百分点。' + (gap < 0 ? '近期相对强势尚未得到这期利润增速的印证。' : '两者在这期利润增速与近期涨跌上的排序一致。'));
  }
  return items;
}

export function TransmissionBoard({ data, initial, review }: {
  data: Transmission; initial: string; review: (query: string) => void;
}) {
  const [selected, setSelected] = useState(initial);
  const [span, setSpan] = useState(5);
  const route = data.routes.find(r => r.name === selected) ?? data.routes[0];
  if (!route || !data.day) {
    return <p>等待完整收盘数据，页面将自动更新。</p>;
  }
  const p = windowFor(route, span);
  if (!p) {
    return <p>完整收盘日不足两期。</p>;
  }
  const plot = chart(route, p);
  return <>
    <div className="fd-summary">
      <strong>{data.routes.length} 条产业链</strong>
      <span>按沪深 300 交易日对齐　·　{p.start} 至 {data.day}</span>
      <div className="fd-range">{route.periods.map(x => <button key={x.span} aria-pressed={p.span === x.span}
        onClick={() => setSpan(x.span)}>{x.span} 日</button>)}</div>
    </div>
    <div className="fd-board">
      <aside><div className="fd-rail">{data.routes.map(r => {
        const period = windowFor(r, span);
        return <button className="fd-item fd-path" key={r.name} aria-current={route === r} onClick={() => setSelected(r.name)}>
          <strong>{r.name}</strong>
          <span>{r.stages.filter(sector).map(s => s.name).join(' → ')}</span>
          <small>{period && direction(r, period)}</small>
        </button>;
      })}</div></aside>
      <div className="fd-body" key={route.name}><article className="fd-detail">
        <header><span>产业传导　/　{route.name}</span><time>{data.day} 收盘</time></header>
        <h2>{direction(route, p)}</h2>
        <p>{contrast(route, p)}</p>
        <div className="fd-scroll fd-stages"><table>
          <thead><tr><th>环节</th><th>数据来源</th><th>期末读数</th><th>{p.span} 日变化</th><th>主力净额</th></tr></thead>
          <tbody>{route.stages.map((s, i) => {
            const value = last(s.values);
            const diff = stock(s) ? signed(p.changes[i], '', 0) : signed(p.changes[i]);
            const flow = sector(s) ? signed(p.flows[i], ' 亿') : '不适用';
            return <tr key={s.name}>
              <td>{s.name}</td><td>{s.source}</td>
              <td>{valid(value) ? value.toLocaleString('zh-CN') + ' ' + s.unit : '缺失'}</td>
              <td className={tone(diff)}>{diff}</td><td className={tone(flow)}>{flow}</td>
            </tr>;
          })}</tbody>
        </table></div>
        <p className="fd-source">仓单按绝对数量增减。资金净额累计不含起始日，缺任何一日显示 —。下图仅列区间内每天有收盘价的序列，起点归零。</p>
        {plot && <EvidenceChart plot={plot} />}
        <h3>{route.question}</h3>
        <ul className="fd-evidence">{evidence(route, p).map(line => <li key={line}>{line}</li>)}</ul>
        <p>{route.caveat}</p>
        <h3>行业盈利与定价 <small>可比公司中位数</small></h3>
        <div className="fd-scroll"><table>
          <thead><tr>{['行业', '公司', '营收同比', '利润同比', '前期利润同比', '隐含盈利变化', 'PE 变化'].map(h => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{route.stages.filter(sector).map(s => {
            const e = s.earnings;
            return <tr key={s.name}><td>{s.name}</td>{e ? <>
              <td>{e.count}</td>{[e.revenue, e.profit, e.previous, e.implied, e.pe].map((v, i) =>
                <td key={i} className={tone(signed(v))}>{signed(v)}</td>)}
            </> : <td colSpan={6}>可比公司不足或未披露</td>}</tr>;
          })}</tbody>
        </table></div>
        <p className="fd-source">东方财富 · {data.quarter ?? '报告期缺失'} 对照 {data.priorQuarter ?? '前期缺失'}，年初至报告期累计同比。
          估值区间 {data.base ?? '缺失'} 至 {data.valuation ?? '缺失'}。市值除以 PE 反推滚动盈利，各项少于 5 家显示 —。价格联动和已披露财报不能证明因果。</p>
        <div className="fd-related">查看后续验证{route.stages.filter(sector).map(s =>
          <button key={s.name} onClick={() => review(s.name)}>{s.name} ↗</button>)}</div>
      </article></div>
    </div>
  </>;
}
