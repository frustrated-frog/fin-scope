import { useState } from 'react';
import { Breakdown, Signed } from './DecayBreakdown';
import { DecayCashReplay } from './DecayCashReplay';
import { DecayDay } from './DecayDay';
import { DecayExperiment } from './DecayExperiment';
import {
  amount, available, parts, phaseKeys, phases, validReport,
  type Phase, type Report, type View,
} from './decayModel';
import { StudyUnavailable, useStudyReport } from './StudyRequest';
import './StrategyDecay.css';

function Summary({ data, phase, choose }: { data: Report; phase: Phase; choose: (p: Phase) => void }) {
  return <div className="dc-summary">
    <table aria-label="两段整手回测核对">
      <thead><tr><th>阶段</th><th>基期至结束收盘</th><th>活跃/收益日</th><th>扣费收益</th><th>沪深 300</th>
        <th>超额/百分点</th><th>较对照/百分点</th><th>最大回撤</th><th>成交/笔</th><th>税费/元</th><th>日超额/基点</th></tr></thead>
      <tbody>{phaseKeys.map(p => {
        const s = data[p];
        if ('reason' in s) {
          return <tr key={p}><th scope="row">{phases[p]}</th>
            <td colSpan={10} className="dc-block">{s.reason.split('。').map((line, i) =>
              line && <span key={i}>{line}</span>)}</td></tr>;
        }
        return <tr key={p} data-picked={phase === p} onClick={() => choose(p)}>
          <th scope="row"><button type="button" aria-pressed={phase === p}>{phases[p]}</button>
            {s.recheck && <small>补核</small>}</th>
          <td>{s.base} 至 {s.end}</td><td>{s.active} / {s.days}</td>
          <td><Signed n={s.net} unit="%" /></td><td><Signed n={s.benchmark} unit="%" /></td>
          <td><Signed n={s.excess} unit="point" /></td><td><Signed n={s.gap} unit="point" /></td>
          <td><Signed n={-s.drawdown} unit="%" /></td><td>{s.fills}</td><td>{amount.format(s.fees)}</td>
          <td><strong><Signed n={s.mean.excess} /></strong></td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

function Recheck({ data }: { data: Report }) {
  const checked = phaseKeys.flatMap(p => {
    const proof = available(data[p])?.recheck;
    return proof ? [{ phase: phases[p], ...proof }] : [];
  });
  if (!checked.length) {
    return null;
  }
  return <details className="dc-recheck">
    <summary>事后补核　原权益待核次数（主策略 / 对照）　
      {checked.map(s => `${s.phase} ${s.original.join(' / ')}`).join('　')}　两账逐日核平，仅供复盘</summary>
    <p>按原成交、通达信未复权收盘价及本地权益档案复核股数、现金、应收分红与每日净值。
      原研究的准入结果保持不变，补核段不进入 Astra 研发反馈。</p>
    {checked.map(s => <p key={s.phase}>{s.phase} · {s.historyDays > 0 ?
      `另用扶摇完整历史确认 ${s.historyDays} 个证券交易日无除权记录，同一证券同一天两账只计一次。` :
      '原有分段权益档案已覆盖所需日期。'}</p>)}
  </details>;
}

function Finding({ data }: { data: Report }) {
  const c = data.comparison;
  if (!('delta' in c)) {
    return <div className="dc-finding dc-warning" role="status">{c.reason}</div>;
  }
  const stress = c.sensitivity;
  const flips = 'lower' in stress && stress.lower.delta <= 0 && stress.upper.delta >= 0;
  return <div className="dc-finding" role="status">
    <strong>留出减开发　<Signed n={c.delta.excess} /> 基点/日</strong>
    {c.reason ? <span className="dc-warning">{c.reason}，仅列数值。</span> : <>
      {c.drag ? <span>最大拖累　{parts[c.drag]} <Signed n={c.delta[c.drag]} /> 基点/日</span> :
        <span>日均超额未下降</span>}
      {'upper' in stress && <span>各剔除连续 {stress.days} 日后　<Signed n={stress.lower.delta} /> 至 <Signed n={stress.upper.delta} /> 基点/日
        {flips && <b className="dc-warning">　包含零</b>}</span>}
    </>}
  </div>;
}

function Diagnosis({ data, initial }: { data: Report; initial: Phase }) {
  const change = 'delta' in data.comparison ? data.comparison : undefined;
  const [view, select] = useState<View>({ kind: 'parts', part: change?.drag ?? 'excess' });
  const [phase, choose] = useState<Phase>(available(data[initial]) ? initial : available(data.holdout) ? 'holdout' : 'development');
  const a = available(data.development), b = available(data.holdout);
  return <>
    <Summary data={data} phase={phase} choose={choose} />
    <Recheck data={data} />
    <DecayCashReplay data={data} />
    <Finding data={data} />
    <DecayExperiment data={data} inspect={stage => {
      choose('development');
      select({ kind: 'parts', part: stage });
    }} />
    {(a || b) && <div className="dc-body">
      <Breakdown view={view} data={data} change={change} select={select} />
      <DecayDay data={data} change={change} view={view} phase={phase} choose={choose} />
    </div>}
    <div className="dc-method">
      <span>每段至少 {data.minimum} 个收益日、{data.minActive} 个持仓或成交日才标记主要拖累。不同角度解释同一变化，不相加。</span>
      <details>
        <summary>核算口径与资料来源</summary>
        <p>两段从各自期初本金独立开始。区间超额为整段扣费收益减沪深 300 收益。日超额按前收权益逐日计算后取算术平均，
          1 基点等于 0.01 个百分点。天数不同，两者不能直接换算。按原始精度计算后再显示两位小数。</p>
        <p>买入按开盘金额，续持和卖出按前收市值。个股相对表现含行业和风格影响。
          资金占比变化乘两段平均单位超额，单位超额变化乘两段平均占比。环境频率和组内表现也按此法拆分。</p>
        <p>趋势用前收盘时沪深 300 近 20 日表现、市场广度与强弱状态划分，行业轮动比较相隔五个交易日的领涨前五行业。
          补建标签仅供复盘。Astra 分期研究只用开发段内部证据。</p>
        {phaseKeys.map(p => {
          const s = available(data[p]);
          return s && <p key={p}>{phases[p]} · {s.rebuilt ? '经原账本核对的补建持仓' : '原始收盘持仓'} · 权益 {amount.format(s.opening)} 至 {amount.format(s.closing)} 元 ·
            净损益 <Signed n={s.pnl} unit="cash" /> 元 · 滑点 <Signed n={s.slippage} unit="cash" /> 元 · 未成交 {s.missed} 笔</p>;
        })}
      </details>
    </div>
  </>;
}

export function StrategyDecay({ job, family, source, initial }: {
  job: number; family: string; source: Report['source']; initial: Phase;
}) {
  const { data, error, refresh, key } = useStudyReport<Report>(JSON.stringify({
    mode: 'alphaDecay', version: 1, researchJob: job, researchFamily: family, trialSource: source,
  }));
  const invalid = data && !validReport(data, job, family, source);
  return <section className="dr-decay" aria-label="策略失效诊断">
    <header>
      <strong>{source === 'daily' ? '日线近似' : '开盘五分钟撮合'} · 整手回测</strong>
      <span>沪深 300 · 收盘估值 · 含交易成本</span>
      {data && !invalid && <span>核对时间 {data.asOf.slice(0, 16).replace('T', ' ')} 北京时间</span>}
      <button type="button" disabled={!data && !error} onClick={refresh}>刷新</button>
    </header>
    {!data || invalid ? <StudyUnavailable error={invalid ? '研究编号、撮合来源或区间不一致，请重新核对' : error} retry={refresh} /> :
      <Diagnosis data={data} initial={initial} key={key} />}
  </section>;
}
