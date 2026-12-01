import { AssetPricingDesk } from './AssetPricingDesk';
import { useMemo, useState, type ReactNode } from 'react';
import { FactorGuide } from './FactorGuide';
import { FactorStudy } from './PaperResearchEvidence';
import { useArchive, type Asset, type FrozenFactor } from './PaperArchive';
import { factorDirectory } from './factorDirectory';
import type { QuantDataset, FactorDiagnosticReport, ResearchFactorDefinition } from './quantTypes';
import type { PaperVersion } from './PaperLab';
import { FinancialResearch, initialPanelQuery, type ResearchQuery } from './FinancialResearch';
import './FactorWorkbench.css';

const historyFields:Partial<Record<string, ResearchQuery['feature']>> = {
  MOMENTUM_20D:'relative_momentum_20', MOMENTUM_60D:'momentum_60',
};

interface Props {
  navigation?:ReactNode;
  definitions:ResearchFactorDefinition[];
  versions:PaperVersion[];
  datasets:QuantDataset[];
  dataset?:QuantDataset;
  chooseDataset:(id:number)=>void;
  available?:Set<string>;
  reports:FactorDiagnosticReport[];
  definitionsError?:string;
  reloadDefinitions?:()=>void;
  versionsError?:string;
  retryVersions?:()=>void;
  readingReports?:boolean;
  reportError:string;
  retryReports:()=>void;
  onAnalyze:(code:string)=>Promise<boolean> | void;
  busy?:string;
  selected?:string;
  select:(key:string)=>void;
  from?:number;
  leaveScope:()=>void;
  onVersion:(id:number)=>void;
  onReturn:()=>void;
  onUse:(asset:string,name:string)=>void;
  onDiscover:()=>void;
  onCompare:(version:PaperVersion,question:string)=>void;
  draft?:{id:number;factor:{code:string}};
  dailyLinks:(code:string)=>{name:string;experiments:{id:number;open:()=>void}[]}[];
  toast:(message:string,type?:'success'|'error'|'info')=>void;
}

function universeLabel(dataset:QuantDataset) {
  if (!dataset.qualitySummary) {
    return '';
  }
  try {
    const count = JSON.parse(dataset.qualitySummary).instrumentCount;
    return Number.isInteger(count) && count > 0 ? '股票池 '+count+' 只' : '';
  } catch {
    return '';
  }
}

