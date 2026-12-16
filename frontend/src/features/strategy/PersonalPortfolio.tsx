import { useState } from 'react';
import { boards, cash, rate, signed, type Action, type Snapshot } from './personalResearchTypes';

type Props = { data: Snapshot; execute: Action; busy: boolean };

export function ProfileEditor({ data, execute, busy }: Props) {
  const [profile, edit] = useState(data.profile);
  const { costs } = data;
  return <form className="pr-box pr-form" onSubmit={e => {
    e.preventDefault();
    execute('SAVE', {settings: profile});
  }}>
    <h4>个人画像 V{data.revision} · 仅影响个人模拟</h4>
    <div className="pr-inputs">
      <label>虚拟本金 / 元<input required type="number" min=".01" max="100000000" step=".01" value={profile.capital || ''}
        onChange={e => edit({...profile, capital: Number(e.target.value)})} /></label>
      <label>单股目标上限 / %<input required type="number" min=".01" max="100" step=".01"
        value={Number((profile.maxWeight * 100).toFixed(2)) || ''}
        onChange={e => edit({...profile, maxWeight: Number(e.target.value) / 100})} /></label>
    </div>
    <div className="pr-line">
      <strong>交易范围</strong><span>沪深主板</span>
      {(['gem', 'star'] as const).map(key => <label key={key}><input type="checkbox" checked={profile[key]}
        onChange={e => edit({...profile, [key]: e.target.checked})} />{key === 'gem' ? '创业板' : '科创板'}</label>)}
      <small>仅在模拟中生效。本期支持沪深 A 股，未接入北交所和 ETF。</small>
    </div>
    <label><input type="checkbox" checked={profile.automatic} onChange={e => edit({...profile, automatic: e.target.checked})} />
      交易日 20 时后自动发起 Astra 个人专项研究</label>
    <p>使用本地已配置的研究模型，按最新历史截止日去重。研发可读取当前画像的开发段和前向结算摘要。关闭自动研究后，模拟与本地收盘评估继续运行。</p>
    <p>沿用模拟费率 · 佣金 万分之 {(costs.commission * 10000).toFixed(1)}，每笔最低 {costs.minimum} 元 · 卖出印花税 {rate(costs.sellTax)} · 单边滑点 {rate(costs.slippage)}。尚未核对你的券商交割单。</p>
    <div className="pr-line"><button className="pr-primary" disabled={busy || JSON.stringify(profile) === JSON.stringify(data.profile)}>
      保存个人画像</button><small>修改本金、权限或单股上限会生成新版本，已有模拟沿用原条件。仅切换自动研究时保留当前组合。</small></div>
  </form>;
}

