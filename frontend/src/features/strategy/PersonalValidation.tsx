import { useState } from 'react';
import { ForwardDetail, ForwardPair } from './PersonalForward';
import { PersonalCosts } from './PersonalCosts';
import { cash, rate, signed, type Action, type Assessment, type Brief, type Snapshot } from './personalResearchTypes';

const topics = { LOTS: '整手预算', COST: '最低佣金', TURNOVER: '换仓频率', LOSS: '持仓亏损', DISCOVER: '自主发现' };
const labels = { COST: '成本对照', PORTFOLIO: '统一组合', WATCH: '观察中', LEADING: '两段领先', EXCLUDED: '已淘汰', INCOMPLETE: '待核实' };
const title = (row: Assessment) => row.job ? 'R' + row.job + ' · ' + row.name : '统一模拟组合';
const status = (row: Assessment) => row.excluded ? labels.EXCLUDED : labels[row.verdict];
const color = (value: number) => value === 0 ? '' : value > 0 ? 'positive' : 'negative';

export function FrozenBrief({ brief }: { brief: Brief }) {
  return <div className="pr-line">
    <strong>立项依据 · {topics[brief.topic]}</strong>
    <span>{brief.through ? '截至 ' + brief.through + ' 的前向模拟' : '暂无已结算反馈'}</span>
    <span>{brief.idea}</span>
    {brief.samples.map(s => <small key={s.id}>P{s.id} · {s.days} 日 · 未持有 {s.missed} 次 · 税费 {cash(s.fees)} 元 · 换仓 {s.switchDays} 日 · 亏损 {s.lossCount} 只</small>)}
    <small>研究形成后回放既有历史，独立验证从新账户开户后开始。</small>
  </div>;
}

function Periods({ row }: { row: Assessment }) {
  const { control, blocks } = row;
  return <div className="pr-scroll"><table aria-label="前向收盘分段">
    <thead><tr><th>收盘区间</th><th>交易日</th><th>扣费收益</th>
      {control && <th>{row.costParent ? '原规则收益' : '对照收益'}</th>}<th>沪深 300</th>{control && <th>持仓差异日</th>}</tr></thead>
    <tbody>{blocks?.map(b => <tr key={b.end}>
      <th>{b.start} 至 {b.end}</th><td>{b.days}</td><td className={color(b.net)}>{signed(b.net)}</td>
      {control && <td>{signed(b.control)}</td>}<td>{signed(b.benchmark)}</td>{control && <td>{b.different}</td>}
    </tr>)}</tbody>
  </table></div>;
}

function Outcomes({ row, data }: { row: Assessment; data: Snapshot }) {
  const { main, control, benchmark } = row;
  if (!main || benchmark == null) {
    return <p>{row.reason}。暂不计收益或更新筛选结果。</p>;
  }
  return <>
    <div className="pr-metrics">
      <div>扣费盈亏 / 元<b className={color(main.pnl)}>{main.pnl > 0 ? '+' : ''}{cash(main.pnl)}</b></div>
      <div>扣费收益<b className={color(main.net)}>{signed(main.net)}</b></div>
      <div>{control ? '对照 P' + row.peer : '账户权益 / 元'}
        {control ? <b className={color(control.net)}>{signed(control.net)}</b> : <b>{cash(main.equity)}</b>}</div>
      <div>沪深 300<b className={color(benchmark)}>{signed(benchmark)}</b></div>
      <div>最大回撤<b className={color(-main.drawdown)}>{signed(-main.drawdown)}</b></div>
    </div>
    <Periods row={row} />
    <div className="pr-line pr-verdict"><strong>{status(row)}</strong><span>{row.reason}</span>
      {row.excluded && <small>自最近淘汰判定 {row.decisionDate} 起暂停新增，待两段领先后恢复。</small>}
    </div>
    <h4>成交与持仓 · P{row.id}</h4>
    <div className="pr-line"><strong>开盘目标</strong>
      <span>{main.targets} 次中有 {main.missed} 次未持有</span>
      <span>部分或未成交 {main.unfilled} 笔</span>
      <small>{main.zeroLots == null ? '早期记录未单列整手取零次数' : '整手分配为零 ' + main.zeroLots + ' 次'}</small>
    </div>
    <div className="pr-line"><strong>成交成本</strong>
      <span>税费 {cash(main.fees)} 元</span><span>触发最低佣金 {main.minimumFees} / {main.fills} 笔</span>
      {control && <small>对照税费 {cash(control.fees)} 元</small>}
    </div>
    <div className="pr-line"><strong>换手情况</strong>
      <span>双边成交 {cash(main.amount)} 元</span><span>占期初权益 {rate(main.turnover)}</span>
      <span>同日买卖 {main.switchDays} 日</span>
    </div>
    <div className="pr-line"><strong>亏损归因 · {main.lossCount} 只</strong>
      {main.losers.map(l => <span key={l.code}>{data.stockNames[l.code]} {l.code} <b className="negative">{cash(l.net)} 元</b></span>)}
      <small>按持仓市值变化和成交现金流计算，含税费，最多列出前三只。</small>
    </div>
    {(main.receivable !== 0 || main.residual !== 0) && <div className="pr-line">
      <span>应收变动 {cash(main.receivable)} 元</span><span>未归因 {cash(main.residual)} 元</span>
    </div>}
  </>;
}

