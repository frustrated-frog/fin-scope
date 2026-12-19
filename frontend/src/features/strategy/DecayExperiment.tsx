import { Signed } from './DecayBreakdown';
import { amount, parts, phaseKeys, type Blocked, type Report, type Stage } from './decayModel';
import { validTrial, type Experiment, type Lead, type TrialInterval } from './decayExperimentModel';
import './DecayExperiment.css';

const names = { development: '开发段', holdout: '原留出段' } as const;
const clock = (iso: string) => iso.slice(0, 16).replace('T', ' ');

function LeadNotes({ lead, trial, inspect }: { lead: Lead; trial?: Experiment; inspect?: (s: Stage) => void }) {
  const { before, after } = lead;
  return <details className="dx-notes">
    <summary>{trial ? `依据与反例　原版 #${trial.parent}` : '研究线索'} · 开发段前后半程
      <span>　{parts[lead.stage]}每单位资金相对表现 <Signed n={before.perUnit} /> → <Signed n={after.perUnit} /> 基点</span>
      <span>　组合日均超额变化 <Signed n={lead.excessChange} /> 基点</span></summary>
    <div className="dx-evidence">
      <p>分界收盘 {before.end}，前后参与 {before.days} / {after.days} 日。日均贡献变化 <Signed n={lead.contributionChange} /> 基点，
        单位资金相对沪深 300 的同期毛收益变化 <Signed n={lead.unitChange} /> 基点。
        {inspect && <button type="button" onClick={() => inspect(lead.stage)}>定位{parts[lead.stage]}分项</button>}</p>
      <p><b>假设</b>{lead.hypothesis}　<b>反例</b>{lead.counterexample}</p>
      {!trial && <p><b>待检验</b>{lead.change}尚未冻结单规则实验。</p>}
      {trial && <>
        <p><b>预设检验</b>{trial.criterion}{lead.falsifier}</p>
        <p>实验 {trial.fingerprint}　冻结于 {clock(trial.frozenAt)}　历史截至 {trial.through}，原留出段已使用。
          {!!trial.reranked && <>有 {trial.reranked} 日按当前数据重排会改变初筛顺序，两组均保留原名单和顺序。</>}
          {trial.verifiedAt && <>　复验于 {clock(trial.verifiedAt)}</>}</p>
        {trial.forward && !('reason' in trial.forward) && trial.forward.total && trial.forward.checks && <p>
          前向模拟 {trial.forward.base} 至 {trial.forward.end}　共同收益 {trial.forward.days} 日　
          沪深 300 <Signed n={trial.forward.total.benchmark} unit="%" />　有效判断 {trial.forward.checks.checked} 次，
          缺输入 {trial.forward.checks.missing} 次，触发 {trial.forward.checks.hits} 次　
          成交 {trial.forward.total.strategy.fills} / {trial.forward.total.control.fills} 笔（子 / 原）</p>}
        {phaseKeys.map(key => {
          const item = trial.phases?.[key];
          const gap = trial.gaps?.[key];
          if (gap?.examples.length) {
            return <p key={key}>{names[key]}缺少首根五分钟行情　{gap.examples.map(v => v.day + ' / ' + v.code).join('、')}
              {gap.openings > gap.examples.length && ' 等'}</p>;
          }
          if (!item || 'reason' in item) {
            return null;
          }
          return <p key={key}>{names[key]} {item.start} 至 {item.end}　沪深 300 <Signed n={item.benchmark} unit="%" />　
            有效判断 {item.checked} 次，缺输入 {item.missing} 次，触发 {item.hits} 次　成交 {item.strategy.fills} / {item.control.fills} 笔（子 / 原）</p>;
        })}
        {!!trial.reasons?.length && <p>模拟分组依据　{trial.reasons.join('，')}</p>}
      </>}
    </div>
  </details>;
}

function Difference({ gap, scale }: { gap: number; scale: number }) {
  const width = scale > 0 ? Math.abs(gap) * 50 / scale : 0;
  return <div className="dx-gap">
    <div className="dc-track" aria-hidden="true">
      <i className={gap > 0 ? 'dc-up' : 'dc-down'} style={{ width: width + '%', left: (gap < 0 ? 50 - width : 50) + '%' }} />
    </div>
    <strong><Signed n={gap} unit="cash" /></strong>
  </div>;
}

function ResultCells({ row, scale }: { row: TrialInterval; scale: number }) {
  const { strategy, control, test } = row;
  return <>
    <td><Signed n={strategy.net} unit="cash" /></td>
    <td><Signed n={control.net} unit="cash" /></td>
    <td>{'reason' in test ? <span className="dc-warning">{test.reason}</span> :
      <Difference gap={test.netGap} scale={scale} />}</td>
    <td>{row.hitDays}</td><td>{row.targetDays}</td><td>{row.fillDays}</td>
    <td>{amount.format(strategy.fees)} / {amount.format(control.fees)}</td>
    <td><Signed n={-strategy.drawdown} unit="%" /> / <Signed n={-control.drawdown} unit="%" /></td>
  </>;
}