export function PersonalPortfolio({ data, execute, busy }: Props) {
  const accounts = data.accounts.filter(a => a.profileRevision === data.revision);
  const [revision, view] = useState(data.revision);
  const current = revision === data.revision;
  const archives = data.accounts.filter(a => a.members && a.profileRevision !== data.revision);
  const master = data.accounts.find(a => a.members && a.profileRevision === revision);
  const preview = master?.preview;
  const estimate = preview && 'rows' in preview ? preview : undefined;
  const excluded = new Set(data.validation?.reports.filter(r => r.excluded).map(r => r.id));
  const choices = accounts.filter(a => a.job && !a.control && !a.costTrial && a.lifecycle === 'RUNNING');
  const [selected, set] = useState<number[]>(master?.members ?? []);
  const blocked = (id: number) => excluded.has(id) && !master?.members?.includes(id);
  const plan = master?.crossPlan;
  const targets = master?.crossTargets ?? {};
  const codes = [...new Set([...Object.keys(targets), ...Object.keys(master?.positions ?? {})])].sort();
  const exposure = Object.values(targets).reduce((sum, n) => sum + n, 0);
  return <>
    <div className="pr-grid">
      <div className="pr-box">
        {!!archives.length && <div className="pr-line">
          <strong>查看组合</strong>
          <select aria-label="组合画像版本" value={revision} onChange={e => view(Number(e.target.value))}>
            <option value={data.revision}>当前画像 V{data.revision}</option>
            {archives.map(a => <option key={a.id} value={a.profileRevision}>
              历史画像 V{a.profileRevision} · P{a.id} · {cash(a.capital)} 元</option>)}
          </select>
        </div>}
        <h4>参与组合的个人主策略</h4>
        {current ? <>
        {choices.map(a => <label key={a.id} className="pr-choice">
          <input type="checkbox" checked={selected.includes(a.id)} disabled={blocked(a.id)}
            onChange={() => set(selected.includes(a.id) ? selected.filter(id => id !== a.id) : [...selected, a.id])} />
          <span>P{a.id} · {data.jobs.find(j => j.id === a.job)?.name ?? '研究 R' + a.job}</span>
          {excluded.has(a.id) && <small className="pr-caution">{blocked(a.id) ? '已淘汰，暂停新增' : '已淘汰，仍为成员'}</small>}
        </label>)}
        {!choices.length && <p>当前画像还没有可用的个人模拟主策略。</p>}
        <div className="pr-line"><button type="button" className="pr-primary" disabled={busy || !selected.length || selected.some(blocked) || selected.length > 20 ||
          selected.slice().sort((a,b) => a - b).join() === master?.members?.join()}
          onClick={() => execute('BLEND', {accountIds: selected})}>{master ? '更新组合成员' : '建立模拟组合'}</button>
          {selected.length > 0 && <span>每组预算 {rate(1 / selected.length)}</span>}</div>
        {selected.length > 20 && <p role="alert">组合最多选择 20 个成员。</p>}
        <p>同一笔本金等额分配，重复标的合并，空仓份额留作现金。更换成员从下次决策生效，已冻结计划和持仓不变。</p>
        </> : <p>历史画像仅供查看。原模拟继续使用冻结时的资金和权限，成员为 {master?.members?.map(id => 'P' + id).join('、')}。</p>}
      </div>
      <div className="pr-box">
        <h4>统一模拟组合 {master && 'P' + master.id} · V{revision} · {boards(master?.settings ?? data.profile)}</h4>
        {master ? <>
          <div className="pr-line"><strong>{master.status}</strong>
            <span>{master.last ? master.last.slice(0,16).replace('T',' ') + ' 估值' : '尚无成交估值'}</span>
            <span>沪深 300 {master.crossBenchmark ? signed(master.crossBenchmark / master.capital - 1) : '等待基准'}</span>
          </div>
          <div className="pr-metrics">
            <div>初始本金 / 元<b>{cash(master.capital)}</b></div>
            <div>账户权益 / 元<b>{cash(master.equity)}</b></div>
            <div>现金 / 元<b>{cash(master.cash)}</b></div>
            <div>累计成交 / 笔<b>{master.fills}</b></div>
            <div>累计税费 / 元<b>{cash(master.fees)}</b></div>
          </div>
          {!!master.stale?.length && <p role="alert">沿用此前估值 · {master.stale.join('、')}</p>}
          {plan && <div className="pr-line"><strong>{plan.day} 开盘目标 · {rate(exposure)}</strong>
            <span>{plan.asOf} 收盘决策 · {plan.frozen.slice(11,19)} 冻结</span>
            <span>{plan.consumed ? '已处理' : '等待首根五分钟行情'}</span></div>}
          {preview && 'reason' in preview && <p role="alert">暂不能试算 · {preview.reason}</p>}
          {estimate && <div className="pr-line pr-preview">
            <strong>按前收平开试算</strong>
            <span>可覆盖 {estimate.covered} / {Object.keys(targets).length} 个目标</span>
            <span>预计剩余 {cash(estimate.cash)} 元</span><span>预计税费 {cash(estimate.fees)} 元</span>
          </div>}
          <div className="pr-scroll"><table aria-label="统一模拟组合目标">
            <thead><tr><th>证券</th><th>实持 / 股</th><th>目标权重</th>
              {estimate && <><th>目标 / 元</th><th>前收 / 元</th><th>买一手 / 元</th><th>试算持股 / 股</th></>}
              <th>预算来源</th></tr></thead>
            <tbody>{codes.map(c => {
              const row = estimate?.rows[c];
              return <tr key={c}><th>{data.stockNames[c]} {c}</th>
                <td>{master.positions[c] ?? 0}</td><td>{rate(targets[c] ?? 0)}</td>
                {row && <><td>{cash(row.budget)}</td><td>{cash(row.price)}</td><td>{cash(row.oneLot)}</td>
                  <td>{row.shares}{row.reason && <small className="pr-reason">{row.reason}</small>}</td></>}
                <td>{plan?.members?.filter(m => m.weights[c]).map(m => 'P' + m.id).join('、') || '无新增目标'}</td>
              </tr>;
            })}</tbody>
          </table></div>
          {estimate && <p>按决策日未复权收盘价试算，假设次日平开且可充分成交，含滑点和税费。整手分配可能使个股偏离目标金额，试算不记入账本。</p>}
          <p>实际模拟按开盘估值换算整手。余额、可售数量和首根五分钟成交量均可能影响成交。</p>
        </> : <p>勾选参与策略后可用当前画像的本金建立一个独立模拟组合。不同策略的验证账户不会合并转入资金。</p>}
      </div>
    </div>
    {master && <div className="pr-box"><h4>组合账本 · 最近 40 个估值时点</h4>
      {master.points?.length ? <div className="pr-scroll"><table aria-label="组合估值与成交">
        <thead><tr><th>估值时点</th><th>权益 / 元</th><th>现金 / 元</th><th>成交与未完成原因</th></tr></thead>
        <tbody>{master.points.map(p => <tr key={p.at}><th>{p.at.slice(0,16).replace('T',' ')}</th>
          <td>{p.stale?.length || p.unresolvedActions?.length ? '估值或权益待核实' : cash(p.equity)}</td>
          <td>{cash(p.cash)}</td><td>{p.events.length ? p.events.map((e,i) => <div key={i}>
            {e.code} {e.side === 'BUY' ? '买入' : e.side === 'SELL' ? '卖出' : ''} {e.action}
            {e.quantity ? ` ${e.quantity} 股 × ${e.price} 元 · 税费 ${e.fee} 元` : ' ' + (e.reason ?? '')}
          </div>) : '无委托'}</td></tr>)}</tbody>
      </table></div> : <p>等待首次开盘撮合或收盘估值，不计入开户前的交易。</p>}
    </div>}
  </>;
}
