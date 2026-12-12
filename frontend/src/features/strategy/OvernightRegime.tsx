import { useState } from 'react';
import { percent } from './OvernightHorizons';
import type { PoolRegime, RegimeAudit, RegimeProfile, RegimeStudy, RegimeTarget, ShadowSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const states: PoolRegime[] = ['BROAD_UP', 'MIXED', 'BROAD_DOWN'];
const names = { ALL: '全部状态', BROAD_UP: '偏强', MIXED: '分化', BROAD_DOWN: '偏弱' };
const models = { long: '长历史', recent: '近 40 日', state: '同状态混合' };
const rate = (v?: number) => v == null ? '样本不足' : `${(100 * v).toFixed(1)}%`;
const error = (v?: number) => v == null ? '待核验' : v.toFixed(5);

function selected(data: RegimeStudy, key: RegimeTarget) {
  const audit = data.audit[key];
  return audit && data.market ? models[audit.choices[data.market.regime].selected] : '无可用模型';
}

function missing(reason?: string) {
  return reason === 'CONTEXT' ? '前一日研究池无法核验' : '原始特征无法核验';
}

export function HoldingRegime({ job, code, reportId }: {
  job: OvernightAutomationJob; code: string; reportId?: string | null;
}) {
  const study = job.shadowStudy;
  const data = study?.regime;
  const row = data?.rows.find(r => r.code === code && r.reportId === reportId);
  if (!data || !row) {
    return study?.regimeError ? <p>该持仓未能计算动态择模概率。</p> : null;
  }
  if (!data.market || row.missing) {
    return <p>动态择模 · {missing(row.missing)}</p>;
  }
  return <p>动态择模 · {study?.origin === 'LATE' ? '超时回看' : '冻结实验'} · {data.market.date} 研究池{names[data.market.regime]}
    {'　'}次日收盘上涨 {rate(row.up?.adaptive)}（{selected(data, 'up')}）
    {'　'}次日 10:00 扣费亏损 ≥ 2% 的概率 {rate(row.loss?.adaptive)}（{selected(data, 'loss')}）</p>;
}

export function RegimeRanking({ study, job, onSelect }: {
  study: RegimeStudy; job: OvernightAutomationJob; onSelect: (code: string) => void;
}) {
  const market = study.market;
  return <>
    {market && <p>{market.date} 研究池{names[market.regime]} · {market.count} 只中 {rate(market.breadth)} 收盘高于开盘
      {'　'}上涨采用{selected(study, 'up')} · 亏损采用{selected(study, 'loss')} · 周档发布于 {study.createdAt.slice(0, 10)}</p>}
    <table aria-label="冻结择模概率"><thead><tr><th>原扫描股票</th>
      <th>长历史上涨</th><th>动态上涨</th><th>长历史亏损</th><th>动态亏损</th></tr></thead>
      <tbody>{study.rows.map(row => <tr key={row.reportId}>
        <th><button type="button" onClick={() => onSelect(row.code)}>
          {job.candidates?.find(c => c.instrumentCode === row.code)?.instrumentName ?? row.code}</button><small>{row.code}</small></th>
        {row.missing ? <td colSpan={4}>{missing(row.missing)}</td> : <>
          <td>{rate(row.up?.long)}</td><td><b>{rate(row.up?.adaptive)}</b></td>
          <td>{rate(row.loss?.long)}</td><td><b>{rate(row.loss?.adaptive)}</b></td>
        </>}
      </tr>)}</tbody></table>
    <p>上涨指次日收盘高于决策价。亏损指次日 10:00 扣费亏损至少 2%。独立实验保留原扫描顺序。</p>
  </>;
}

function Training({ audit, createdAt }: { audit: RegimeAudit; createdAt: string }) {
  const test = audit.holdout;
  return <details className="on-continuation-audit">
    <summary>查看最近周档的择模依据 · {createdAt.slice(0, 10)} 发布 · 训练 {audit.days} 日 / {audit.samples.toLocaleString('zh-CN')} 条</summary>
    <p>研究池训练区间 {audit.start} — {audit.end}，标签截至 {audit.through}。在 {audit.folds[0]?.start} 至 {audit.folds[audit.folds.length - 1]?.end} 的三段验证期中，
      每段只用开始前已到期的标签拟合。各状态误差加入相当于 12 日的整体误差，验证不足 8 日沿用长历史。</p>
    <table aria-label="周档模型选择"><thead><tr><th>前一日研究池</th><th>验证日</th><th>长历史误差</th><th>近 40 日误差</th>
      <th>同状态混合误差</th><th>该周档采用</th><th>同状态训练日 / 权重</th></tr></thead>
      <tbody>{states.map(state => {
        const c = audit.choices[state];
        return <tr key={state}><th>{names[state]}</th><td>{c.days} 日</td><td>{error(c.scores.long)}</td>
          <td>{error(c.scores.recent)}</td><td>{error(c.scores.state)}</td>
          <td>{models[c.selected]}{(c.days < 8 || c.fallback) && '（回退）'}</td><td>{c.trainingDays} 日 / {rate(c.weight)}</td></tr>;
      })}</tbody></table>
    <p>同状态训练不足 20 日或样本只有一类时回退至长历史。确定选择后留出 {test.start} — {test.end} 共 {test.days} 日、{test.samples} 条，
      长历史 Brier {error(test.brier.long)}，动态 {error(test.brier.adaptive)}。该检验仅使用研究池。随后用全部可用历史重新拟合系数。</p>
  </details>;
}

function TopThree({ top }: { top: NonNullable<RegimeProfile['top']> }) {
  if (!top.days) {
    return <p>尚无三份前三名单都完整结算的交易日。</p>;
  }
  return <>
    <div className="on-blend-stats" aria-label="次日十点前三扣费收益">
      <span>方向前三 · 次日 10:00 扣费均值 <b>{top.days} / {top.windows} 日</b></span>
      <span>原榜 <b data-change={Math.sign(top.direction ?? 0)}>{percent(top.direction)}</b></span>
      <span>长历史 <b data-change={Math.sign(top.long ?? 0)}>{percent(top.long)}</b></span>
      <span>动态 <b data-change={Math.sign(top.adaptive ?? 0)}>{percent(top.adaptive)}</b></span>
      <span>胜原榜 <b>{top.betterDays} 日</b></span>
      <span>去最佳日较原榜 <b data-change={Math.sign(top.withoutBest ?? 0)}>
        {top.withoutBest == null ? '样本不足' : ((top.withoutBest > 0 ? '+' : '') + (top.withoutBest * 100).toFixed(3) + ' 个百分点')}</b></span>
    </div>
    <p>按价格代理计算，至少要能核验 3 只股票的预测。无法核验的股票保留原位，任一榜前三缺价则整日剔除，不补位。</p>
  </>;
}

function Comparison({ profile, target }: { profile: RegimeProfile; target: RegimeTarget }) {
  const whole = profile.groups.find(g => g.regime === 'ALL')?.[target];
  const audit = profile.audit[target];
  const direction = target === 'up';
  const base = direction ? '原方向' : '收益分布';
  const holding = profile.cutoff === '15:00';
  return <>
    <p>{profile.start} — {profile.end} · {holding ? '卖出' : '往返'} {profile.costBps} bp · 周档覆盖 {profile.covered} / {profile.windows} 个窗口
      {' · '}可核验输入 {profile.verified} / {profile.available} 条 · 全部{holding ? '持仓' : '候选'} {profile.total} 条</p>
    <div className="on-quality" aria-label="动态择模配对结果">
      <div><small>同股配对</small><b>{whole?.days ?? 0} 日 / {whole?.samples ?? 0} 条</b></div>
      <div><small>{base} Brier</small><b>{error(whole?.brier?.original)}</b></div>
      <div><small>长历史 → 动态 Brier</small><b>{error(whole?.brier?.long)} <i>→</i> <em>{error(whole?.brier?.adaptive)}</em></b></div>
      <div><small>{direction ? '上涨' : '亏损 ≥ 2%'} · 动态概率 / 实际比例</small>
        <b>{whole?.days ? `${rate(whole.adaptive)} / ${rate(whole.actual)}` : '待核验'}</b></div>
    </div>
    <p>逐日等权，Brier 越低越好。{direction ? '上涨按次日收盘相对决策价计算。' : '仅比较同时具有收益分布预测和次日 10:00 扣费收益的记录。'}
      前一交易日研究池中，收盘高于开盘的占比 ≥ 60% 为偏强，≤ 40% 为偏弱。</p>
    <table aria-label="分状态概率误差"><thead><tr><th>研究池</th><th>配对日 / 条</th>
      <th>{base}</th><th>长历史</th><th>近 40 日</th><th>同状态混合</th><th>动态</th><th>改用其他模型</th><th>预测 / 实际</th></tr></thead>
      <tbody>{profile.groups.map(group => {
        const m = group[target];
        return <tr key={group.regime}><th>{names[group.regime]}</th><td>{m.days} 日 / {m.samples} 条</td>
          {m.brier ? <>
            <td>{error(m.brier.original)}</td><td>{error(m.brier.long)}</td><td>{error(m.brier.recent)}</td>
            <td>{error(m.brier.state)}</td><td><b>{error(m.brier.adaptive)}</b></td>
            <td>{m.switched} 日</td><td>{rate(m.adaptive)} / {rate(m.actual)}</td>
          </> : <td colSpan={7}>暂无配对结果</td>}
        </tr>;
      })}</tbody></table>
    {direction && !holding && profile.top && <TopThree top={profile.top} />}
    {audit ? <Training audit={audit} createdAt={profile.createdAt} /> : <p>最近周档缺少该目标的有效训练样本。</p>}
  </>;
}

export function RegimePerformance({ study, cutoff }: { study: ShadowSummary; cutoff: string }) {
  const [target, setTarget] = useState<RegimeTarget>('up');
  const [cost, setCost] = useState<number>();
  const profiles = study.regime?.profiles.filter(p => p.cutoff === cutoff) ?? [];
  const current = profiles.find(p => p.costBps === cost) ?? profiles[0];
  return <>
    {study.regimeError && <p role="alert">部分择模记录未通过核验，统计不完整。</p>}
    <div className="overnight-window-filter" role="group" aria-label="择模目标和费率">
      <button type="button" aria-pressed={target === 'up'} onClick={() => setTarget('up')}>次日收盘上涨</button>
      <button type="button" aria-pressed={target === 'loss'} onClick={() => setTarget('loss')}>次日 10:00 亏损 ≥ 2%</button>
      {profiles.length > 1 && profiles.map(p => <button type="button" key={p.costBps} aria-pressed={p === current}
        onClick={() => setCost(p.costBps)}>{p.costBps} bp</button>)}
      <span>{cutoff === '15:00' ? '仅核验已有持仓' : '保留原榜，独立比较概率与前三表现'}</span>
    </div>
    {current ? <Comparison profile={current} target={target} /> :
      <p>{study.origin === 'FORWARD' ? '等待首个按时冻结的择模窗口。' : '该时点没有可核验的上一周训练档案。'}</p>}
  </>;
}
