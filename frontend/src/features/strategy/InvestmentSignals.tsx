import { useState } from 'react';
import { TerminalSeries } from './TerminalSeries';
import { namedRationale } from './ClassicStrategies';
import './InvestmentSignals.css';

interface Cohort {
  clock:string; group:number; horizon:number; delay:number; days:number; positiveDays:number;
  observations:number; eligible:number; gross:number; excess:number; blocks:number; positiveBlocks:number;
}
export interface SignalStudy {
  through?:string; rows?:Cohort[]; minDays?:number;
}
interface AlphaSignal {
  at:string; issuedAt?:string; featureDay?:string; direction:string; score:number; group:number;
  confidence:string; expectedReturn:number|null; expectedExcess:number|null; delayedExcess:number|null;
  expires:string|null; annualVol?:number|null; status?:string; sampleDays:number; blocks:number; positiveBlocks:number;
}
export interface JournalEntry {
  code:string; at:string; since:string; stage:string; shares:number; reason:string;
  signal?:AlphaSignal; price?:number; quantity?:number; fee?:number;
}
export interface RuleComparison {equity:number; fees:number; fills:number; aiEquity:number; aiFees:number; aiFills:number}
export interface SignalOutcome {
  code:string; formed:string; due:string; expected:number|null; gross:number|null; excess:number|null; matched:number; eligible:number;
}
export interface InvestmentPoint {
  actualRisk?:{annualVol?:number;unavailable?:boolean}; riskState?:{halted?:boolean;haltedAt?:string};
  ruleComparison?:RuleComparison;
}

const stages:Record<string,string> = {OBSERVE:'观察',READY:'等待入场',ENTER:'首次建仓',HOLD:'持有',ADJUST:'调整仓位',
  EXIT:'退出',REVIEW:'已清仓复盘',EXPIRED:'观察到期'};
const status:Record<string,string> = {ACTIVE:'有效',WEAKENED:'评分组回落',WATCH:'待验证',EXPIRED:'已过期'};
const groups = ['低分组','中分组','高分组'];
const horizons = [[1,0],[3,0],[5,0],[5,1],[5,3]];
const fmt = (v:number|null|undefined) => v == null ? '—' : (v>0?'+':'')+(v*100).toFixed(2)+'%';
const money = (v:number) => v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const time = (v:string|undefined) => v?.slice(5,16).replace('T',' ') ?? '—';