function FrozenEvidence({asset,onUse,onVersion}:{asset:Asset;onUse:Props['onUse'];onVersion:Props['onVersion']}) {
  const detail=useArchive<FrozenFactor>('/factors/'+asset.id);
  const f=detail.data;
  const [index,setIndex]=useState(0);
  if (detail.error) {
    return <button onClick={detail.reload}>读取失败 · 重试</button>;
  }
  if (!f || f.id!==asset.id) {
    return <p role="status">正在读取冻结版本…</p>;
  }
  const study=f.studies[index];
  const poolNames:Record<string,string>={DISCOVERY:'股票发现候选池',WATCHLIST:'自选股'};
  const decisions:Record<string,string>={FREEZE:'冻结候选',REVISE:'修订候选',STOP:'结束研究'};
  return <><p className="factor-meaning">{f.description}</p>
    {study && <section><label>开发检验 <select value={index} onChange={e=>setIndex(Number(e.target.value))}>
      {f.studies.map((s,i)=><option value={i} key={s.job+'-'+s.candidate}>{s.strategy} · 任务 #{s.job} / 候选 {s.candidate}</option>)}
    </select></label><p>信息截至 {study.knowledgeThrough?.slice(0,16).replace('T',' ') ?? '未记录'}</p>
      <div className="factor-study-context"><span>{study.pool ? poolNames[study.pool] ?? study.pool : '未记录股票池'}{study.poolSize ? ' · '+study.poolSize+' 只' : ''}</span>
        <span>行情 {study.dataFrom?.slice(0,10) ?? '起点未记录'} — {study.dataThrough?.slice(0,10) ?? '终点未记录'}</span>
        {study.decision && <span>{decisions[study.decision] ?? study.decision}</span>}</div>
      <FactorStudy key={study.job+'-'+study.candidate} name={f.name} {...study.report}
        lessonPath={h=>'/api/factor-research/frozen/'+f.id+'/lesson?job='+study.job+'&candidate='+study.candidate+'&horizon='+encodeURIComponent(h)}/>
    </section>}
    <details className="factor-fold"><summary>因子实现源码与引用记录</summary><pre>{f.source}</pre>
      {f.references.map(r=><p key={r.job+'-'+r.candidate}>{r.strategy} · 任务 #{r.job} / 候选 {r.candidate}</p>)}</details>
    <div className="factor-actions">{(asset.versions ?? []).map(id=><button key={id} onClick={()=>onVersion(id)}>{asset.referenced?.includes(id) ? '代码引用' : '开发检验'} · 实验 #{id} ↗</button>)}
      <button disabled={!f.studies.some(s=>s.knowledgeThrough)} onClick={()=>onUse(f.id,f.name)}>引用此版本创建实验</button></div></>;
}

export function FactorWorkbench(p:Props) {
  const assets=useArchive<Asset[]>('/factors',true);
  const [query,setQuery]=useState('');
  const [all,setAll]=useState(false);
  const [pricing,showPricing]=useState(() => new URLSearchParams(window.location.search).get('factorStudy') === 'pricing');
  const [historical,setHistorical]=useState(pricing);
  const [historyQuery,setHistoryQuery]=useState(() => ({...initialPanelQuery(), universe:'VALUATION'}));
  const [kind,setKind]=useState('');
  const rows=useMemo(()=>factorDirectory(p.definitions,p.versions,assets.data ?? [],p.reports),[p.definitions,p.versions,assets.data,p.reports]);
  const dailyUses=useMemo(()=>new Map(p.definitions.map(d=>[d.identity.code,p.dailyLinks(d.identity.code)])),[p.definitions,p.dailyLinks]);
  function status(r:typeof rows[number]) {
    if (r.definition && !r.report && (p.reportError || p.readingReports)) {
      return p.readingReports ? '读取检验中' : '检验记录待确认';
    }
    return r.status;
  }
  const term=query.trim().toLowerCase();
  const scoped=rows.filter(r=>!p.from || r.versionIds.includes(p.from));
  const searched=scoped.filter(r=>(!kind || (kind==='daily' ? r.definition : kind==='asset' ? r.asset : r.experiment))
    && [r.name,r.context,r.period,r.definition?.identity.code].some(s=>s?.toLowerCase().includes(term)));
  const missingSelection=!!p.selected && !rows.some(r=>r.key===p.selected) && !term && !kind;
  const current=missingSelection ? undefined : searched.find(r=>r.key===p.selected) ?? searched[0];
  const historyField = current?.definition && historyFields[current.definition.identity.code];
  const compact=!all && !term && !kind && !p.from;
  const visible=compact ? searched.filter((r,i)=>i<6 || r.key===current?.key) : searched;
  const links=current?.definition ? dailyUses.get(current.definition.identity.code) ?? [] : [];
  return <section className="factor-workbench" aria-label="因子研究">
    <header className="factor-page-title"><div><h4>因子研究</h4><p>按实验查信号，按持有期查看分组收益。</p>{p.navigation}</div>
      <div className="factor-actions">
        <button aria-pressed={historical} onClick={()=>setHistorical(!historical)}>{historical ? '返回因子目录' : '历史因子研究'}</button>
        <button className="quant-action" onClick={p.onDiscover}>AI 寻找盘中因子</button>
      </div></header>
    {historical ? <><nav className="factor-tabs" aria-label="历史研究类型"><button aria-pressed={!pricing} onClick={()=>showPricing(false)}>因子检验</button><button aria-pressed={pricing} onClick={()=>showPricing(true)}>定价因子收益</button></nav>
      {pricing ? <AssetPricingDesk {...historyQuery}/> : <FinancialResearch factorView query={historyQuery} apply={setHistoryQuery}/>}</> : <>
    {p.from && <div className="factor-origin"><button onClick={p.onReturn}>← 返回实验 #{p.from}</button>
      <span>本实验的因子与选股信号</span><button onClick={p.leaveScope}>浏览全部因子</button></div>}
    <div className="factor-layout"><section className="factor-directory" aria-label="因子目录">
      <header><h5>{p.from ? '实验内因子' : '研究目录'}</h5><small>{scoped.length} 条</small></header>
      <div className="factor-search"><input type="search" aria-label="搜索因子" placeholder="搜索名称、代码或实验" value={query} onChange={e=>setQuery(e.target.value)}/>
        <select aria-label="因子来源" value={kind} onChange={e=>setKind(e.target.value)}><option value="">全部来源</option><option value="daily">日频定义</option><option value="asset">冻结因子</option><option value="signal">实验内信号</option></select></div>
      {!p.from && <div className="factor-tabs"><button aria-pressed={!all} onClick={()=>setAll(false)}>研究动态</button><button aria-pressed={all} onClick={()=>setAll(true)}>全部因子</button></div>}
      <nav aria-label="可研究因子" tabIndex={0}>{visible.map(r=><button key={r.key} aria-pressed={current?.key===r.key} onClick={()=>p.select(r.key)}>
        <span><strong>{r.name}</strong><small>{r.period} · {r.context}
          {r.definition && dailyUses.get(r.definition.identity.code)?.length ? ' · '+dailyUses.get(r.definition.identity.code)![0].name : ''}
          {r.asset && r.versionIds.length>0 ? ' · 实验 '+r.versionIds.map(id=>'#'+id).join('、') : ''}</small></span><em>{status(r)}</em></button>)}</nav>
      {!visible.length && <p>没有匹配的因子记录。</p>}
      {compact && visible.length<searched.length && <button className="factor-more" onClick={()=>setAll(true)}>查看全部 {searched.length} 条 →</button>}
      {p.definitionsError && <button className="factor-more" onClick={p.reloadDefinitions}>日频定义读取失败 · 重试</button>}
      {p.versionsError && <button className="factor-more" onClick={p.retryVersions}>实验版本读取失败 · 重试</button>}
      {assets.error && <button className="factor-more" onClick={assets.reload}>冻结因子读取失败 · 重试</button>}
    </section>
    {missingSelection && <section className="factor-detail"><h4>正在查找所选因子版本</h4>
      <p>如果目录中没有这个版本，可从全部记录中重新选择。</p><button className="quant-record-link" onClick={()=>{p.select('');setAll(true);}}>打开全部记录</button></section>}
    {current && <article className="factor-detail" key={current.key} aria-label="因子详情">
      <header className="factor-detail-title"><div><small>{current.period}　/　{current.definition ? current.context : current.asset ? '冻结版本 v'+current.asset.version : '实验 #'+current.experiment?.id}</small>
        <h4>{current.name}</h4></div><span>{status(current)}</span></header>
      {current.definition && <>
        {historyField && <button className="quant-record-link" onClick={()=>{
          setHistoryQuery(previous=>({...previous,feature:historyField}));
          showPricing(false);
          setHistorical(true);
        }}>在历史股票池研究{current.name} ↗</button>}
        <div className="factor-sample"><label>研究样本 <select value={p.dataset?.id ?? ''} onChange={e=>p.chooseDataset(Number(e.target.value))}>
          <option value="" disabled>选择可用数据集</option>
          {p.datasets.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
          <small>{p.dataset && [p.dataset.dataKind==='REAL' ? '真实行情' : '虚拟学习样本', universeLabel(p.dataset),p.dataset.startDate,p.dataset.endDate].filter(Boolean).join(' · ')}</small></div>
        {p.reportError && <p role="alert">已保存的检验读取失败 <button onClick={p.retryReports}>重试</button></p>}
        <FactorGuide key={current.key+'/'+p.dataset?.id+'/'+p.dataset?.fingerprint} factor={current.definition} selectedDataset={p.dataset} availableFactors={p.available}
          analysis={current.report?.analysis} busy={p.busy==='factor-'+current.definition.identity.code} onAnalyze={code=>{p.select(current.key);return p.onAnalyze(code);}}
          researchDraftId={p.draft?.factor.code===current.definition.identity.code ? p.draft.id : undefined} addToast={p.toast}/>
        {links.length>0 && <section><h5>日频策略引用 · 历史记录按因子代码关联</h5>{links.map(l=><p key={l.name}>{l.name} {l.experiments.map(e=><button key={e.id} onClick={e.open}>查看实验 #{e.id}</button>)}</p>)}</section>}
      </>}
      {current.asset && <FrozenEvidence asset={current.asset} onUse={p.onUse} onVersion={p.onVersion}/>}
      {current.experiment && <><p className="factor-meaning">{current.description}</p><section className="factor-signal"><h5>计算口径</h5><strong>{current.formula}</strong></section>
        <section className="factor-no-evidence"><h5>单因子检验</h5><p>这个信号已写入冻结的策略版本。当前归档尚无这个信号单独的分组收益。</p>
          <button onClick={()=>p.onCompare(current.experiment!, '根据实验 #'+current.experiment!.id+' 的冻结定义检验「'+current.name+'」：'+current.formula+'。固定其他条件，在对照实验中只改变此信号。')}>用此信号设计对照实验</button></section>
        <div className="factor-linked"><small>使用这个信号的实验</small><button onClick={()=>p.onVersion(current.experiment!.id)}>{current.context} ↗</button></div></>}
    </article>}</div></>}
  </section>;
}
