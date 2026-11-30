import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { AccountPortfolioRisk } from './AccountPortfolioRisk';
import type { PaperVersion } from './PaperLab';

interface Snapshot { day:string; days:string[]; stockNames?:Record<string,string> }

export function PortfolioRiskDesk({ accounts, preferred, loading, error, open }: {
  accounts:PaperVersion[]; preferred?:number; loading:boolean; error:string; open:(id:number,day?:string)=>void;
}) {
  const [chosen,setChosen]=useState(preferred);
  const [day,setDay]=useState('');
  const account=accounts.find(a=>a.id===chosen) ?? accounts.find(a=>Object.keys(a.book?.positions??{}).length) ?? accounts[0];
  const id=account?.id, tick=account?.book?.last;
  const [snapshot,setSnapshot]=useState<{id:number;value:Snapshot}>();
  useEffect(()=>{
    if (!id) {
      return;
    }
    const controller=new AbortController();
    api<Snapshot>('/api/quant/paper/versions/'+id,{signal:controller.signal}).then(value=>{
      if (!controller.signal.aborted) {
        setSnapshot({id,value});
      }
    }).catch(()=>{ /* The risk report also supplies the latest valuation and stock names. */ });
    return ()=>controller.abort();
  },[id,tick]);
  if (!account) {
    return <p role="status">{error || (loading?'正在读取模拟账户…':'当前没有已启动的模拟账户。')}</p>;
  }
  const data=snapshot?.id===account.id?snapshot?.value:undefined;
  const dates=data?.days ?? [], selected=day || data?.day || tick?.slice(0,10) || '';
  return <section className="qt-terminal"><header className="qt-controls"><h4>账户持仓风险</h4><label>模拟账户　<select aria-label="风险分析账户" value={account.id} onChange={e=>{setChosen(Number(e.target.value));setDay('');}}>
    {accounts.map(a=><option key={a.id} value={a.id}>#{a.id} · {a.spec.rule.name}</option>)}</select></label>
    <button onClick={()=>open(account.id,selected)}>查看该日执行 ↗</button></header>
    <AccountPortfolioRisk key={account.id} terminal version={account.id} day={selected} days={dates} tick={tick}
      onDay={setDay} name={c=>data?.stockNames?.[c] || '名称待补'} recipe={account.spec.rule.kind==='python'?account.spec.rule.recipe:undefined} openDay={d=>open(account.id,d)}/>
  </section>;
}