function Unavailable({ reason }: Blocked) {
  return <td colSpan={8} className="dc-block">{reason}</td>;
}

function ExperimentTable({ trial }: { trial: Experiment }) {
  const { phases, forward, window } = trial;
  const live = forward && !('reason' in forward) ? forward : undefined;
  const current = live?.total;
  const scale = Math.max(0, ...[phases?.development, phases?.holdout, live].map(item =>
    item && 'test' in item && item.test && 'netGap' in item.test ? Math.abs(item.test.netGap) : 0));
  const liveRow = current && live?.checks && live.end && live.test ? {
    ...current, ...live.checks, start: live.base, end: live.end, test: live.test,
    strategy: { ...current.strategy, net: current.strategy.pnl }, control: { ...current.control, net: current.control.pnl },
  } : undefined;
  return <div className="dc-scroll">
    <table aria-label="单规则实验扣费净额对照">
      <thead><tr>
        <th>区间</th><th>子版净额/元</th><th>原版净额/元</th><th>子版减原版/元</th>
        <th>触发日</th><th>目标差异日</th><th>成交差异日</th><th>税费/元（子 / 原）</th><th>最大回撤（子 / 原）</th>
      </tr></thead>
      <tbody>
        {phaseKeys.map(k => {
          const item = phases?.[k], gap = trial.gaps?.[k];
          const reason = gap && (gap.openings || gap.unresolved) ? [
            gap.openings && `缺开盘五分钟行情 ${gap.openings} 个证券日`,
            gap.unresolved && `权益待核 ${gap.unresolved} 个证券日`,
          ].filter(Boolean).join('，') :
            item && 'reason' in item ? item.reason : trial.reason ?? '等待原版与子版完成复验';
          return <tr key={k}><th scope="row">{names[k]}</th>
            {!item || 'reason' in item ? <Unavailable reason={reason} /> : <ResultCells row={item} scale={scale} />}
          </tr>;
        })}
        <tr className="dx-forward"><th scope="row">前向模拟{liveRow && ` · ${window} 日`}</th>
          {liveRow ? <ResultCells row={liveRow} scale={scale} /> :
            live ? <td colSpan={8} className="dx-wait">
              <progress value={live.days} max={window} aria-label="共同收益日进度" />
              <b>{live.days} / {window} 日</b>
              {live.end ? <span>起点 {live.base}　已共同结算至 {live.end}，满窗后评价</span> :
                <span>等待 {live.base} 首次共同收盘，次日起计收益</span>}
              {current && <span>累计净额（子 / 原） <Signed n={current.strategy.pnl} unit="cash" /> / <Signed n={current.control.pnl} unit="cash" /> 元</span>}
            </td> : <Unavailable reason={forward && 'reason' in forward ? forward.reason :
              trial.eligible ? '历史已核平，等待独立开户' : '未进入模拟，需两段均核平且有规则触发和实际成交差异'} />}
        </tr>
      </tbody>
    </table>
  </div>;
}

export function DecayExperiment({ data, inspect }: { data: Report; inspect: (stage: Stage) => void }) {
  const trial = data.experiment;
  if (!trial) {
    return data.diagnosis ? <LeadNotes lead={data.diagnosis} inspect={inspect} /> : null;
  }
  if (!('parent' in trial) || !validTrial(trial, data.job, data.asOf)) {
    return <p className="dx-error dc-warning">{'parent' in trial ? '实验身份、期限或净额不一致，暂停展示对照' : trial.reason}</p>;
  }
  const parent = data.job === trial.parent;
  return <section className="dx-panel" aria-label="单规则实验">
    <div className="dx-title">
      <strong>单规则实验</strong>
      <span>{parent ? `原版 #${trial.parent}` : <a href={`#cross-research-${trial.parent}-decay`}>原版 #{trial.parent} ↗</a>}
        {' → '}{parent && trial.job ? <a href={`#cross-research-${trial.job}-decay`}>子版 #{trial.job} ↗</a> :
          trial.job ? `子版 #${trial.job}` : '冻结子版'}</span>
      <span>{trial.diagnosis.change}</span>
      <span className="dx-end">各 {amount.format(trial.capital)} 元</span>
      {trial.versions && <a href={`#cross-research-${trial.job}-forward`}>账户 #{trial.versions[0]} / #{trial.versions[1]} ↗</a>}
    </div>
    <ExperimentTable trial={trial} />
    <LeadNotes lead={trial.diagnosis} trial={trial} inspect={parent ? inspect : undefined} />
  </section>;
}
