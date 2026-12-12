import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { poolMissing } from './overnightPoolPresentation';
import type { FusionArm, FusionDay, FusionGroup, FusionSummary, RiskDay, RiskStage } from './overnightPoolTypes';
import './OvernightPoolFusion.css';

const titles = { base: '原风险模型', equal: '等权融合', weighted: '动态权重', calibrated: '概率校准', guarded: '分歧扣分' };
const arms = Object.keys(titles) as FusionArm[];
const models = { balanced: '原风险', market: '市场', industry: '行业', flow: '资金' };
const scopes = { ALL: '全部', UPDATED: '已有反馈', COLD: '等权起步', BROAD_UP: '普涨', MIXED: '分化', BROAD_DOWN: '普跌' };
const flags = { LIMITED: '模型不足', SPLIT: '方向分歧', WIDE: '差距大', CLOSE: '涨跌接近' };
const rate = (v: number) => (100 * v).toFixed(1) + '%';
const points = (v?: number | null) => v == null ? '待核验' : (v > 0 ? '+' : '') + (v * 100).toFixed(2);
const brier = (v?: number) => v == null ? '待核验' : v.toFixed(5);

function Comparison({ group, arm, choose }: { group: FusionGroup; arm: FusionArm; choose: (a: FusionArm) => void }) {
  return <>
    <div className="on-quality" aria-label="融合样本">
      <div><small>全部名单核验 / 已预测</small><b>{group.paired} / {group.windows} 日</b></div>
      <div><small>已有反馈 / 等权起步</small><b>{group.updated} / {group.windows - group.updated} 日</b></div>
      <div><small>候选概率核验 · 按日等权</small><b>{group.count ? `${group.evaluated} 日 / ${group.count} 条` : '等待核验'}</b></div>
      <div><small>可对照低置信提示的日期</small><b>{group.confidence.days ? `${group.confidence.days} 日` : '暂无'}</b></div>
    </div>
    <table aria-label="五组融合对照" className="on-fusion-comparison">
      <thead><tr><th>选择名单</th><th>大涨 Brier</th><th>大跌 Brier</th><th>涨 / 跌偏差 · 百分点</th>
        <th>换股 / 条</th><th>大涨 / 条</th><th>大跌 / 条</th><th>日均涨跌幅</th><th>去最佳日差额 · 百分点</th></tr></thead>
      <tbody>{arms.map(k => {
        const a = group.arms[k];
        return <tr key={k} data-current={k === arm}>
          <th><button type="button" aria-pressed={k === arm} onClick={() => choose(k)}>{titles[k]}</button></th>
          <td>{brier(a.upBrier)}</td><td>{brier(a.downBrier)}</td>
          <td>{a.upBias == null ? '待核验' : `${points(a.upBias)} / ${points(a.downBias)}`}</td>
          <td>{k === 'base' ? '基准' : a.changed ?? '待核验'}</td>
          <td data-change="1">{a.up ?? '待核验'}</td><td data-change="-1">{a.down ?? '待核验'}</td>
          <td data-change={Math.sign(a.mean ?? 0)}>{a.mean == null ? '待核验' : percent(a.mean)}</td>
          <td data-change={Math.sign(a.withoutBest ?? 0)}>{k === 'base' ? '—' : a.withoutBest == null ? '不足两日' : points(a.withoutBest)}</td>
        </tr>;
      })}</tbody>
    </table>
  </>;
}

function Confidence({ data, group }: { data: FusionSummary; group: FusionGroup }) {
  const c = group.confidence;
  return <details className="on-continuation-audit">
    <summary>低置信提示是否有效 · 同日误差与实际涨跌</summary>
    <p>少于 3 个有效模型、各模型大涨减大跌概率的差值有正有负、差值跨度至少 {data.wideRange * 100} 个百分点，
      或校准后的差值绝对值不超过 {data.smallMargin * 100} 个百分点，满足任一项即提示。未触发也不保证准确。</p>
    {c.flagged && c.other ? <table aria-label="低置信提示核验"><thead><tr><th>同日候选</th><th>记录 / 条</th>
      <th>两方向平均 Brier</th><th>实际大涨占比</th><th>实际大跌占比</th></tr></thead>
      <tbody>{[c.flagged, c.other].map((v, i) => <tr key={i}><th>{i ? '未触发' : '低置信'}</th>
        <td>{v.count}</td><td>{brier(v.error)}</td><td>{rate(v.up)}</td><td>{rate(v.down)}</td></tr>)}</tbody>
    </table> : <p>等待同一天中两组均有可核验结果。</p>}
    <p>提示核验使用校准后的概率。训练时每天至少 {data.minNames} 条共同样本。按各模型过去的三分类误差分配权重，同市场状态的权重向总体收缩，
      再用过去动态融合概率与实际比例的偏差校准。两项均使用 {data.priorDays} 日收缩强度。</p>
  </details>;
}

function ModelWeights({ study, arm }: { study: FusionDay; arm: FusionArm }) {
  if (arm === 'base') {
    return <p>原风险模型独立排序。分歧、有效模型数和低置信提示仅供对照。</p>;
  }
  const stages = Object.keys(study.weights) as RiskStage[];
  const calibration = arm === 'calibrated' || arm === 'guarded';
  return <>
    <div className="on-fusion-weights" aria-label="当日模型权重">
      {stages.map(k => {
        const weight = rate(arm === 'equal' ? 1 / stages.length : study.weights[k]!);
        return <div key={k}>
          <span>{models[k]}</span><i><b style={{ width: weight }} /></i><strong>{weight}</strong>
        </div>;
      })}
    </div>
    <p>{arm === 'equal' ? '各有效模型等权，未使用反馈。' : study.days
      ? <>反馈截至 {study.through} · {study.days} 日 / {study.samples} 条 · 同为{scopes[study.regime]} {study.sameDays} 日
        {calibration ? ` · 大涨 / 大跌修正 ${points(study.shifts.up)} / ${points(study.shifts.down)} 个百分点` : ' · 概率未校准'}</>
      : '尚无可用反馈，模型等权，概率未校准。'}　缺少行业或资金时只计有效模型，按剩余权重重新分配。</p>
  </>;
}

