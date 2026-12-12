import { useState } from 'react';
import { LiveFusion } from './OvernightPoolFusion';
import { EnvironmentRows } from './OvernightPoolEnvironment';
import { percent } from './OvernightHorizons';
import { poolMissing } from './overnightPoolPresentation';
import type { RiskDay, RiskSummary } from './overnightPoolTypes';
import './OvernightPoolRisk.css';

const names = { base: '原名单', upOnly: '仅看大涨', balanced: '兼顾大跌' } as const;
const lists = Object.keys(names) as Array<keyof typeof names>;
const flags = { overheated: '涨幅偏高', fade: '冲高回落', stall: '放量滞涨' };
const rate = (v?: number) => v == null ? '样本不足' : `${(v * 100).toFixed(1)}%`;
const points = (v: number) => `${v > 0 ? '+' : ''}${(v * 100).toFixed(3)}`;

export function RiskQuality({ study }: { study: RiskSummary }) {
  const { comparison: c, errors: e, days } = study;
  const period = days.length ? `${days[days.length - 1].day.slice(5)} 至 ${days[0].day.slice(5)}` : '暂无有效窗口';
  return <div className="on-quality" aria-label="涨跌风险概览">
    <div><small>{period} · 完整配对 / 已预测</small><b>{c.paired} / {c.windows} 日</b></div>
    <div><small>候选概率核验 · 按日等权</small><b>{e ? `${e.days} 日 / ${e.count} 条` : '等待核验'}</b></div>
    <div><small>大涨 Brier · 历史比例 → 模型</small><b>{e ? <>{e.upPrior.toFixed(4)} <i>→</i> <em>{e.up.toFixed(4)}</em></> : '等待核验'}</b></div>
    <div><small>大跌 Brier · 历史比例 → 模型</small><b>{e ? <>{e.downPrior.toFixed(4)} <i>→</i> <em>{e.down.toFixed(4)}</em></> : '等待核验'}</b></div>
  </div>;
}

function RiskComparison({ study, threshold }: { study: RiskSummary; threshold: string }) {
  const { comparison: c, status } = study;
  return <>
    <p>次日涨幅或跌幅达到 {threshold} 分别记为大涨或大跌。Brier 误差越小越好，核验范围为强势股和原名单。训练至少 {study.minimumDays} 日，每日至少 {study.minimumNames} 条。
      未达训练条件 {status.INSUFFICIENT ?? 0} 日，输入迟到 {status.LATE_INPUT ?? 0} 日，缺少有效冻结 {status.NOT_FROZEN ?? 0} 日。</p>
    {c.paired ? <><table aria-label="三组名单换股得失">
      <thead><tr><th>同名额对照</th><th>换股 / 条</th><th>大涨 / 条</th><th>错过 / 新增大涨</th>
        <th>大跌 / 条</th><th>避开 / 新增大跌</th><th>日均涨跌幅</th></tr></thead>
      <tbody>{lists.map(key => {
        const arm = c[key];
        if (!arm) {
          return null;
        }
        return <tr key={key}><th>{names[key]}</th><td>{key === 'base' ? '基准' : arm.changed}</td>
          <td data-change="1">{arm.up}</td><td>{key === 'base' ? '—' : `${arm.lostUp} / ${arm.addedUp}`}</td>
          <td data-change="-1">{arm.down}</td><td>{key === 'base' ? '—' : `${arm.avoidedDown} / ${arm.addedDown}`}</td>
          <td data-change={Math.sign(arm.mean)}>{percent(arm.mean)}</td></tr>;
      })}</tbody>
    </table>
      <p>仅统计三份名单均已核验的日期。换股得失与原名单比较。兼顾大跌组去掉改善最大的一天后，
        {c.withoutBest == null ? '剩余样本不足。' : `日均差额为 ${points(c.withoutBest)} 个百分点。`} 结果仅供实验对照。</p>
    </> : <p>暂无三份名单均已核验的窗口。{study.days.length
      ? '缺价不补位，可在下方查看逐股核验状态。' : '本组尚无有效预测，仅展示已核验的信号统计。'}</p>}
  </>;
}

function SignalRates({ study }: { study: RiskSummary }) {
  return <details className="on-continuation-audit" open={!study.days.length}>
    <summary>查看涨幅偏高、冲高回落与放量滞涨 · 全期强势股</summary>
    <p>包含模型训练前的记录。只有同日同时存在触发和未触发的强势股才比较，按日等权。无数据的记录不进入任一组。</p>
    <table aria-label="信号触发与次日表现"><thead><tr><th>信号</th><th>触发 / 已知</th><th>未知 / 条</th><th>共同日</th>
      <th>大涨比例 · 触发 / 未触发</th><th>大跌比例 · 触发 / 未触发</th></tr></thead>
      <tbody>{study.signals.map(s => <tr key={s.name}><th>{flags[s.name]}</th><td>{s.positive} / {s.known}</td>
        <td>{s.unknown}</td><td>{s.days}</td>{(['up', 'down'] as const).map(k =>
          <td key={k}>{s.hit && s.other ? `${rate(s.hit[k])} / ${rate(s.other[k])}` : '样本不足'}</td>)}</tr>)}</tbody>
    </table>
    <p>涨幅偏高指扫描涨幅达到 8%，创业板为 16%。冲高回落指距离已知日高回落至少 2%。
      放量滞涨优先看同源两轮扫描，新增成交额占比达到共同股票中位数的 1.5 倍且涨幅不超过 0.2%。
      没有配对时，改看量比至少 2 且当日涨幅不超过 2%。缺少量比和配对则标记未知。</p>
  </details>;
}

