import { useMemo, useState } from 'react';
import { downloadAnnualRisk } from './annualRiskCsv';
import type { StartingMode } from './annualWindowReturns';
import { combinedRisk, compareRisk, riskModes as modes, type AnnualRisk } from './annualRiskReport';
import { periods, type Era, type IncomeReport } from './incomeReport';
import { pct, signed, tone } from './longHorizonReport';
import { ParticipationRibbon } from './ParticipationRibbon';
import { rules, scenarios, type Participation } from './participationReport';

const metrics = { protection: '回撤改善', profit: '收益差' };
const original = 'BALANCED';
type Metric = keyof typeof metrics;
type Props = { data: Participation; risk: AnnualRisk; era: Era; report: IncomeReport };

export function ParticipationRisk({ data, risk, era, report }: Props) {
  const [cost, setCost] = useState('base');
  const [mode, setMode] = useState<StartingMode>('carry');
  const [rule, setRule] = useState('STATIC');
  const [date, setDate] = useState('');
  const [metric, setMetric] = useState<Metric>('protection');
  const { windows } = data.parts[era];
  const group = risk.parts[era][cost][mode];
  const table = useMemo(() => Object.fromEntries(Object.keys(rules).map(k => [k, compareRisk(group, k)])), [group]);
  const { all, clean } = useMemo(() => combinedRisk(risk, cost, mode, rule), [risk, cost, mode, rule]);
  const { gaps } = table[rule];
  const values = gaps.map(g => g[metric]);
  const low = values.indexOf(Math.min(...values));
  const high = values.indexOf(Math.max(...values));
  const found = windows.findIndex(w => w.start === date);
  const selected = found < 0 ? windows.length - 1 : found;
  const row = windows[selected];
  const gap = gaps[selected];
  const { improved } = gap;
  const count = all.count * Object.keys(rules).length * Object.keys(modes).length * Object.keys(scenarios).length;
  const fund = periods[era].fund;
  const bars = windows.map((w, i) => ({
    date: w.start, value: values[i], matched: !gaps[i].pending,
    label: w.start + ' 至 ' + w.end + ' ' + metrics[metric] + ' ' + signed(values[i]) + ' 点' +
      (gaps[i].pending ? ' 待核' : ''),
  }));
  return <>
    <section className="lh-panel lh-q-table lh-part-table">
      <header><h4>滚动一年 · {windows.length} 个起点</h4>
        <div className="lh-mode" aria-label="年度回撤交易情景" role="group">
          {Object.entries(scenarios).map(([k, label]) =>
            <button key={k} type="button" aria-pressed={cost === k} onClick={() => setCost(k)}>{label}</button>)}
        </div>
        <div className="lh-mode">
          {(Object.keys(modes) as StartingMode[]).map(k =>
            <button key={k} type="button" aria-pressed={mode === k} onClick={() => setMode(k)}>{modes[k]}</button>)}
        </div>
        <button type="button" title="导出三段历史的全部规则、交易情景和起步方式"
          onClick={() => downloadAnnualRisk({ data, risk, report })}>导出全部 {count.toLocaleString('zh-CN')} 条 CSV</button>
      </header>
      <table aria-label="六组年度收益与最大回撤的配对比较">
        <thead><tr><th>选择对照</th><th>收益中位</th><th>亏损次数</th><th>回撤中位</th><th>最深回撤</th>
          <th>回撤缩小</th><th>收益更高</th><th>同时改善</th><th>待核窗口</th></tr></thead>
        <tbody>{Object.entries(rules).map(([k, label]) => {
          const v = table[k];
          return <tr key={k} data-active={rule === k}>
            <th scope="row">{k === original ? label : <button type="button" aria-pressed={rule === k}
              onClick={() => setRule(k)}>{label}</button>}</th>
            <td className={tone(v.medianReturn)}>{pct(v.medianReturn)}</td><td>{v.losses}</td>
            <td className={tone(v.medianDrawdown)}>{pct(v.medianDrawdown)}</td>
            <td className={tone(v.worst)}>{pct(v.worst)}</td>
            {[v.protectedCount, v.higher, v.both].map((x, i) => <td key={i}>{k === original ? '基准' : x}</td>)}
            <td className={v.flagged ? 'lh-warn' : ''}>{v.flagged}</td>
          </tr>;
        })}</tbody>
      </table>
      <p>在同一情景、起点和起步方式下逐一对比原三项等权。回撤以期初前收权益为起点，在窗口内重新计算高点。次数包含待核窗口，两边任一有标记即列为待核。</p>
    </section>
    <div className="lh-pair lh-annual-risk">
      <section className="lh-panel lh-q-table lh-month-detail">
        <header><h4>{rules[rule]} · 相对原组 / 点</h4>
          <div className="lh-mode">{(Object.keys(metrics) as Metric[]).map(k =>
            <button key={k} type="button" aria-pressed={metric === k} onClick={() => setMetric(k)}>{metrics[k]}</button>)}
          </div>
        </header>
        <ParticipationRibbon label="各年度窗口相对原组的差额" bars={bars} selected={selected}
          choose={i => setDate(windows[i].start)} />
        <div className="lh-picker">
          <small>起点</small>
          <select aria-label="年度回撤窗口起点" value={row.start} onChange={e => setDate(e.target.value)}>
            {windows.map(w => <option key={w.start} value={w.start}>{w.start}</option>)}
          </select>
          <div className="lh-mode">
            <button type="button" onClick={() => setDate(windows[low].start)}>最低值</button>
            <button type="button" onClick={() => setDate(windows[high].start)}>最高值</button>
          </div>
          <small>淡色为待核窗口</small>
        </div>
      </section>
      <section className="lh-panel lh-q-table lh-part-table">
        <header><h4>{row.start} 至 {row.end}</h4>
          <span>{scenarios[cost]} · {modes[mode]}</span></header>
        <table aria-label="所选年度回撤和收益对照">
          <thead><tr><th>年度账户</th><th>净收益</th><th>最大回撤</th><th>标记</th></tr></thead>
          <tbody>{[rule, original].map(k => {
            const path = group[k];
            return <tr key={k}><th scope="row">{rules[k]}</th>
              <td className={tone(path.net[selected])}>{pct(path.net[selected])}</td>
              <td className={tone(path.drawdown[selected])}>{pct(path.drawdown[selected])}</td>
              <td className={path.flagged[selected] ? 'lh-warn' : ''}>{path.flagged[selected] ? '待核' : '无'}</td>
            </tr>;
          })}
          <tr data-main="true"><th scope="row">比原组 / 点</th>
            <td className={tone(gap.profit)}>{signed(gap.profit)}</td>
            <td className={tone(gap.protection)}>{signed(gap.protection)}</td>
            <td className={improved && gap.losing ? 'lh-warn' : ''}>
              {improved ? gap.losing ? '改善仍亏损' : '同时改善' : '未同时改善'}</td></tr></tbody>
        </table>
        <p>同期沪深 300 {pct(row.carry.nets['000300'])}，{fund} {pct(row.carry.nets[fund])}。回撤差为正表示回撤缩小。</p>
      </section>
    </div>
    <section className="lh-panel lh-style-note" aria-label="三段配对窗口的回撤代价">
      <strong>三段合计 · {rules[rule]}</strong>
      <span>回撤缩小 <b>{all.protectedCount} / {all.count}</b>，同时改善 <b>{all.both}</b> 次，
        其中 <b>{all.stillLosing}</b> 次仍亏损。</span>
      <span>两边均无标记时，{clean.count ? <>回撤缩小 <b>{clean.protectedCount} / {clean.count}</b>，
        同时改善 <b>{clean.both}</b> 次，其中 <b>{clean.stillLosing}</b> 次仍亏损。</> : '没有可比窗口。'}</span>
      <span>标记涵盖期初或期末缺价、长期缺价、减记和未核权益。窗口重叠，仅作历史描述。</span>
    </section>
  </>;
}
