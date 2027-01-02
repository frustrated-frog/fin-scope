import { useState, type ReactNode } from 'react';
import type { AlphaAccount } from './alphaCatalog';
import { AccountTrend } from './AccountTrend';
import { amount, pct } from './deskPerformance';
import { useAccountMonitors } from './accountMonitors';
import { lifecycleLabel, type PaperVersion } from './PaperLab';
import { paperTierLabels, paperTierNote } from './paperTier';
import './PaperOperationsCommand.css';

const accountGroups = ['全部账户', ...Object.values(paperTierLabels), '研究模拟', 'AI 管理', '固定规则'];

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

export function ExecutionWorkbench({ accounts, selected, loading, error, onSelect, retry, research = [], alphaId, selectAlpha, children }: {
  children?: (regular: PaperVersion[], alpha: AlphaAccount[], scoped: boolean) => ReactNode;
  research?: AlphaAccount[]; alphaId?: string; selectAlpha?: (id:string, day?:string)=>void;
  accounts: PaperVersion[]; selected?: number; loading: boolean; error: string;
  onSelect: (id: number, day?: string) => void; retry: () => void;
}) {
  const snapshots = useAccountMonitors(accounts);
  const [filter, setFilter] = useState('全部');
  const [chosenGroup, setGroup] = useState<string>();
  const selectedTier = accounts.find(v => v.id === selected)?.paperTier;
  const group = chosenGroup ?? (selectedTier ? paperTierLabels[selectedTier] : '全部账户');
  const [search, setSearch] = useState('');
  const normalize = (value: string) => value.trim().toLowerCase().replace(/^研究\s*#?\s*(\d+)$/, '研究 #$1');
  const query = normalize(search);
  function visibleRegular(g: string, keyword = query) {
    const rows = accounts.filter(v => {
      const label = v.paperTier ? paperTierLabels[v.paperTier] : '';
      const info = label ? ' 研究 #' + v.researchJob + ' ' + label + (v.isControl ? ' 对照' : ' 主策略') : '';
      if (!('#' + v.id + ' ' + v.spec.rule.name + info).toLowerCase().includes(keyword)) {
        return false;
      }
      const managed = v.spec.rule.kind === 'python' && !v.spec.rule.studyMode && v.spec.rule.recipe?.family.startsWith('AI_');
      return g === '全部账户' || g === label || (g === 'AI 管理' && managed) || (g === '固定规则' && !managed);
    });
    if (g === paperTierLabels.CORE || g === paperTierLabels.EXPLORATORY) {
      rows.sort((a, b) => (b.researchJob ?? 0) - (a.researchJob ?? 0) || Number(a.isControl) - Number(b.isControl));
    }
    return rows;
  }
  function visibleResearch(g: string, keyword = query) {
    return research.filter(v => (v.id + ' ' + v.title).toLowerCase().includes(keyword)
      && (g === '全部账户' || g === '研究模拟' || g === v.management));
  }
  function chooseGroup(g: string, keyword = query) {
    setGroup(g);
    const eligible = visibleResearch(g, keyword), standard = visibleRegular(g, keyword);
    if (eligible.some(a=>a.id===alphaId) || standard.some(v=>v.id===selected)) {
      return;
    }
    if (eligible.length) {
      selectAlpha?.(eligible[0].id);
    } else if (standard.length) {
      onSelect((standard.find(v => !v.isControl) ?? standard[0]).id);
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
  const awaitingClose = !alpha.length && regular.length > 0 && regular.every(v =>
    v.paperTier && v.lifecycle === 'RUNNING' && v.status === '等待首次收盘决策');
  const runningRegular = accounts.filter(v => lifecycleLabel(v) === '模拟中').length;
  const runningResearch = research.filter(a => a.lifecycle === 'RUNNING' || !a.lifecycle).length;
  const totalCount = accounts.length + research.length;
  const runningCount = runningRegular + runningResearch;
  const stoppedCount = Math.max(0, totalCount - runningCount);

  let fleetPnl = 0;
  let fleetMeasured = 0;
  let fleetWins = 0;
  let fleetFlat = 0;
  let fleetLosses = 0;
  let totalFills = 0;
  let totalBlocked = 0;
  let missedAccounts = 0;
  for (const v of regular) {
    const s = snapshots[v.id];
    if (s?.pnl != null && Number.isFinite(s.pnl)) {
      fleetMeasured += 1;
      fleetPnl += s.pnl;
      if (s.pnl > 0.005) {
        fleetWins += 1;
      } else if (s.pnl < -0.005) {
        fleetLosses += 1;
      } else {
        fleetFlat += 1;
      }
    }
    if (s?.fills) {
      totalFills += s.fills;
    }
    if (s?.blocked) {
      totalBlocked += s.blocked;
    }
    if (s?.missed && s.missed > 0) {
      missedAccounts += 1;
    }
  }
  const distDenom = Math.max(1, fleetWins + fleetFlat + fleetLosses);

  return <>
    <section className="pa-fleet-kpis" aria-label="模拟账户运行总览">
      <article className="pa-kpi-card">
        <div className="pa-kpi-top">
          <span>独立模拟账户</span>
          <span className="pa-kpi-badge">FLEET</span>
        </div>
        <strong>{loading ? '—' : `${runningCount} / ${totalCount}`}<em>户</em></strong>
        <span className="pa-kpi-sub">
          运行中 {runningCount} 户{stoppedCount > 0 ? ` · 停用/风控 ${stoppedCount} 户` : ' · 全部正常运行'}
        </span>
      </article>
      <article className="pa-kpi-card" data-sign={Math.sign(fleetPnl)}>
        <div className="pa-kpi-top">
          <span>当前筛选当日盈亏</span>
          <span className="pa-kpi-badge">PNL</span>
        </div>
        <strong data-sign={Math.sign(fleetPnl)}>
          {fleetMeasured ? amount(fleetPnl, true) : '—'}
          {fleetMeasured > 0 && <em>元</em>}
        </strong>
        <div className="pa-dist-bar" aria-hidden="true">
          <span className="is-up" style={{ width: `${(fleetWins / distDenom) * 100}%` }} />
          <span className="is-flat" style={{ width: `${(fleetFlat / distDenom) * 100}%` }} />
          <span className="is-down" style={{ width: `${(fleetLosses / distDenom) * 100}%` }} />
        </div>
        <span className="pa-kpi-sub">
          {fleetMeasured ? `盈 ${fleetWins} · 平 ${fleetFlat} · 亏 ${fleetLosses}` : '等待盘中估值汇总'}
        </span>
      </article>
      <article className="pa-kpi-card">
        <div className="pa-kpi-top">
          <span>当日撮合与拦截</span>
          <span className="pa-kpi-badge">FILLS</span>
        </div>
        <strong>{totalFills}<em>笔成交</em></strong>
        <span className="pa-kpi-sub">
          未成交/拦截 {totalBlocked} 笔 · 筛选内 {alpha.length + regular.length} 户
        </span>
      </article>
      <article className={`pa-kpi-card${missedAccounts > 0 ? ' is-warn' : ''}`}>
        <div className="pa-kpi-top">
          <span>运行健康监控</span>
          <span className={`pa-kpi-badge${missedAccounts > 0 ? ' is-warn' : ''}`}>
            {missedAccounts > 0 ? 'ALERT' : 'HEALTHY'}
          </span>
        </div>
        <strong>{missedAccounts}<em>户漏跑</em></strong>
        <span className="pa-kpi-sub">
          {missedAccounts > 0 ? '请点击右侧漏跑记录核查缺口' : '最近到期交易日无漏跑告警'}
        </span>
      </article>
    </section>

    <div className="rw-desk rw-fleet">
    <section className="rw-panel rw-records rw-accounts"><header>
      <div className="pa-panel-title"><span className="pa-kicker">LIVE FLEET</span><h4>模拟账户对照</h4></div>
      <span>{alpha.length + regular.length} / {totalCount} 个独立账户 · 人民币</span></header>
      <div className="rw-tools ar-account-filters"><div className="rw-switch" role="group" aria-label="账户类型">{accountGroups.map(g=>
        <button key={g} aria-pressed={group===g} onClick={()=>chooseGroup(g)}>{g} {visibleRegular(g).length + visibleResearch(g).length}</button>)}</div>
        <input type="search" aria-label="搜索模拟账户" placeholder="策略、账户或研究 #编号" value={search} onChange={e => {
          setSearch(e.target.value);
          chooseGroup(group, normalize(e.target.value));
        }}/>
      </div>
      {error && <p role="alert">{error} <button onClick={retry}>重试</button></p>}
      <div className="rw-scroll"><table><thead><tr><th>策略 / 账户</th><th>近期权益</th><th>总资产</th><th>累计收益</th><th>股票仓位</th>
        <th>当日盈亏</th><th>成交</th><th>未成交</th><th>漏跑</th></tr></thead>
        <tbody>{alpha.map(a=>{
          const last=a.curve[a.curve.length-1], prior=a.curve[a.curve.length-2];
          const latest=a.sessions.find(s=>s.day===last?.day), exposure=a.equity>0 ? (a.equity-a.cash-(a.receivable??0))/a.equity : null;
          const dayPnl = last ? (last.net - (prior?.net ?? 0)) * a.capital : null;
          const stateLabel = ({OPENED:'已开户',RUNNING:'运行中',RISK_STOP:'风险停止',PAUSED:'已暂停',STOPPED:'已停止'} as Record<string,string>)[a.lifecycle??''] ?? a.sessions[0]?.status ?? a.state;
          const isRunning = a.lifecycle === 'RUNNING' || (!a.lifecycle && stateLabel === '运行中');
          const isStopped = a.lifecycle === 'RISK_STOP' || a.lifecycle === 'STOPPED';
          return <tr key={a.id} data-pick={alphaId===a.id?'main':undefined} onClick={()=>selectAlpha?.(a.id)}>
            <th><button aria-pressed={alphaId===a.id} title={a.title} onClick={e=>{e.stopPropagation();selectAlpha?.(a.id);}}><small className="is-ai">研究</small><span>{a.title}</span></button>
              <span className="rw-account-meta"><i className="rw-state" data-running={isRunning} data-stopped={isStopped} title={a.state}>{stateLabel}</i><small>本金 {a.capital % 10000 === 0 ? `${a.capital / 10000} 万元` : `${amount(a.capital)} 元`}</small><time>{last?.day?.slice(5) ?? a.first.slice(5) + ' 起'}</time></span></th>
            <td>{a.curve.length>=2?<AccountTrend values={a.curve.slice(-20).map(p=>({at:p.day,equity:(1+p.net)*a.capital}))}/>:<small>等待收盘</small>}</td>
            <td>{amount(a.equity)}</td><td data-sign={Math.sign(last?.net??0)}>{pct(last?.net??null)}</td>
            <td><div className="rw-exposure">{exposure == null ? '—' : (100 * exposure).toFixed(1) + '%'}
              {exposure != null && <i><b style={{width: Math.min(100, Math.max(0, exposure * 100)) + '%'}}/></i>}</div></td>
            <td data-sign={Math.sign(dayPnl ?? 0)}>{amount(dayPnl, true)}</td>
            <td>{latest?.orders.filter(o=>o.action==='成交').length??'—'}</td><td>{latest?.orders.filter(o=>o.action==='未成交').length??'—'}</td>
            <td data-alert={!!latest?.status.includes('漏跑')}>{latest ? Number(latest.status.includes('漏跑')) : '—'}</td></tr>;
        })}{regular.map(v => {
          const s = snapshots[v.id], book = v.book, exposure = stockExposure(book);
          const net = book && v.spec.capital > 0 ? book.equity / v.spec.capital - 1 : null;
          const stamp = s?.at || book?.last;
          const waiting = v.paperTier && !stamp && v.lifecycle === 'RUNNING' && v.status === '等待首次收盘决策';
          return <tr key={v.id} data-pick={selected === v.id ? 'main' : undefined} onClick={() => onSelect(v.id)}>
            <th><button aria-pressed={selected === v.id} title={v.spec.rule.name}
              aria-label={v.paperTier ? `#${v.id} ${v.spec.rule.name} · 研究 #${v.researchJob} · ${v.isControl ? '对照' : '主策略'}` : undefined}
              onClick={event => { event.stopPropagation(); onSelect(v.id); }}>
              <small>#{v.id}</small><span>{v.paperTier ? v.spec.rule.name.replace(/(?: · 对照)? · [\d,.]+[万元]$/, '') : v.spec.rule.name}</span></button>
              <span className="rw-account-meta"><i className="rw-state" data-running={lifecycleLabel(v) === '模拟中'}>{lifecycleLabel(v)}</i>
                {v.paperTier && <span data-paper-tier={v.paperTier} title={paperTierNote(v.paperTier)}>
                  {paperTierLabels[v.paperTier]} · 研究 #{v.researchJob} · {v.isControl ? '对照' : '主策略'}
                </span>}
                <small>{v.paperTier && v.spec.capital % 10000 === 0 ? '本金 ' + v.spec.capital / 10000 + ' 万元' : '本金 ' + amount(v.spec.capital) + ' 元'}</small>
                {!waiting && <time>{stamp?.slice(5,16).replace('T',' ') || v.status || '尚无执行记录'}</time>}</span></th>
            <td>{s && s.trend.length>=2?<AccountTrend values={s.trend}/>:<small>{waiting ? v.status : '观测不足'}</small>}</td>
            <td>{amount(book?.equity ?? null)}</td><td data-sign={Math.sign(net ?? 0)}>{pct(net)}</td>
            <td><div className="rw-exposure">{exposure == null ? '—' : (100 * exposure).toFixed(1) + '%'}
              {exposure != null && <i><b style={{width: Math.min(100,exposure*100) + '%'}}/></i>}</div></td>
            <td data-sign={Math.sign(s?.pnl ?? 0)}>{amount(s?.pnl ?? null, true)}</td><td title={s?.fees == null ? undefined : '当日税费 ¥' + amount(s.fees)}>{s?.fills ?? '—'}</td>
            <td data-alert={!!s?.blocked}>{s?.blocked ?? '—'}</td>
            <td data-alert={!!s?.missed} title={s?.actionMissed
              ? s.healthDay + ' 漏跑 ' + s.missed + ' 个时点，其中 ' + s.actionMissed + ' 个收到行情后等待权益核验'
              : s?.healthDay ?? '尚无到期时点'}>{s?.missed ?? '—'}
              {!!s?.actionMissed && <small className="rw-health-date">权益待核</small>}
              {s?.healthDay && s.healthDay !== s.day && <small className="rw-health-date">{s.healthDay.slice(5)}</small>}</td>
          </tr>;
        })}</tbody></table></div>
      {!alpha.length && !regular.length && <p role="status">{loading ? '正在读取模拟账户…' : '当前筛选没有账户。'}</p>}
      <footer>{hasFailed ? '部分账户日内明细读取失败，稍后自动重试。' : '盈亏和成交按行内日期统计，未提交不计入未成交。漏跑按最近到期交易日统计。'}</footer>
    </section>
    <section className="rw-panel rw-fills"><header>
      <div className="pa-panel-title"><span className="pa-kicker">LIVE TAPE</span><h4>最近执行记录</h4></div>
      <div className="rw-switch">{['全部','信号','成交','未提交','未成交','漏跑'].map(action => <button key={action} aria-pressed={filter === action}
        onClick={() => setFilter(action)}>{action}</button>)}</div></header>
      <div className="rw-tape">{events.slice(0,12).map((e,i) => <button key={[e.id,e.at,i].join('/')} onClick={() => typeof e.id==='number' ? onSelect(e.id,e.at.slice(0,10)) : selectAlpha?.(e.id,'day' in e && typeof e.day==='string' ? e.day : e.at.slice(0,10))}>
        <span><time>{e.at.slice(5,16).replace('T',' ')}</time><small>账户 {typeof e.id==='number'?'#':''}{e.id} ↗</small></span>
        <b><i data-action={e.action}>{e.action}</i>{e.side === 'BUY' ? '买入 ' : e.side === 'SELL' ? '卖出 ' : ''}{e.name}
          {e.quantity != null && ' · ' + e.quantity + ' 股'}</b><span>{e.reason}</span></button>)}</div>
      {!events.length && <p role="status">{pending ? '正在读取执行记录…' : hasFailed ? '已读取的账户中暂无匹配记录。' :
        awaitingClose && filter === '全部' ? '等待首次收盘决策。交易日 17:00 后按收盘行情计算目标，有委托时在下一交易日开盘撮合。' :
        filter === '未提交' ? '当前没有下单前拦截记录。历史未成交委托保留原分类。' :
          filter === '全部' ? '暂无执行记录。' : '暂无“' + filter + '”记录。'}</p>}
    </section>
  </div>
    {children?.(regular, alpha, group !== '全部账户' || !!query)}
  </>;
}
