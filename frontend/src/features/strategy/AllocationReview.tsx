import { useState } from 'react';
import { namedRationale } from './ClassicStrategies';
import { amount, pct } from './deskPerformance';
import type { PaperPoint } from './PaperLab';
import './AllocationReview.css';

export const choices = { HOLD:'维持原仓', PARTIAL:'部分调仓', FULL:'目标调仓' } as const;
export type OptionKey = keyof typeof choices;
export interface TradeOption {
  key:OptionKey; shares:Record<string,number>; weights:Record<string,number>; limits:Record<string,string>;
  gross:number|null; commission:number; stampTax:number; slippage:number; cost:number; net:number|null;
  annualVol:number|null; riskPenalty:number|null; cash:number; blocked:string|null;
}
export interface AllocationSource {
  alternatives?: TradeOption[]; positions?:Record<string,{shares:number; weight:number; sellable:number}>;
  signalAt?:string|null; featureDay?:string;
  previous?:{at:string;signalAt:string|null;equity:number;cash:number;option:OptionKey|null}|null;
}
interface Result { target?:number; filled?:number; fee?:number; reason?:string; riskReason?:string; lastAt?:string }
export interface DecisionTracking {
  through:string; status?:string; ai:Record<string,Result>; rule:Record<string,Result>;
}
export interface RuleDecision {option:OptionKey; targetShares:Record<string,number>; optionEconomics:{net:number|null}}
const moment = (at?:string|null) => at?.slice(5,16).replace('T',' ') ?? '—';
const allocation = (w:number|undefined) => w == null ? '—' : (100*w).toFixed(1)+'%';
function progress(planned:number|undefined, actual:number, result?:Result) {
  if (planned == null) return '未批准新委托';
  const delta = planned - actual, filledShares = result?.filled ?? 0;
  if (!delta && !filledShares) return actual ? '维持原仓' : '继续观察';
  if (delta === filledShares) return '已达目标';
  return filledShares ? '部分成交' : '尚未成交';
}
function filled(q?:number) {
  return q ? (q>0?'买 ':'卖 ')+Math.abs(q)+' 股' : '无成交';
}

