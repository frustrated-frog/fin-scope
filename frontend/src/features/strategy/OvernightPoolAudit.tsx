import { useState } from 'react';
import { FusionReview } from './OvernightPoolFusion';
import { EnvironmentReview } from './OvernightPoolEnvironment';
import { PoolRiskReview, RiskQuality } from './OvernightPoolRisk';
import { poolMissing } from './overnightPoolPresentation';
import { percent } from './OvernightHorizons';
import type { PoolAttribution, PoolAudit, PoolGroup } from './overnightPoolTypes';
import './OvernightPoolAudit.css';

const reasons: Record<string, string> = {
  ACQUISITION_LIMIT: '名额已满', LOW_LIQUIDITY: '成交额不足', CHANGE_OUTSIDE_RULE: '涨幅超出范围',
  LOW_VOLUME_RATIO: '量比偏低', MISSING_VOLUME_RATIO: '缺量比', WEAK_OR_ONE_PRICE: '价格偏弱或一字价',
  MULTIPLE: '多项条件', UNKNOWN: '原因未记录',
};
const rate = (value: number) => `${(value * 100).toFixed(1)}%`;
const ratio = (a: number, b: number) => b ? rate(a / b) : '无样本';
const issues = (counts: Record<string, number>) => Object.entries(counts).map(([k, n]) => `${poolMissing[k] ?? k} ${n}`).join(' · ') || '无';
const tabs = ['同条件对照', '选股环节', '落选原因', '同名额实验', '涨跌风险', '环境对照', '模型融合'] as const;

function Matched({ group, threshold }: { group: PoolGroup; threshold: string }) {
  const { days, inside, outside } = group.matched;
  if (!inside || !outside) {
    return <p>等待入选与未入选强势股在同一天都有可核验结果。</p>;
  }
  return <>
    <table aria-label="同条件涨跌对照"><thead><tr><th>强势条件 · {days} 个共同日</th><th>次日上涨比例</th>
      <th className="on-pool-balance">跌幅 ≥ {threshold}　　　涨幅 ≥ {threshold}</th><th>平均涨跌幅</th></tr></thead>
      <tbody>{([['已入选', inside], ['未入选', outside]] as const).map(([name, m]) =>
        <tr key={name}><th>{name}</th><td>{rate(m.upRate)}</td>
          <td><div className="on-pool-spectrum">
            <span data-change="-1">{rate(m.weakRate)}</span>
            <i aria-hidden="true"><b style={{ width: rate(m.weakRate) }} /></i>
            <i aria-hidden="true"><b style={{ width: rate(m.strongRate) }} /></i>
            <span data-change="1">{rate(m.strongRate)}</span>
          </div></td><td data-change={Math.sign(m.mean)}>{percent(m.mean)}</td></tr>)}</tbody></table>
    <p>仅比较同日通过强势条件的两组，按交易日等权。腾讯缺量比时按价格强度判断。缺价记录不计入涨跌比例。</p>
  </>;
}

function Rejections({ group, threshold }: { group: PoolGroup; threshold: string }) {
  return <>
    <table aria-label="落选原因分布"><thead><tr><th>原扫描记录</th><th>核验 / 落选</th><th>上涨比例</th>
      <th>涨幅 ≥ {threshold} / 条</th><th>跌幅 ≥ {threshold} / 条</th><th>平均涨跌幅</th></tr></thead>
      <tbody>{[...group.reasons].sort((a, b) => b.count - a.count).map(r =>
        <tr key={r.name}><th>{reasons[r.name] ?? r.name}</th><td>{r.settled} / {r.count}</td><td>{ratio(r.up, r.settled)}</td>
          <td>{r.settled ? r.strong : '待核验'}</td><td>{r.settled ? r.weak : '待核验'}</td>
          <td data-change={Math.sign(r.mean ?? 0)}>{r.mean == null ? '待核验' : percent(r.mean)}</td></tr>)}</tbody></table>
    <p>按记录等权，每条只归入一组。多条拒绝原因合并为多项条件。仅缺量比时，腾讯来源仍可能符合价格强度要求。</p>
  </>;
}