function RiskRows({ day, threshold, live = false }: { day: RiskDay; threshold: string; live?: boolean }) {
  const [arm, setArm] = useState<keyof typeof names>('balanced');
  const rows = day.rows.filter(r => r[arm] != null).sort((a, b) => a[arm]! - b[arm]!);
  return <>
    <div className="overnight-window-filter" role="group" aria-label="切换风险名单">
      {lists.map(k => <button type="button" key={k} aria-pressed={arm === k} onClick={() => setArm(k)}>{names[k]}</button>)}
      <span>取数 {day.asOf.slice(11, 16)} · 训练 {day.trainingDays} 日 / {day.samples} 条 · 标签截至 {day.trainingThrough}</span>
    </div>
    <p>兼顾大跌按大涨概率减大跌概率排序，分散观察名额固定。概率针对次日收盘相对当日收盘涨跌至少 {threshold}，剩余概率为两者之间。</p>
    <table aria-label="逐股大涨与大跌概率" className="on-risk-rows">
      <thead><tr><th>顺位 / 证券</th><th>原名单</th><th>大跌概率</th><th>大涨概率</th>
        <th>概率差 / 百分点</th><th>扫描涨跌</th><th>距高点</th><th>量能</th><th>风险信号</th>{!live && <th>次日实际</th>}</tr></thead>
      <tbody>{rows.map(r => {
        const s = r.signals;
        const signals = [s.overheated && '涨幅偏高', s.fade && '冲高回落', s.stall && '放量滞涨'].filter(Boolean);
        const reason = poolMissing[r.missing ?? ''] ?? '缺少行情';
        return <tr key={r.code}>
          <th>{r[arm]}　{r.name}<small>{r.code}</small></th>
          <td>{r.fixed ? '固定观察' : r.base ?? '新入选'}</td>
          <td><span className="on-risk-meter" data-change="-1"><i style={{ width: rate(r.down) }} />{rate(r.down)}</span></td>
          <td><span className="on-risk-meter" data-change="1"><i style={{ width: rate(r.up) }} />{rate(r.up)}</span></td>
          <td data-change={Math.sign(r.up - r.down)}>{points(r.up - r.down)}</td>
          <td data-change={Math.sign(s.change)}>{percent(s.change)}</td>
          <td>{s.drawdown == null ? '缺快照' : percent(-s.drawdown)}</td>
          <td>{s.multiple != null ? `增量 ${s.multiple.toFixed(2)} 倍` : s.volumeRatio != null ? `量比 ${s.volumeRatio.toFixed(2)}` : '未取得'}</td>
          <td>{signals.join(' · ') || (s.stall == null || s.fade == null ? '部分未知' : '未触发')}</td>
          {!live && <td data-change={Math.sign(r.return ?? 0)}>{r.return == null ? reason : percent(r.return)}</td>}
        </tr>;
      })}</tbody>
    </table>
  </>;
}

export function PoolRiskReview({ study, threshold }: { study: RiskSummary; threshold: string }) {
  const [date, setDate] = useState('');
  const day = study.days.find(d => d.day === date) ?? study.days[0];
  return <>
    <RiskComparison study={study} threshold={threshold} />
    <SignalRates study={study} />
    {day && <>
      <div className="on-risk-day"><b>逐股概率</b>
        <select aria-label="风险预测日期" value={day.day} onChange={e => setDate(e.target.value)}>
          {study.days.map(d => <option value={d.day} key={d.day}>{d.day}</option>)}
        </select>
        <small>目标日 {day.target ?? '日历未覆盖'} · {day.marketAt ? `行情快照 ${day.marketAt.slice(11, 19)}` : '无有效市场快照'}</small>
      </div>
      <RiskRows day={day} threshold={threshold} />
    </>}
  </>;
}

export function LivePoolRisk({ day, cutoff }: { day: RiskDay; cutoff: string }) {
  return <details className="overnight-factor-panel on-live-risk">
    <summary>{day.day} {cutoff} · 涨跌风险实验 · 前向冻结名单 · 目标日 {day.target ?? '日历未覆盖'}</summary>
    <RiskRows day={day} threshold="3%" live />
    {day.fusion && <LiveFusion study={day.fusion} />}
    {day.adaptive && <details className="on-continuation-audit">
      <summary>查看市场、行业与上一交易日资金对照</summary>
      <EnvironmentRows day={day} study={day.adaptive} live />
    </details>}
  </details>;
}