export function PersonalValidation({ data, busy, execute, open, initialJob }: {
  initialJob?: number;
  data: Snapshot; busy: boolean; execute: Action; open: (job: number | null) => void;
}) {
  const validation = data.validation;
  const [chosen, select] = useState<number>();
  if (!validation) {
    return <p role="alert">未取得前向验证数据，请刷新。</p>;
  }
  const { reports, through, block, window, next } = validation;
  const row = reports.find(r => r.id === chosen) ??
    (initialJob == null ? reports[0] : reports.find(r => r.job === initialJob));
  return <section className="pr-validation" aria-label="个人策略持续验证">
    <div className="pr-grid">
      <div className="pr-box">
        <h4>前向模拟 · {through ? through + ' 收盘' : '日历待核实'}</h4>
        <div className="pr-jobs">
          {reports.map(r => <button type="button" key={r.id} aria-pressed={r.id === row?.id} onClick={() => select(r.id)}>
            <b>P{r.id}</b><span>{title(r)}<small>{r.days} 个收盘日{r.main && ' · ' + signed(r.main.net)}</small></span>
            <em className={r.excluded ? 'pr-caution' : ''}>{status(r)}</em>
          </button>)}
          {!reports.length && <p>当前画像还没有运行中的模拟账户。</p>}
        </div>
        {row?.costParent ? <>
          <h4>成本实验判定</h4>
          <p>最近 {window} 个共同收盘日分两段，每段 {block} 日。需出现略过调仓，且两段均有不同持仓，才比较扣费盈亏和最大回撤。</p>
          <p>两边独立计账。持仓和后续计划可能不同，略过次数与实际减少的成交笔数分别统计。</p>
        </> : <>
          <h4>候选筛选规则</h4>
          <p>最近 {window} 个共同收盘日分成两段，每段 {block} 日。两段均有持仓差异后，才判断主策略是否持续领先或落后。</p>
          <p>两段都亏损且同时落后对照和沪深 300 时，停止新增到组合。两段都盈利且同时领先时恢复候选。保留已有成员、持仓和冻结计划。</p>
        </>}
      </div>
      <div className="pr-box">
        {row ? <>
          <div className="pr-line"><strong>P{row.id} · {title(row)}</strong>
            <span>{row.end ? row.start + ' 至 ' + row.end : '等待结算'}</span>
            <button type="button" disabled={busy} onClick={() => open(row.job)}>{row.job ? '查看研究与复盘' : '查看组合账本'}</button>
          </div>
          {row.costParent ? <ForwardPair key={row.id} row={row} data={data} /> : <Outcomes row={row} data={data} />}
          {row.costParent && row.blocks && <Periods row={row} />}
          {[row.main, row.control].map((leg, i) => Object.entries(leg?.confirmedEmpty ?? {}).map(([key, at]) =>
            <div className="pr-line" key={i + key}><strong>权益复核 · P{i ? row.peer : row.id}</strong>
              <span>{key} · 已确认无除权事件</span><small>{at.slice(0, 19).replace('T', ' ')} 复核</small>
            </div>))}
        </> : initialJob != null ? <p>等待加载 R{initialJob} 的配对账户。</p> : <p>开启个人模拟后，收盘结果会在这里与对照和基准一起展示。</p>}
      </div>
    </div>
    {row?.experiment && <ForwardDetail key={row.id} data={data} effect={row.experiment} />}
    {row?.main?.costs && <PersonalCosts title={'前向模拟 · ' + row.days + ' 个收盘日'} names={data.stockNames}
      primary={{label: 'P' + row.id, costs: row.main.costs}}
      peer={row.control?.costs ? {label: '对照 P' + row.peer, costs: row.control.costs} : undefined} />}
    <div className="pr-box">
      <div className="pr-line"><strong>下一项研究 · {topics[next.topic]}</strong><span>{next.idea}</span>
        <small>Astra 自动研究{data.profile.automatic ? '已开启' : '已关闭'}</small></div>
      <div className="pr-line">
        <button type="button" disabled={busy} className="pr-primary" onClick={() => execute('ASTRA')}>Astra 根据反馈研发</button>
        <button type="button" disabled={busy} onClick={() => execute('LOTS')}>验证六席整手预算</button>
        <small>{next.samples.length ? '本轮参考 ' + next.samples.map(s => 'P' + s.id).join('、') + ' 的已结算摘要。' : '暂无有效的前向摘要。'}
          同画像、同类型、同历史截止日只建立一次研究，重复发起打开原档案。</small>
      </div>
    </div>
  </section>;
}