function Comparison({ group, threshold }: { group: PoolGroup; threshold: string }) {
  const c = group.comparison;
  if (!c.base || !c.alternate) {
    return <p>等待两份名单中的所有股票完成同日核验，缺价不补位。</p>;
  }
  return <>
    <table aria-label="同名额实验结果"><thead><tr><th>完整核验 {c.days} / {c.windows} 日</th><th>上涨比例</th>
      <th>涨幅 ≥ {threshold} / 条</th><th>跌幅 ≥ {threshold} / 条</th><th>日均涨跌幅</th></tr></thead>
      <tbody>{([['原名单', c.base], ['成交额优先', c.alternate]] as const).map(([name, m]) =>
        <tr key={name}><th>{name}</th><td>{rate(m.upRate)}</td><td>{m.strong}</td><td>{m.weak}</td>
          <td data-change={Math.sign(m.mean)}>{percent(m.mean)}</td></tr>)}</tbody></table>
    <div className="on-blend-stats">
      <span>名单变化 <b>{c.changed} 日</b></span><span>实验领先 <b>{c.better} / {c.days} 日</b></span>
      <span>去掉改善最大的一天后 <b>{c.withoutBest == null ? '样本不足' :
        `${c.withoutBest > 0 ? '+' : ''}${(100 * c.withoutBest).toFixed(3)} 个百分点`}</b></span>
    </div>
    <p>保留原强势股，把分散观察名额优先分给成交额靠前的合格股票。两份名单均完整时按日等权，缺价整日排除。</p>
  </>;
}

function MissedDays({ group, threshold }: { group: PoolGroup; threshold: string }) {
  const [date, setDate] = useState('');
  const [onlyQualified, setOnlyQualified] = useState(true);
  const day = group.days.find(d => d.day === date) ?? group.days[0];
  const scope = onlyQualified ? 'qualified' : 'outside';
  const rows = onlyQualified ? day.qualifiedExamples : day.examples;
  const peak = group.days.reduce((a, b) => b[scope].strong > a[scope].strong ? b : a);
  const maximum = Math.max(1, peak[scope].strong);
  return <>
    <div className="overnight-window-filter" role="group" aria-label="落选明细范围">
      <b>每日落选后涨幅 ≥ {threshold} · 条</b>
      <button type="button" aria-pressed={onlyQualified} onClick={() => setOnlyQualified(true)}>符合强势条件</button>
      <button type="button" aria-pressed={!onlyQualified} onClick={() => setOnlyQualified(false)}>全部未入选</button>
      <span>点选日期查看次日涨幅前 10 只</span>
      {peak[scope].strong > 0 && <span className="on-pool-peak">峰值日 {peak.day.slice(5)} · 占本组 {ratio(peak[scope].strong, group[scope].strong)}</span>}
    </div>
    <div className="on-pool-dates" role="group" aria-label="选择扫描日">
      {group.days.map(d => {
        const { settled, strong, count } = d[scope];
        const label = settled ? `${strong} 条` : count ? '未核验' : '无样本';
        return <button type="button" key={d.day} aria-pressed={d.day === day.day}
          aria-label={`${d.day} · ${label}`} title={`${d.day} · 核验 ${settled} / ${count} 条`}
          onClick={() => setDate(d.day)}>
          <span>{settled ? strong : '—'}</span>
          <i style={{ height: strong ? Math.max(2, 34 * strong / maximum) : 0 }} />
          <span>{d.day.slice(5).replace('-', '/')}</span>
        </button>;
      })}
    </div>
    <div className="on-blend-stats">
      <span>扫描 <b>{day.day} {day.snapshotAt.slice(11, 19)}</b> · {day.source === 'TENCENT_LIVE' ? '腾讯' : '东方财富'}</span>
      <span>次日 <b>{day.target ?? '日历未覆盖'}</b></span><span>本组核验 <b>{day[scope].settled} / {day[scope].count} 条</b></span>
      {!!Object.keys(day.missing).length && <span>当日全池缺口 · {issues(day.missing)}</span>}
    </div>
    {rows.length ? <table aria-label="落选股票次日涨幅"><thead><tr><th>股票 / 代码</th><th>原扫描原因</th>
      <th>扫描时涨幅</th><th>当日收盘 / 元</th><th>次日收盘 / 元</th><th>次日涨幅</th><th>实验入选</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.code}>
        <th>{r.name} <small>{r.code}</small></th>
        <td>{r.reasons.map(x => reasons[x] ?? x).join('、') || '未记录'}</td>
        <td data-change={Math.sign(r.changePct)}>{percent(r.changePct / 100)}</td>
        <td>{r.close.toFixed(2)}</td><td>{r.nextClose.toFixed(2)}</td><td data-change="1">{percent(r.return)}</td>
        <td>{r.alternate ? '入选' : '未入选'}</td>
      </tr>)}</tbody></table> : <p>{!day[scope].count ? '当日没有符合该条件的落选股票。'
        : day[scope].settled ? '已核验股票中没有达到涨幅门槛的记录。' : '当日还没有可核验的收盘价。'}</p>}
  </>;
}

