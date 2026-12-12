import { useState } from 'react';
import { percent } from './OvernightHorizons';
import type { ScanSummary } from './overnightShadowTypes';
import type { OvernightAutomationJob } from './overnightTypes';

const reasons: Record<string, string> = {
  NO_SCAN: '扫描缺失或迟到', SMALL_OVERLAP: '共同证券不足', UNPAIRED_QUOTE: '报价或成交额无法配对',
  NO_MIDPOINT: '缺少有效中间报价', SMALL_COHORT: '可用候选不足',
};
const rate = (value?: number | null) => value == null ? '无样本' : `${(value * 100).toFixed(1)}%`;
const difference = (value?: number | null) => value == null ? '样本不足'
  : `${value > 0 ? '+' : ''}${(value * 100).toFixed(3)}`;

export function ScanRanking({ job, onSelect }: {
  job: OvernightAutomationJob; onSelect: (code: string) => void;
}) {
  const [direction, setDirection] = useState(false);
  const study = job.shadowStudy?.scanPath;
  if (!study) {
    return null;
  }
  const { ranking, direction: estimates } = study.scanPath;
  const rows = direction ? [...estimates.rows].sort((a, b) => b.calibrated - a.calibrated || a.code.localeCompare(b.code)) : ranking;
  const checked = rows.filter(r => r.sameSource).length;
  const controlRank = new Map(study.scanControl.ranking.map((r, i) => [r.reportId, i + 1]));
  return <>
    <div className="overnight-window-filter" role="group" aria-label="尾盘变化排序">
      <button type="button" aria-pressed={!direction} onClick={() => setDirection(false)}>10:00 扣费排名</button>
      <button type="button" aria-pressed={direction} onClick={() => setDirection(true)}>收盘上涨概率</button>
      <span>已配对 {estimates.rows.filter(r => !r.fallback).length} / {estimates.rows.length} 只 · 方向训练 {study.directionFit.days} 日 · 排序训练 {study.rankFit.days} 日</span>
    </div>
    <p>用两轮扫描间的成交额增量占比除以同期共同证券的中位数，得到相对放量倍数。高点取中间报价时已知的日高。资料不足时沿用原概率与原扣费名次。</p>
    {checked > 0 && <p>同源复核覆盖 {checked} 只。复核涨跌及新增成交额占比从中间快照算至最后有效复核，仅作观察，不参与排序。</p>}
    {rows.length ? <table aria-label="尾盘变化明细"><thead><tr>
      <th>排名 / 股票</th><th>上涨概率 · 原 → 修正</th><th>两轮涨跌</th><th>中段后涨跌</th><th>相对前高</th><th>相对放量</th><th>扫描来源</th>
      {checked > 0 && <th>复核涨跌 / 新增额占比</th>}
    </tr></thead><tbody>{rows.map((row, index) => {
      const path = row.path;
      return <tr key={row.reportId}><th><button type="button" onClick={() => onSelect(row.code)}>
        {index + 1}　{job.candidates?.find(c => c.instrumentCode === row.code)?.instrumentName ?? row.code}
      </button><small>{row.code}{!direction && ` · 对照第 ${controlRank.get(row.reportId) ?? '—'} 名`}</small></th>
        <td>{rate(row.original)} → {rate(row.calibrated)}</td>
        {path ? <>
          <td data-change={Math.sign(path.move)}>{percent(path.move)}</td>
          <td data-change={Math.sign(path.lastMove)}>{percent(path.lastMove)}</td>
          <td data-change={Math.sign(path.vsEarlierHigh)}>{percent(path.vsEarlierHigh)}</td>
          <td>{path.turnoverRatio.toFixed(2)} 倍</td>
          <td title={path.observed.map(at => at.slice(11, 19)).join(' → ')}>{new Set(path.sources).size > 1 ? '跨源' : '同源'}</td>
        </> : <td colSpan={5}>{reasons[row.reason ?? ''] ?? '资料不足'} · 沿用原值</td>}
        {checked > 0 && <td>{row.sameSource ? <>
          <span data-change={Math.sign(row.sameSource.move)}>{percent(row.sameSource.move)}</span> / {rate(row.sameSource.turnoverShare)}
          <small>{row.sameSource.start.slice(11, 19)} — {row.sameSource.end.slice(11, 19)}</small>
        </> : '未取得同源报价'}</td>}
      </tr>;
    })}</tbody></table> : <p>当前没有可比较的扣费排名。</p>}
  </>;
}