function FusionRows({ study, arm, live = false }: { study: FusionDay; arm: FusionArm; live?: boolean }) {
  const rows = study.rows.filter(r => r.ranks[arm] != null).sort((a, b) => a.ranks[arm]! - b.ranks[arm]!);
  const estimate = arm === 'guarded' ? 'calibrated' : arm;
  return <>
    <ModelWeights study={study} arm={arm} />
    <table className="on-risk-rows" aria-label="融合逐股概率">
      <thead><tr><th>{titles[arm]} · 顺位 / 证券</th><th>原风险顺位</th><th>大跌概率</th><th>大涨概率</th>
        <th>排序分 / 百分点</th><th>分歧 / 百分点</th><th>有效模型</th><th>融合置信提示</th>{!live && <th>次日实际</th>}</tr></thead>
      <tbody>{rows.map(r => {
        const p = r[estimate];
        const score = p.up - p.down - (arm === 'guarded' ? r.deviation : 0);
        return <tr key={r.code}>
          <th>{r.ranks[arm]}　{r.name}<small>{r.code}</small></th><td>{r.fixed ? '固定观察' : r.ranks.base ?? '新入选'}</td>
          <td><span className="on-risk-meter" data-change="-1"><i style={{ width: rate(p.down) }} />{rate(p.down)}</span></td>
          <td><span className="on-risk-meter" data-change="1"><i style={{ width: rate(p.up) }} />{rate(p.up)}</span></td>
          <td data-change={Math.sign(score)}>{points(score)}</td>
          <td title={`动态加权标准差，模型间跨度 ${(100 * r.range).toFixed(2)} 个百分点`}>{(100 * r.deviation).toFixed(2)}</td>
          <td title={r.models.map(k => models[k]).join(' / ')}>{r.models.length} 个</td>
          <td className="on-fusion-flags">{r.flags.length ? r.flags.map(k => flags[k]).join(' · ') : '未触发'}</td>
          {!live && <td data-change={Math.sign(r.return ?? 0)}>{r.return == null ? poolMissing[r.missing ?? ''] ?? '缺少行情' : percent(r.return)}</td>}
        </tr>;
      })}</tbody>
    </table>
  </>;
}

export function FusionReview({ data, days, threshold }: { data: FusionSummary; days: RiskDay[]; threshold: string }) {
  const [scope, setScope] = useState<FusionGroup['scope']>('ALL');
  const [date, setDate] = useState('');
  const [arm, setArm] = useState<FusionArm>('calibrated');
  const group = data.groups.find(g => g.scope === scope) ?? data.groups[0];
  if (!group?.windows) {
    return <p>暂无可核验的融合预测。需要原风险和市场模型均按时完成，未使用其他窗口补齐。</p>;
  }
  const available = days.filter(d => d.fusion && (group.scope === 'ALL' || group.scope === d.fusion.regime
    || group.scope === (d.fusion.days ? 'UPDATED' : 'COLD')));
  const day = available.find(d => d.day === date) ?? available[0];
  if (!day?.fusion) {
    return <p>本组缺少逐日预测明细。</p>;
  }
  return <>
    <div className="overnight-window-filter" role="group" aria-label="融合样本范围">
      {data.groups.map(g => <button key={g.scope} type="button" aria-pressed={group.scope === g.scope}
        onClick={() => { setScope(g.scope); setDate(''); }}>{scopes[g.scope]} · {g.windows} 日</button>)}
      <span>次日涨跌至少 {threshold} · Brier 越低越好 · 偏差为预测减实际</span>
    </div>
    <Comparison group={group} arm={arm} choose={setArm} />
    {group.importedLater > 0 && <p className="on-flow-replay">{group.importedLater} 日使用后来同步的行业资金档案，按原发布时间回放。</p>}
    <p>五份名单完整核验才比较涨跌幅。换股与去最佳日差额均以原风险模型为基准。分歧扣分从校准后的大涨减大跌概率差中扣除一个加权标准差，固定观察名额不变。</p>
    <Confidence group={group} data={data} />
    <div className="on-risk-day"><b>{titles[arm]}</b>
      <select aria-label="融合预测日期" value={day.day} onChange={e => setDate(e.target.value)}>
        {available.map(d => <option key={d.day} value={d.day}>{d.day}</option>)}
      </select>
      <small>{scopes[day.fusion.regime]} · 取数 {day.asOf.slice(11, 16)} · 目标日 {day.target ?? '日历未覆盖'} · 上表可切换名单</small>
    </div>
    <FusionRows study={day.fusion} arm={arm} />
  </>;
}

export function LiveFusion({ study }: { study: FusionDay }) {
  const [arm, setArm] = useState<FusionArm>('calibrated');
  return <details className="on-continuation-audit">
    <summary>查看模型融合、概率校准与低置信提示 · {scopes[study.regime]}</summary>
    <div className="overnight-window-filter" role="group" aria-label="当日融合名单">
      {arms.map(k => <button type="button" key={k} aria-pressed={arm === k} onClick={() => setArm(k)}>{titles[k]}</button>)}
    </div>
    <FusionRows study={study} arm={arm} live />
  </details>;
}