export function AllocationReview({point,name}:{point:PaperPoint;name:(c:string)=>string}) {
  const [search,setSearch] = useState('');
  const selection = point.selection;
  const ai = selection?.ai;
  if (!selection || !ai?.evidence.alternatives) {
    return null;
  }
  const data = ai.evidence;
  const options = data.alternatives ?? [];
  const chosen = options.find(o=>o.key===ai.option);
  const previous = data.previous;
  const tracked = point.allocationReplay;
  const rule = point.ruleDecision;
  const codes = [...new Set([...Object.keys(data.positions ?? {}),...Object.keys(ai.ceilings),
    ...Object.keys(data.candidates),...selection.base])].filter(c=>name(c).includes(search.trim()) || c.includes(search.trim()));
  return <section className="allocation-review" aria-label="仓位决策复盘">
    <header><div><small>{moment(point.at)} · 仓位评估</small><h4>{ai.stance==='UNAVAILABLE'?'本轮未批准新方案':chosen?choices[chosen.key]:'等待决策'}</h4></div>
      <div className="allocation-clock"><span>{data.signalAt===point.at?'本次形成信号':data.signalAt?'沿用日线信号':'等待有效信号'}</span>
        <small>日线截至 {data.featureDay ?? '—'}　签发 {moment(data.signalAt)}</small></div></header>
    <p className="allocation-reason"><strong>{ai.model ?? '仓位审核'}</strong> {namedRationale(ai.reason,name)}</p>
    {ai.modelReason && ai.modelReason!==ai.reason && <p className="allocation-change">模型提议依据　{namedRationale(ai.modelReason,name)}</p>}
    {previous && <p className="allocation-change">相比 {moment(previous.at)}　{data.signalAt===previous.signalAt?'信号批次相同':'信号批次已更新'}　
      现金变化 {amount(data.cash-previous.cash,true)} 元　权益变化 {amount(data.equity-previous.equity,true)} 元</p>}
    <div className="allocation-options">{options.map(o=><div className="allocation-option" key={o.key} data-chosen={selection.option===o.key} data-blocked={Boolean(o.blocked)}>
      <header><b>{choices[o.key]}</b><small>{o.blocked?'受限':selection.option===o.key?'已批准':'可选'}</small></header>
      <small>预计净增益（元）</small><strong>{amount(o.net,true)}</strong>
      <span>交易成本 {amount(o.cost)} 元　·　年化波动 {allocation(o.annualVol ?? undefined)}</span>
      <details><summary>成本与风险明细</summary><dl>{[
        ['成本前增益',amount(o.gross,true)],['佣金',amount(o.commission)],['印花税',amount(o.stampTax)],['滑点',amount(o.slippage)],
        ['增量风险代价',amount(o.riskPenalty,true)],['预计剩余现金',amount(o.cash)],
      ].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v} 元</dd></div>)}</dl>
      {o.blocked && <p>{o.blocked}</p>}{Object.entries(o.limits).map(([c,reason])=><p key={c}>{name(c)} · {reason}</p>)}</details>
    </div>)}</div>
    <small className="allocation-caption">增益以维持原仓为基准，比较至原信号到期。每条买卖按一笔估费，分次成交可能多次触发最低佣金。</small>
    <div className="allocation-table-head"><h5>逐股执行</h5><small>追踪至 {moment(tracked?.through)}　{tracked?.status}</small>
      <input aria-label="筛选决策股票" placeholder="筛选股票" value={search} onChange={e=>setSearch(e.target.value)}/></div>
    {rule && <p className="allocation-control">同刻规则对照　<b>{choices[rule.option]}</b>　预计净增益 {amount(rule.optionEconomics.net,true)} 元</p>}
    <div className="allocation-rows"><table><thead><tr>{['股票','原仓位','AI 提议','批准股数','实际净成交','规则目标 / 净成交','执行依据'].map(v=><th key={v}>{v}</th>)}</tr></thead>
      <tbody>{codes.map(c=>{
        const pos = data.positions?.[c], target = selection.targetShares?.[c] ?? 0;
        const leg = tracked?.ai[c];
        const initialLeg = point.rebalance?.at===point.at ? point.rebalance.legs[c] : undefined;
        const approved = initialLeg?.target ?? (selection.targetShares ? target : undefined);
        const effective = leg?.target ?? approved;
        const reason = leg?.riskReason ?? chosen?.limits[c] ?? leg?.reason ?? (selection.skipped?ai.reason:
          !data.candidates[c]?'未进入本批信号':ai.ceilings[c]==null?'本次未纳入规则目标':
          target===(pos?.shares ?? 0)?'维持当前股数':'等待执行记录');
        return <tr key={c}><th>{name(c)}</th><td>{allocation(pos?.weight ?? 0)}<small>{pos?.shares ?? 0} 股</small></td>
          <td>{chosen?allocation(chosen.weights[c] ?? 0):'—'}</td><td>{approved ?? '—'}{effective!==approved && <small>后续目标 {effective} 股</small>}</td>
          <td>{tracked?filled(leg?.filled):'待记录'}{tracked && <small>{progress(effective,pos?.shares ?? 0,leg)}</small>}{leg?.fee!=null && <small>费用 {amount(leg.fee)} 元</small>}</td>
          <td>{rule?(rule.targetShares[c] ?? 0)+' 股 / '+filled(tracked?.rule[c]?.filled):'—'}</td>
          <td>{reason}{leg?.lastAt && <small>{moment(leg.lastAt)}</small>}</td></tr>;
      })}</tbody></table>{!codes.length && <p>没有匹配的股票。</p>}</div>
  </section>;
}