export function ScanPerformance({ study }: { study: ScanSummary }) {
  const full = study.scanPath;
  const control = study.scanControl;
  if (!study.windows) {
    return <p>等待 14:45 按时冻结的扫描对照。两个目标分别至少需要 8 个训练日，每日 6 条有效样本。</p>;
  }
  return <>
    <div className="on-quality" aria-label="尾盘变化概览">
      <div><small>14:45 · {study.windows} 日 · 扫描配对</small><b>{study.verified} / {study.count} 条</b></div>
      <div><small>两轮来源不同</small><b>{study.mixedSources} 条</b></div>
      <div><small>新增判涨中实际上涨</small><b>{full ? `${full.addedUp} / ${full.added} 条` : '待结算'}</b></div>
      <div><small>取消判涨中实际上涨</small><b>{full ? `${study.droppedUp} / ${study.dropped} 条` : '待结算'}</b></div>
    </div>
    {full && control ? <table aria-label="尾盘变化方向对照"><thead><tr>
      <th>次日收盘 · {full.days} 日</th><th>上涨识别率</th><th>未涨中误报</th><th>判涨中实际上涨</th><th>概率前三上涨占比</th><th>Brier 误差</th>
    </tr></thead><tbody>{([['原预测', full, 'original'], ['去掉变化特征', control, 'shadow'], ['扫描修正', full, 'shadow']] as const)
      .map(([label, d, field]) => <tr key={label}>
        <th>{label}</th><td>{rate(d[`${field}Recall`])} · {d.recallDays} 日</td><td>{rate(d[`${field}FalsePositive`])}</td>
        <td>{rate(d[`${field}Precision`])} · {d[`${field}PrecisionDays`]} 日</td>
        <td>{rate(d[`${field}Top`])} · {d.topDays ?? 0} 日</td><td>{d[field].toFixed(4)}</td>
      </tr>)}</tbody></table> : <p>等待次日收盘方向结算。</p>}
    <p>预测次日收盘是否高于 14:45 参考价，概率 ≥ 50% 计为判涨。分母为零的日期不计，误差越低越好。</p>
    <details className="on-continuation-audit"><summary>扫描口径与回退 · 方向训练 {study.directionFit?.days} 日 / {study.directionFit?.samples} 条 · 排序训练 {study.rankFit?.days} 日 / {study.rankFit?.samples} 条</summary>
      <p>14:20 和 14:40 两轮扫描配合中间市场报价，衡量相对涨跌、放量和回撤。跨来源成交额可能存在口径差异。
        对照组使用相同样本、模型和原预测，只移除尾盘变化特征。每轮至少 50 只共同证券，两个模型分别至少 8 个训练日，每日 6 条。</p>
      {study.sameSourceCount != null && <p>中间报价至决策前的同源复核另有 {study.sameSourceCount} 条，仅作观察。</p>}
      <p>沿用原概率和原扣费名次 · {Object.entries(study.reasons ?? {}).map(([code, count]) => `${reasons[code] ?? '其他'} ${count} 条`).join(' · ') || '无回退'}</p>
    </details>
    <table aria-label="扫描修正扣费收益"><thead><tr>
      <th>次日 10:00 退出</th><th>配对 / 窗口</th><th>原榜</th><th>去掉变化特征</th><th>扫描修正</th><th>胜原榜天数</th><th>去最佳日差额 / 百分点</th>
    </tr></thead><tbody>{study.groups.map(g => <tr key={g.k}>
      <th>前 {g.k} 名</th><td>{g.paired} / {g.windows}</td>
      {[g.original, g.single, g.shadow].map((value, i) => <td key={i} data-change={Math.sign(value ?? 0)}>{value == null ? '待结算' : percent(value)}</td>)}
      <td>{g.beatOriginal ?? '—'} / {g.paired}</td>
      <td data-change={Math.sign(g.withoutBestOriginal ?? 0)}>{difference(g.withoutBestOriginal)}</td>
    </tr>)}</tbody></table>
    <p>按 14:50 开盘价代理入场，收益扣费后按日等权。三组有缺失时整日不计，不补位。末列为剔除改善最大的一天后，相对原榜的日均差额。</p>
  </>;
}
