import { useState } from 'react';
import type { AlphaAccount } from './alphaCatalog';
import { AccountTrend } from './AccountTrend';
import { amount, pct } from './deskPerformance';
import { useAccountMonitors } from './accountMonitors';
import { lifecycleLabel, type PaperVersion } from './PaperLab';

export function stockExposure(book: PaperVersion['book']) {
  if (!book || !(book.equity > 0)) {
    return null;
  }
  let value = 0;
  for (const position of Object.values(book.positions)) {
    value += position.price * position.lots.reduce((sum, lot) => sum + lot[1], 0);
  }
  return value / book.equity;
}

export function ExecutionWorkbench({ accounts, selected, loading, error, onSelect, retry, research = [], alphaId, selectAlpha }: {
  research?: AlphaAccount[]; alphaId?: string; selectAlpha?: (id:string, day?:string)=>void;
  accounts: PaperVersion[]; selected?: number; loading: boolean; error: string;
  onSelect: (id: number, day?: string) => void; retry: () => void;
}) {
  const snapshots = useAccountMonitors(accounts);
  const [filter, setFilter] = useState('全部');
  const [group, setGroup] = useState('全部账户');
  const [search, setSearch] = useState('');
  const query = search.trim().toLowerCase();
  function visibleRegular(g:string) {
    return accounts.filter(v => {
      if (!('#' + v.id + ' ' + v.spec.rule.name).toLowerCase().includes(query)) {
        return false;
      }
      const managed = v.spec.rule.kind === 'python' && !v.spec.rule.studyMode && v.spec.rule.recipe?.family.startsWith('AI_');
      return g === '全部账户' || (g === 'AI 管理' && managed) || (g === '固定规则' && !managed);
    });
  }
  function visibleResearch(g:string) {
    return research.filter(v => (v.id + ' ' + v.title).toLowerCase().includes(query)
      && (g === '全部账户' || g === '研究模拟' || g === v.management));
  }
  function chooseGroup(g:string) {
    setGroup(g);
    const eligible = visibleResearch(g), standard = visibleRegular(g);
    if (eligible.some(a=>a.id===alphaId) || standard.some(v=>v.id===selected)) {
      return;
    }
    if (eligible.length) {
      selectAlpha?.(eligible[0].id);
    } else if (standard.length) {
      onSelect(standard[0].id);
    }
  }
  const regular=visibleRegular(group), alpha=visibleResearch(group);
  const alphaEvents = alpha.flatMap(a => a.sessions.slice(0,4).flatMap(s => s.status.includes('漏跑')
    ? [{id:a.id,at:s.day+'T09:40',action:'漏跑',name:a.strategy,side:'',reason:s.status,quantity:undefined as number|undefined}]
    : s.orders.map(o=>({id:a.id,at:o.action ? s.day+'T09:35' : s.frozen ?? s.day+'T09:30',action:o.action??'信号',name:o.name,
        side:o.side,reason:o.reason??o.note,quantity:o.quantity,day:s.day}))));
  const events = [...alphaEvents,...regular.flatMap(v => [...(snapshots[v.id]?.recent ?? []),...(snapshots[v.id]?.signals ?? [])].map(event => ({ ...event, id: v.id })))]
    .filter(e => filter === '全部' || e.action === filter).sort((a,b) => b.at.localeCompare(a.at));
  const hasFailed = regular.some(v => snapshots[v.id] === null);
  const pending = loading || regular.some(v => snapshots[v.id] === undefined);
  return <div className="rw-desk rw-fleet">
    <section className="rw-panel rw-records rw-accounts"><header><h4>模拟账户对照</h4><span>{alpha.length + regular.length} / {accounts.length + research.length} 个独立账户 · 人民币</span></header>
      <div className="rw-tools ar-account-filters"><div className="rw-switch" aria-label="账户类型">{['全部账户','研究模拟','AI 管理','固定规则'].map(g=>
        <button key={g} aria-pressed={group===g} onClick={()=>chooseGroup(g)}>{g} {visibleRegular(g).length + visibleResearch(g).length}</button>)}</div>
        <input type="search" aria-label="搜索模拟账户" placeholder="策略名称或账户编号" value={search} onChange={e=>setSearch(e.target.value)}/>
      </div>
      {error && <p role="alert">{error} <button onClick={retry}>重试</button></p>}
      <div className="rw-scroll"><table><thead><tr><th>策略 / 账户</th><th>近期权益</th><th>总资产</th><th>累计收益</th><th>股票仓位</th>
        <th>当日盈亏</th><th>成交</th><th>未成交</th><th>漏跑</th></tr></thead>
        <tbody>{alpha.map(a=>{
          const last=a.curve[a.curve.length-1], prior=a.curve[a.curve.length-2];
          const latest=a.sessions.find(s=>s.day===last?.day), exposure=a.equity>0 ? (a.equity-a.cash-(a.receivable??0))/a.equity : null;
          return <tr key={a.id} data-pick={alphaId===a.id?'main':undefined} onClick={()=>selectAlpha?.(a.id)}>
            <th><button aria-pressed={alphaId===a.id} onClick={e=>{e.stopPropagation();selectAlpha?.(a.id);}}><small>研究</small>{a.title}</button>
              <span className="rw-account-meta"><i className="rw-state" title={a.state}>{({OPENED:'已开户',RUNNING:'运行中',RISK_STOP:'风险停止',PAUSED:'已暂停',STOPPED:'已停止'} as Record<string,string>)[a.lifecycle??''] ?? a.sessions[0]?.status ?? a.state}</i><small>本金 {amount(a.capital)} 元</small><time>{last?.day??a.first+' 起'}</time></span></th>
            <td>{a.curve.length>=2?<AccountTrend values={a.curve.slice(-20).map(p=>({at:p.day,equity:(1+p.net)*a.capital}))}/>:<small>等待收盘</small>}</td>
            <td>{amount(a.equity)}</td><td data-sign={Math.sign(last?.net??0)}>{pct(last?.net??null)}</td>
            <td>{pct(exposure).replace('+','')}</td><td>{amount(last?(last.net-(prior?.net??0))*a.capital:null,true)}</td>
            <td>{latest?.orders.filter(o=>o.action==='成交').length??'—'}</td><td>{latest?.orders.filter(o=>o.action==='未成交').length??'—'}</td>
            <td>{latest ? Number(latest.status.includes('漏跑')) : '—'}</td></tr>;
        })}{regular.map(v => {
          const s = snapshots[v.id], book = v.book, exposure = stockExposure(book);
          const net = book && v.spec.capital > 0 ? book.equity / v.spec.capital - 1 : null;
          const stamp = s?.at || book?.last;
          return <tr key={v.id} data-pick={selected === v.id ? 'main' : undefined} onClick={() => onSelect(v.id)}>
            <th><button aria-pressed={selected === v.id} onClick={event => { event.stopPropagation(); onSelect(v.id); }}>
              <small>#{v.id}</small><span>{v.spec.rule.name}</span></button>
              <span className="rw-account-meta"><i className="rw-state" data-running={lifecycleLabel(v) === '模拟中'}>{lifecycleLabel(v)}</i>
                <small>本金 {amount(v.spec.capital)} 元</small><time>{stamp?.slice(5,16).replace('T',' ') || '尚无执行记录'}</time></span></th>
            <td>{s && s.trend.length>=2?<AccountTrend values={s.trend}/>:<small>观测不足</small>}</td>
            <td>{amount(book?.equity ?? null)}</td><td data-sign={Math.sign(net ?? 0)}>{pct(net)}</td>
            <td><div className="rw-exposure">{exposure == null ? '—' : (100 * exposure).toFixed(1) + '%'}
              {exposure != null && <i><b style={{width: Math.min(100,exposure*100) + '%'}}/></i>}</div></td>
            <td data-sign={Math.sign(s?.pnl ?? 0)}>{amount(s?.pnl ?? null, true)}</td><td title={s?.fees == null ? undefined : '当日税费 ¥' + amount(s.fees)}>{s?.fills ?? '—'}</td>
            <td data-alert={!!s?.blocked}>{s?.blocked ?? '—'}</td>
            <td data-alert={!!s?.missed} title={s?.healthDay ?? '尚无到期时点'}>{s?.missed ?? '—'}
              {s?.healthDay && s.healthDay !== s.day && <small className="rw-health-date">{s.healthDay.slice(5)}</small>}</td>
          </tr>;
        })}</tbody></table></div>
      {!alpha.length && !regular.length && <p role="status">{loading ? '正在读取模拟账户…' : '当前筛选没有账户。'}</p>}
      <footer>{hasFailed ? '部分账户日内明细读取失败，稍后自动重试。' : '盈亏和成交按行内日期统计，未提交不计入未成交。漏跑按最近到期交易日统计。'}</footer>
    </section>
    <section className="rw-panel rw-fills"><header><h4>最近执行记录</h4>
      <div className="rw-switch">{['全部','信号','成交','未提交','未成交','漏跑'].map(action => <button key={action} aria-pressed={filter === action}
        onClick={() => setFilter(action)}>{action}</button>)}</div></header>
      <div className="rw-tape">{events.slice(0,12).map((e,i) => <button key={[e.id,e.at,i].join('/')} onClick={() => typeof e.id==='number' ? onSelect(e.id,e.at.slice(0,10)) : selectAlpha?.(e.id,'day' in e && typeof e.day==='string' ? e.day : e.at.slice(0,10))}>
        <span><time>{e.at.slice(5,16).replace('T',' ')}</time><small>账户 {typeof e.id==='number'?'#':''}{e.id} ↗</small></span>
        <b><i data-action={e.action}>{e.action}</i>{e.side === 'BUY' ? '买入 ' : e.side === 'SELL' ? '卖出 ' : ''}{e.name}
          {e.quantity != null && ' · ' + e.quantity + ' 股'}</b><span>{e.reason}</span></button>)}</div>
      {!events.length && <p role="status">{pending ? '正在读取执行记录…' : hasFailed ? '已读取的账户中暂无匹配记录。' :
        filter === '未提交' ? '当前没有下单前拦截记录。历史未成交委托保留原分类。' :
          filter === '全部' ? '暂无执行记录。' : '暂无“' + filter + '”记录。'}</p>}
    </section>
  </div>;
}