export function Calibration({study,expanded=false}:{study:SignalStudy;expanded?:boolean}) {
  const [clock,setClock] = useState('10:15');
  const [metric,setMetric] = useState<'excess'|'gross'>('excess');
  const [cursor,pick]=useState(0);
  const [axis,setAxis]=useState<'hold'|'delay'>('hold');
  const points=axis==='hold'?[[1,0],[3,0],[5,0]]:[[5,0],[5,1],[5,3]];
  const rows = (study.rows ?? []).filter(r=>r.clock===clock);
  const top = rows.find(r=>r.group===2 && r.horizon===3 && r.delay===0);
  return <section className="alpha-panel" aria-label="历史信号校准">
    <header><div><h4>历史信号校准</h4><small>数据截至 {study.through?.slice(0,10) ?? '待核验'}</small></div>
      <label>观察时点<select value={clock} onChange={e=>setClock(e.target.value)}><option>09:35</option><option>10:15</option><option>14:45</option></select></label>
      <label>收益口径<select value={metric} onChange={e=>setMetric(e.target.value as typeof metric)}>
        <option value="excess">相对股票池</option><option value="gross">成本前收益</option></select></label>
    </header>
    {rows.length ? <>
      {expanded && <><div className="ds-controls"><label>曲线横轴<select value={axis} onChange={e=>setAxis(e.target.value as typeof axis)}>
        <option value="hold">持有期限</option><option value="delay">延迟入场</option></select></label></div>
        <TerminalSeries title={axis==='hold'?'分组收益随持有期限变化':'同一评分延迟入场后的剩余收益'} labels={points.map(([h,d])=>axis==='hold'?h+' 个交易日':'延迟 '+d+' 日')}
          selected={cursor} onPick={pick} format={fmt} baseline={0} lines={[2,1,0].map((g,i)=>({name:groups[g],color:['#69cfe4','#c3a468','#a49dd6'][i],
          values:points.map(([h,d])=>rows.find(r=>r.group===g&&r.horizon===h&&r.delay===d)?.[metric]??null)}))}/></>}
      <table className="alpha-matrix"><caption>按信号强弱分组的历史平均收益</caption><thead>
        <tr><th>评分</th><th>1 日</th><th>3 日</th><th>5 日</th><th>迟 1 日入场¹</th><th>迟 3 日入场¹</th></tr>
      </thead><tbody>{[2,1,0].map(g=><tr key={g}><th>{groups[g]}</th>{horizons.map(([h,d])=>{
        const row = rows.find(r=>r.group===g && r.horizon===h && r.delay===d);
        return <td key={h+'-'+d} data-tone={row ? (row[metric]>=0?'up':'down') : undefined}
          title={row ? row.days+' 个形成日，'+row.observations+' 次可核验股票观察' : '缺少匹配样本'}>{fmt(row?.[metric])}</td>;
      })}</tr>)}</tbody></table>
      {top && <div className="alpha-sample"><strong>高分组 · 3 日</strong><span>{top.days} 个形成日</span>
        <span>可核验观察 {top.observations} / {top.eligible}</span><span>不重叠区间跑赢 {top.positiveBlocks} / {top.blocks}</span></div>}
      <details><summary>样本与计算口径</summary>
        <p>在当时已公布的股票池内按得分分三组，以信号后下一根五分钟线开盘价为参考。¹ 延迟入场沿用原评分，统一在第 5 个交易日同一时点结束。各形成日等权，基准取该日可核验股票等权收益。</p>
        <p>缺少价格、成交量或公司行为核验的区间会被排除。覆盖不全可能影响结果。达到 {study.minDays} 个形成日才向策略提供条件均值。三日窗口存在重叠，另列互不重叠区间的跑赢次数。</p></details>
    </> : <p>该时点暂无可核验的历史分组收益。</p>}
  </section>;
}

