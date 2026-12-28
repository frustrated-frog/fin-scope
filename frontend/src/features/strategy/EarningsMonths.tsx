import { useMemo, useState } from 'react';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { ParticipationRibbon } from './ParticipationRibbon';
import { pct, ratio, signed, tone } from './longHorizonReport';
import { names, rules, type Month, type Part, type Rule, type Seats } from './earningsReport';

const fields: [keyof Seats, string][] = [
  ['size', '目标席位'], ['common', '盈利与同行均可用'], ['fast', '盈利加速为正'],
  ['rising', '盈利变化为正'], ['fallingFast', '加速为正但盈利仍在下降'], ['losses', '估算滚动盈利为负'],
  ['meanPeer', '可用股票的平均同行改善面'], ['industries', '已识别行业数'], ['largest', '最大已识别行业席位'],
];

function show(s: Seats, key: keyof Seats) {
  const value = s[key];
  if (value === null) {
    return '同行不足';
  }
  return key === 'meanPeer' ? ratio(value) : value;
}

function Targets({ m }: { m: Month }) {
  return <section className="lh-panel">
    <header><h4>{m.day} 收盘选股</h4><span>主组与原组重合 {m.overlap} 席</span></header>
    <table aria-label="目标证券特征"><thead><tr><th>当月目标</th><th>主组</th><th>原三项等权</th></tr></thead>
      <tbody>{fields.map(([key, label]) =>
        <tr key={key}><th>{label}</th><td>{show(m.DUAL, key)}</td><td>{show(m.BALANCED, key)}</td></tr>)}</tbody></table>
    <p>只统计收盘后选定的目标。加速为正仍可能是亏损收窄，盈利为负与其他行可以重叠。下单后可能遇到整手、价限或停牌限制。</p>
  </section>;
}

function Source({ m }: { m: Month }) {
  return <section className="lh-panel">
    <header><h4>选股时已知的输入</h4>
      <span className={m.stale ? 'lh-warn' : ''}>{m.stale ? '行业名单已超过 18 个月' : '行业名单在 18 个月内'}</span>
    </header>
    <dl className="eb-sources">
      <div><dt>前 1、4、7 个月估值日</dt><dd>{m.dates.join(' / ')}</dd></div>
      <div><dt>国证二级行业名单截止</dt><dd>{m.vintage} · 匹配 {m.matched} 只</dd></div>
      <div><dt>盈利可用 / 同行可用</dt><dd>{m.valued} / {m.peers} 只</dd></div>
      <div><dt>共同覆盖 / 当月股票池</dt><dd>{m.common} / {m.count} 只 · {ratio(m.common / m.count)}</dd></div>
      <div><dt>加速幅度视为持平</dt><dd>{m.flat} 只</dd></div>
    </dl>
    <p>市值除以滚动市盈率估算盈利，三个月变化的差额除以最早一期销售额得到加速。幅度不超过销售额的 0.05% 视为持平。</p>
    <p>同行剔除自身，至少 10 只且覆盖半数。改善记 1，持平记 0.5，下降记 0。缺资料的股票保留在原池，对应排名取中性。</p>
    <small>估值可能事后修订，不能等同于当日实报。2022 年后沿用最后一版已核对的完整名单。</small>
  </section>;
}

export function EarningsMonths({ p, rule, choose }: { p: Part; rule: Rule; choose: (r: Rule) => void }) {
  const [index, select] = useState(p.months.length - 1);
  const m = p.months[index];
  const peer = rule === 'BALANCED' ? 'DUAL' : 'BALANCED';
  const comparison = peer === 'DUAL' ? '较主组' : '较原组';
  const bars = p.months.map(v => {
    const amount = v.nets[rule] - v.nets[peer];
    return { date: v.start, value: amount, label: v.end + ' ' + comparison + ' ' + signed(amount) + ' 个百分点' };
  });
  const points = useMemo(() => {
    const curve = [{ at: p.signal, equity: 250000, benchmark: 250000, control: 250000 }];
    for (const item of p.months) {
      const previous = curve[curve.length - 1];
      curve.push({ at: item.end, equity: previous.equity * (1 + item.nets[rule]),
        benchmark: previous.benchmark * (1 + item.nets['000300']), control: previous.control * (1 + item.nets[peer]) });
    }
    return curve;
  }, [p, rule, peer]);
  const stale = p.months.filter(v => v.stale);
  const avg = (key: 'DUAL' | 'BALANCED') =>
    (p.months.reduce((s, x) => s + x[key].largest, 0) / p.months.length).toFixed(2);
  return <div className="eb-grid">
    <section className="lh-panel lh-chart">
      <header><h4>全期累计收益 · 月末收盘</h4><span>25 万元标准账户</span></header>
      <ExperimentReturnChart points={points} capital={250000} name={names[rule]} controlLabel={names[peer]}
        selection={{ index: index + 1, first: 1, choose: i => select(i - 1) }}
        benchmarkLabel="沪深 300" multiYear />
      <p>共 {p.months.length} 次月末选股，{stale.length} 次使用超过 18 个月的名单。
        最大行业月均席位，主组 {avg('DUAL')}，原组 {avg('BALANCED')}。</p>
    </section>
    <section className="lh-panel lh-month-detail">
      <header><h4>单月{comparison} / 百分点</h4>
        <select aria-label="查看选股月份" value={index} onChange={e => select(Number(e.target.value))}>
          {p.months.map((v, i) => <option key={v.day} value={i}>{v.end} {v.complete ? '' : '· 未满月'}</option>)}
        </select>
      </header>
      <ParticipationRibbon bars={bars} label="按月份对照盈利组合" selected={index} choose={select} />
      <div className="eb-caption">
        <strong>{m.start} 至 {m.end}</strong>
        <span>{m.complete ? '完整月' : '未满月 · 仅计全期'}　{comparison} <b className={tone(bars[index].value)}>
          {signed(bars[index].value)} 点</b></span>
      </div>
      <div className="eb-months">{rules.map(k =>
        <button type="button" key={k} aria-pressed={rule === k} onClick={() => choose(k)}>
          {names[k]} <b className={tone(m.nets[k])}>{pct(m.nets[k])}</b>
        </button>)}</div>
    </section>
    <Targets m={m} />
    <Source m={m} />
  </div>;
}