const stages = [
  ['rejected', '未入池 · 未过强势条件'], ['outside', '未入池 · 通过强势条件'],
  ['unscored', '入池 · 无可核对评分'], ['lower', '入池 · 排名靠后'], ['top', '入池 · 前列'],
] as const;
const rankingStatus: Record<string, string> = {
  SCORED: '有个股评分', NO_SCORE: '无个股评分', NO_JOB: '缺任务', MISMATCH: '名单或快照不符', UNAVAILABLE: '任务不可用',
};
const points = (x: number | null) => x == null ? '样本不足' : `${x > 0 ? '+' : ''}${(100 * x).toFixed(3)} 个百分点`;

function Attribution({ data, threshold }: { data: PoolAttribution; threshold: string }) {
  const [k, setK] = useState(3);
  const group = data.limits.find(row => row.k === k) ?? data.limits[0];
  return <>
    <div className="overnight-window-filter" role="group" aria-label="原方向榜名次">
      {data.limits.map(row => <button type="button" key={row.k} aria-pressed={group.k === row.k}
        onClick={() => setK(row.k)}>前 {row.k} 名</button>)}
      <span>{Object.entries(data.statusCounts).map(([s, n]) => `${rankingStatus[s] ?? s} ${n} 日`).join(' · ')}</span>
    </div>
    <div className="on-quality" aria-label="原方向榜相对全池">
      <div><small>全池评分和价格完整</small><b>{group.paired} 日</b></div>
      <div><small>前 {group.k} 名较全池日均差</small><b data-change={Math.sign(group.lift ?? 0)}>{points(group.lift)}</b></div>
      <div><small>领先全池</small><b>{group.paired ? `${group.wins} / ${group.paired} 日` : '无配对'}</b></div>
      <div><small>剔除差额最大的一日后</small><b data-change={Math.sign(group.withoutBest ?? 0)}>{points(group.withoutBest)}</b></div>
    </div>
    <table aria-label="选股各环节涨跌分布"><thead><tr><th>原扫描 · 全部日期</th><th>核验 / 记录</th><th>上涨比例</th>
      <th>涨幅 ≥ {threshold} · 条 / 占比</th><th>跌幅 ≥ {threshold} · 条 / 占比</th><th>平均涨跌幅</th></tr></thead>
      <tbody>{stages.map(([stage, label]) => {
        const r = group.stages[stage];
        return <tr key={stage}><th>{stage === 'top' ? `入池 · 前 ${group.k} 名` : label}</th>
          <td>{r.settled} / {r.count}</td><td>{ratio(r.up, r.settled)}</td>
          <td>{r.settled ? `${r.strong} / ${ratio(r.strong, r.settled)}` : '无样本'}</td>
          <td>{r.settled ? `${r.weak} / ${ratio(r.weak, r.settled)}` : '无样本'}</td>
          <td data-change={Math.sign(r.mean ?? 0)}>{r.mean == null ? '无样本' : percent(r.mean)}</td></tr>;
      })}</tbody></table>
    <p>原方向榜按当时冻结的次日收盘上涨概率排序，仅有历史比例的股票归入无评分。
      上方差额按交易日等权，要求全池可核验且候选数大于所选名次。表格按记录分组，每条只计一次，占比以本组已核验数为分母。</p>
  </>;
}