export function Journal({entries,outcomes,name,expanded=false}:{expanded?:boolean;entries:JournalEntry[];outcomes:SignalOutcome[];name:(code:string)=>string}) {
  const [selected,setSelected] = useState('');
  const [stage,setStage]=useState('');
  const allCodes=[...new Set(entries.map(r=>r.code))];
  const codes=allCodes.filter(c=>!stage||entries.find(e=>e.code===c)?.stage===stage);
  const code = codes.includes(selected) ? selected : codes[0];
  const rows = entries.filter(r=>r.code===code);
  const latest = rows[0];
  const matured = outcomes.filter(o=>o.code===code);
  const s = latest?.signal;
  return <section className="alpha-panel" aria-label="逐股观察记录">
    <header><div><h4>逐股观察记录</h4><small>{codes.length} 只股票</small></div>
      {code && <label>查看股票<select value={code} onChange={e=>setSelected(e.target.value)}>{codes.map(c=><option key={c} value={c}>{name(c)}</option>)}</select></label>}</header>
    {expanded && <div className="ds-controls"><label>最新状态<select value={stage} onChange={e=>setStage(e.target.value)}><option value="">全部</option>{Object.entries(stages).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      {codes.map(c=><button key={c} aria-pressed={code===c} onClick={()=>setSelected(c)}>{name(c)} · {stages[entries.find(e=>e.code===c)!.stage]}</button>)}</div>}
    {latest ? <>
      <div className="alpha-state"><b>{name(code)}</b><strong>{stages[latest.stage]}</strong><span>{latest.shares} 股 · 始于 {time(latest.since)}</span></div>
      {s && <dl className="alpha-fields">
        <div><dt>因子得分</dt><dd>{s.score.toFixed(3)} · {groups[s.group]}</dd></div>
        <div><dt>方向 / 信号状态</dt><dd>{s.direction==='LONG'?'看多':'中性'} · {status[s.status ?? 'WATCH']}</dd></div>
        <div><dt>3 日条件收益 / 超额</dt><dd>{fmt(s.expectedReturn)} / {fmt(s.expectedExcess)}</dd></div>
        <div><dt>迟 1 日入场的剩余超额</dt><dd>{fmt(s.delayedExcess)}</dd></div>
        <div><dt>个股历史年化波动率</dt><dd>{s.annualVol==null?'—':(100*s.annualVol).toFixed(1)+'%'}</dd></div>
        <div><dt>证据强度</dt><dd>{s.confidence==='DESCRIPTIVE'?'历史条件均值':s.confidence==='STALE'?'日线待更新':'样本不足'} · {s.sampleDays} 日</dd></div>
        <div><dt>信号首次生成</dt><dd>{time(s.issuedAt ?? s.at)}</dd></div>
        <div><dt>本次估计到期</dt><dd>{time(s.expires ?? undefined)}</dd></div>
      </dl>}
      <ol className="alpha-timeline" aria-label="最近的股票状态变化">{rows.map((r,i)=><li key={r.at+'-'+i}>
        <time>{time(r.at)}</time><strong>{stages[r.stage]}</strong><span>{namedRationale(r.reason,name)}
          {r.quantity != null && <> · {r.quantity} 股 × ¥ {money(r.price!)} · 费用 ¥ {money(r.fee!)}</>}</span></li>)}</ol>
      {matured.length>0 && <details><summary>已到期信号 · {matured.length} 次核对</summary>
        <table><thead><tr><th>形成时点</th><th>当时预计超额</th><th>实际超额</th><th>可核验股票</th></tr></thead>
          <tbody>{matured.map(o=><tr key={o.formed}><th>{time(o.formed)}</th><td>{fmt(o.expected)}</td>
            <td>{fmt(o.excess)}</td><td>{o.matched} / {o.eligible}</td></tr>)}</tbody></table>
        <p>用预定到期时点的行情核对，包括只观察的股票。缺少对应行情、公司行为核验或可比较股票时，显示横线。</p></details>}
    </> : <p>首个盘中信号生成后，这里会记录观察理由、获准仓位与实际成交。未买入的股票也会留在记录中。</p>}
  </section>;
}

export function InvestmentSignals({study,entries,outcomes=[],point,name}:{study:SignalStudy;entries:JournalEntry[];outcomes?:SignalOutcome[];point?:InvestmentPoint;name:(code:string)=>string}) {
  const pair=point?.ruleComparison;
  return <div className="alpha-workbench">
    <Calibration study={study}/>
    <Journal entries={entries} outcomes={outcomes} name={name}/>
    {pair && <section className="alpha-panel alpha-control"><header><div><h4>AI 与纯规则对照</h4><small>同一时点 · 分账撮合 · 扣费后权益</small></div></header>
      <table><thead><tr><th>决策方式</th><th>权益（元）</th><th>累计费用（元）</th><th>成交笔数</th></tr></thead><tbody>
        <tr><th>AI 调整仓位</th><td>{money(pair.aiEquity)}</td><td>{money(pair.aiFees)}</td><td>{pair.aiFills}</td></tr>
        <tr><th>纯规则</th><td>{money(pair.equity)}</td><td>{money(pair.fees)}</td><td>{pair.fills}</td></tr></tbody></table>
      <div className="alpha-sample"><strong>权益差 ¥ {money(pair.aiEquity-pair.equity)}</strong>
        <span>实际持仓年化波动率 {point?.actualRisk?.annualVol==null?'待核验':(100*point.actualRisk.annualVol).toFixed(2)+'%'}</span>
        {point?.riskState?.halted && <b>回撤风控暂停加仓 · {time(point.riskState.haltedAt)}</b>}</div></section>}
  </div>;
}
