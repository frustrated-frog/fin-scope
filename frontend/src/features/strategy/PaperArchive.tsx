import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { type Trial } from './PaperResearchEvidence';

const root = '/api/quant/paper/versions';
export type Asset = {id:string; name:string; version:number; studies:number; uses:number; lastKnowledge?:string; rankIC?:number|null; versions?:number[]; referenced?:number[]};
type Observation = {job:number; candidate:number; dataFrom?:string; dataThrough?:string; pool?:string; poolSize?:number; knowledgeThrough?:string; strategy:string; publishedVersion?:number; decision?:string;
  report:Trial['metrics']['factors'][string]};
export type FrozenFactor = Omit<Asset,'studies'> & {source:string; description:string; studies:Observation[];
  references:{job:number; candidate:number; strategy:string}[]};
type Dataset = {code:string;name:string;status:string;bars:number;measured:number;complete:number;lastDay?:string;checked?:string;error?:string};

export function useArchive<T>(path:string | undefined, expectList=false) {
  const [data,setData] = useState<T>();
  const [error,setError] = useState('');
  const [revision,refresh] = useState(0);
  useEffect(() => {
    let active=true;
    setData(undefined);
    setError('');
    if (path) {
      api<T>(root+path).then(v => {
        if (expectList && !Array.isArray(v)) { throw new Error('档案列表格式异常'); }
        if (active) {setData(v);}
      })
        .catch(e => {if (active) {setError(e instanceof Error ? e.message : '读取失败');}});
    }
    return () => {active=false;};
  },[path,revision,expectList]);
  return {data,error,reload:() => refresh(v=>v+1)};
}

export function DatasetArchive() {
  const [open,setOpen] = useState(false);
  const {data,error,reload}=useArchive<Dataset[]>(open ? '/datasets' : undefined,true);
  const states:Record<string,string>={READY:'覆盖达标',PARTIAL:'部分覆盖',RETRY:'等待重试',SYNCING:'同步中',PENDING:'待同步'};
  return <details className="quant-readout paper-glass" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>研究行情档案</summary>
    {open && <><p>按股票维护五分钟行情。完整交易日含 48 根 K 线，缺少真实成交量时暂停该根撮合。</p>
      <button className="quant-record-link" onClick={reload}>刷新覆盖</button>
      {error && <p role="alert">{error}</p>}
      {data?.length ? <div className="paper-coverage-scroll"><table className="paper-position-table">
        <thead><tr><th>股票</th><th>状态</th><th>完整日</th><th>真实量 / 总根数</th><th>行情截至</th></tr></thead>
        <tbody>{data.map(d=><tr key={d.code}><th>{d.name}</th><td>{states[d.status] ?? d.status}</td><td>{d.complete}</td>
          <td>{d.measured} / {d.bars}</td><td>{d.lastDay ?? '—'}</td></tr>)}</tbody></table></div>
        : !error && <p>{data ? '等待股票池同步。' : '正在读取覆盖…'}</p>}</>}
  </details>;
}