function PoolReview({ group, threshold }: { group: PoolGroup; threshold: string }) {
  const [choice, setChoice] = useState<typeof tabs[number]>('同条件对照');
  const { selected, outside, qualified } = group;
  const enabled = tabs.filter(t => (t !== '涨跌风险' || group.risk)
    && (t !== '选股环节' || group.attribution?.limits.length)
    && (t !== '环境对照' || group.risk?.adaptive) && (t !== '模型融合' || group.risk?.fusion));
  const tab = enabled.includes(choice) ? choice : '同条件对照';
  const fusion = tab === '模型融合' && group.risk?.fusion;
  const environment = tab === '环境对照' && group.risk?.adaptive;
  const key = group.origin + group.cutoff + group.size;
  const risk = tab === '涨跌风险' ? group.risk : undefined;
  return <>
    {tab === '选股环节' || environment || fusion ? null : risk ? <RiskQuality study={risk} /> : <div className="on-quality" aria-label="入池覆盖">
      <div><small>扫描 {group.days.length} 日 · 已核验 / 总数</small><b>{selected.settled + outside.settled} / {selected.count + outside.count}</b></div>
      <div><small>符合强势条件的落选记录</small><b>{qualified.count} 条</b></div>
      <div><small>其中次日上涨 / 已核验</small><b>{qualified.settled ? `${qualified.up} / ${qualified.settled} 条` : '暂无核验'}</b></div>
      <div><small>其中涨幅 ≥ {threshold} / 跌幅 ≥ {threshold}</small>
        <b>{qualified.settled ? <><span data-change="1">{qualified.strong}</span> <i>/</i> <span data-change="-1">{qualified.weak}</span> 条</> : '暂无核验'}</b></div>
    </div>}
    <div className="overnight-window-filter" role="group" aria-label="候选池分析">
      {enabled.map(name => <button type="button" key={name} aria-pressed={tab === name} onClick={() => setChoice(name)}>{name}</button>)}
      <span>当日收盘 → 下一交易日收盘 · 未扣费，未模拟成交</span>
    </div>
    {environment && group.risk && <EnvironmentReview key={key} data={environment} study={group.risk} threshold={threshold} />}
    {fusion && group.risk && <FusionReview key={key} data={fusion} days={group.risk.days} threshold={threshold} />}
    {risk && <PoolRiskReview key={key} study={risk} threshold={threshold} />}
    {tab === '选股环节' && group.attribution && <Attribution data={group.attribution} threshold={threshold} />}
    {tab !== '选股环节' && !risk && !environment && !fusion && <>
      {tab === '同条件对照' && <Matched group={group} threshold={threshold} />}
      {tab === '落选原因' && <Rejections group={group} threshold={threshold} />}
      {tab === '同名额实验' && <Comparison group={group} threshold={threshold} />}
      <details className="on-continuation-audit">
        <summary>扫描范围与数据缺口 · {issues(group.missing)}</summary>
        <p>仅覆盖当时成交额与涨幅榜中留下的有效报价。每只股票按扫描日、决策时点分别计数。
          全部未入选 {outside.count} 条，明确符合宽池条件 {group.eligible.count} 条，宽池资格未知 {group.unknownEligibility} 条。
          强势条件按原扫描的成交额、涨幅、量比和价格位置记录判断。通达信日包缺价、无成交或次日前收与当日收盘不符均不计入结果。</p>
        <p>图中“符合强势条件”仅指未进入原名单且通过上述要求的股票。红绿条各以 100% 为满格。实验仅追踪名单，未替换原策略。</p>
      </details>
      <MissedDays key={key} group={group} threshold={threshold} />
    </>}
  </>;
}

export function OvernightPoolAudit({ data }: { data: PoolAudit }) {
  const [origin, setOrigin] = useState<PoolGroup['origin']>(() => data.groups.some(g => g.origin === 'FORWARD') ? 'FORWARD' : 'REPLAY');
  const [slot, setSlot] = useState('14:30');
  const [size, setSize] = useState<number>();
  const groups = data.groups.filter(g => g.origin === origin && g.cutoff === slot).sort((a, b) => b.end.localeCompare(a.end));
  const group = groups.find(g => g.size === size) ?? groups[0];
  return <section className="overnight-factor-panel overnight-shadow on-pool-audit" aria-label="候选池漏选复盘">
    <header><b>候选池漏选复盘 · {origin === 'REPLAY' ? '历史回放' : '前向冻结'}</b>
      <span>{group && `${group.start} — ${group.end} · `}统计截至 {data.through.slice(0, 16).replace('T', ' ')}</span></header>
    <div className="overnight-window-filter" role="group" aria-label="候选池样本">
      <button type="button" aria-pressed={origin === 'FORWARD'} onClick={() => setOrigin('FORWARD')}>前向冻结</button>
      <button type="button" aria-pressed={origin === 'REPLAY'} onClick={() => setOrigin('REPLAY')}>历史回放</button>
      {['14:30', '14:45'].map(t => <button type="button" key={t} aria-pressed={slot === t} onClick={() => setSlot(t)}>{t}</button>)}
      {groups.map(g => <button type="button" key={g.size} aria-pressed={group?.size === g.size} onClick={() => setSize(g.size)}>{g.size} 个名额</button>)}
      <span>全部窗口排除情况 · {issues(data.skipped)}</span>
    </div>
    {data.riskError && <p role="alert">涨跌风险统计读取失败，保留原候选池复盘。</p>}
    {group ? <PoolReview group={group} threshold={`${data.strongThreshold * 100}%`} />
      : <p>{origin === 'FORWARD' ? `等待 ${slot} 按时冻结的同名额实验。可切换到历史回放查看过往扫描。` : `${slot} 暂无可核对的历史扫描。`}</p>}
  </section>;
}
