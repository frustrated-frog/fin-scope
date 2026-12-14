import { useState } from 'react';
import { signed } from './reactionTypes';
import { tone } from './reactionBoardModel';
import type { Study, StudyOptions } from './opportunityModel';

type Props = {
  value?: Study;
  options: StudyOptions;
  onChange: (options: StudyOptions) => void;
  error: string;
  onRetry: () => void;
  onOpen: (id: number) => void;
};

export function OpportunityHistory({ value, options, onChange, error, onRetry, onOpen }: Props) {
  const [chosen, setChosen] = useState('');
  function update(next: Partial<StudyOptions>) {
    setChosen('');
    onChange({ ...options, ...next });
  }
  const days = value?.daily.slice().reverse() ?? [];
  const day = days.find(row => row.entryDate === chosen) ?? days[days.length - 1];
  const peak = Math.max(.01, ...days.flatMap(row => [Math.abs(row.fullPp), Math.abs(row.netPp)]));
  return <section className="op-panel op-history" aria-label="同类事件历史检验">
    <header><h4>首日收盘后，还剩多少相对表现？</h4><small>同类披露 · 日线估算</small></header>
    <div className="op-controls">
      <label>首日 <select value={options.afternoon ? 'late' : 'open'} aria-label="首日信息截止"
        onChange={event => update({ afternoon: event.target.value === 'late' })}>
        <option value="open">09:30 前已知</option><option value="late">14:45 前已知</option>
      </select></label>
      <label>至 <select aria-label="结束窗口" value={options.exit} onChange={event => update({ exit: Number(event.target.value) })}>
        <option value="3">T+3 收盘</option><option value="5">T+5 收盘</option>
      </select></label>
      <label>往返 <select aria-label="假设往返成本" value={options.costBp} onChange={event => update({ costBp: Number(event.target.value) })}>
        {[0, 10, 20, 30, 50, 100].map(bp => <option value={bp} key={bp}>{bp} bp</option>)}
      </select></label>
      <label><input type="checkbox" checked={options.isolated} onChange={event => update({ isolated: event.target.checked })} />剔除同股共现</label>
    </div>
    {error ? <p role="alert">{error} <button onClick={onRetry}>重试对照</button></p>
      : !value ? <p role="status">核对历史登记、行情和收盘时点…</p> : <>
        <p className="op-cut">{value.from} 至本条公开前 · {value.included} 个股票样本 / {value.dates} 个首日等权 · 沪深300</p>
        {value.dates < 3 || value.meanNetPp == null || !day
          ? <p className="op-warn">完整样本覆盖不足 3 个首日，暂不展示收益分布。</p> : <>
            <div className="op-metrics">
              <div>全窗口未扣费<b data-sign={tone(value.meanFullPp)}>{signed(value.meanFullPp, ' pp')}</b></div>
              <div>首日后扣费均值<b data-sign={tone(value.meanNetPp)}>{signed(value.meanNetPp, ' pp')}</b></div>
              <div>扣费中位数<b data-sign={tone(value.medianNetPp)}>{signed(value.medianNetPp, ' pp')}</b></div>
              <div>跑赢天数<b>{value.positiveDates} / {value.dates}</b></div>
            </div>
            <div className="op-key"><span>全窗口未扣费</span><span>首日后扣费</span>
              <small>均值拆分 · 个股 {signed(value.meanNetPct, '%')} / 基准 {signed(value.meanIndexPct, '%')}</small></div>
            <div className="op-chart-wrap">
              <div className="op-chart" style={{ minWidth: days.length * 8 }} role="group" aria-label="逐日相对收益对照">
                {days.map(row => {
                  const description = `${row.entryDate} · 全窗口 ${signed(row.fullPp, ' pp')} · 首日后扣费 ${signed(row.netPp, ' pp')}`;
                  return <button type="button" title={description} aria-label={description} key={row.entryDate}
                    aria-pressed={day.entryDate === row.entryDate} onClick={() => setChosen(row.entryDate)}>
                    {[row.fullPp, row.netPp].map((point, index) =>
                      <i key={index} data-sign={tone(point)} style={{ height: Math.abs(point) / peak * 46 + '%',
                        bottom: point < 0 ? 'auto' : '50%', top: point < 0 ? '50%' : 'auto' }} />)}
                  </button>;
                })}
              </div>
            </div>
            <div className="op-axis"><time>{days[0].entryDate}</time><span>±{peak.toFixed(2)} pp · 选取柱组查看当日样本</span><time>{days[days.length - 1].entryDate}</time></div>
            <div className="op-day">
              <span>{day.entryDate} → {day.exitDate.slice(5)} · {day.samples} 只 · 全窗口 {signed(day.fullPp, ' pp')} · 首日后扣费 <b data-sign={tone(day.netPp)}>{signed(day.netPp, ' pp')}</b></span>
              <div>{day.examples.map(item => <button key={item.id} onClick={() => onOpen(item.id)}
                title={`个股扣费 ${signed(item.netPct, '%')}，相对沪深300 ${signed(item.netPp, ' pp')}`}>
                {item.name || item.code} <span data-sign={tone(item.netPp)}>{signed(item.netPp, ' pp')}</span> ↗
              </button>)}{day.samples > day.examples.length && <small>按披露时间列前 5 只</small>}</div>
            </div>
          </>}
        <details className="op-method">
          <summary>样本核对 · 候选 {value.total}　合并 {value.repeats}　迟到或补录 {value.late}　共现剔除 {value.mixed}　未到期 {value.pending}　缺失 {value.missing}</summary>
          <p>取本条公开前 180 天同子类，排除同来源和已识别的同一事项。按公开时间保留同股同事项首条，再检查公开、捕获、登记均早于首日选定时点，剔除补录。同股同首日只计一次。可剔除截止前已知、首日相同的其他事项。</p>
          <p>仅用目标公开前已收盘的配对样本。全窗口从基准日收盘算起，不扣费。首日后从 T+1 收盘重新计算个股及沪深300收益，个股扣除假设往返成本后减去指数收益。1 bp = 0.01 个百分点。相同首日先等权，再按首日等权。</p>
          <p>采用现存前复权档案，未还原后续行情和分类修订。相邻日期可能重叠，未模拟整手、涨跌停、成交量和实际滑点。统计仅描述同类披露，不代表当前筛选组合或真实成交。</p>
        </details>
      </>}
  </section>;
}
