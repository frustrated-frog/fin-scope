import { useState } from 'react';
import { isBaselineDirection } from './overnightDirectionPresentation';
import type { OvernightMode, OvernightReport } from './overnightTypes';

const percent = (value?: number) => value == null ? '—' : `${(value * 100).toFixed(1)}%`;
export function OvernightReview({ records, mode, busy, onSettle, onSelect }: {
  records: OvernightReport[]; mode: OvernightMode; busy: boolean; onSettle: () => void; onSelect: (report: OvernightReport) => void;
}) {
  const [query, setQuery] = useState('');
  const [cutoff, setCutoff] = useState('');
  const [date, setDate] = useState('');
  const [evidence, setEvidence] = useState('FORWARD');
  const scoped = records.filter(item => item.mode === mode && item.evidenceKind === evidence);
  const dates = [...new Set(scoped.map(item => item.signalDate))].sort().reverse();
  const selectedDate = dates.includes(date) ? date : '';
  const choices = [...new Set(scoped.map(r => r.cutoff))].sort();
  const slot = choices.includes(cutoff) ? cutoff : '';
  const filtered = scoped.filter(item => (!selectedDate || item.signalDate === selectedDate)
    && (!slot || item.cutoff === slot) && item.instrumentCode.includes(query.trim().toUpperCase()));
  return <section className="overnight-review" aria-label="两类预测独立档案">
    <div className="overnight-review-filters"><label>记录范围<select value={evidence} onChange={event => { setEvidence(event.target.value); setDate(''); setCutoff(''); }}><option value="FORWARD">真实前瞻</option><option value="RETROSPECTIVE">历史回顾</option></select></label>
      <label>信号日期<select value={selectedDate} onChange={event => setDate(event.target.value)}><option value="">全部日期</option>{dates.map(day => <option key={day} value={day}>{day}</option>)}</select></label>
      <label>判断窗口<select value={slot} onChange={event => setCutoff(event.target.value)}><option value="">全部时点</option>
        {choices.map(time => <option key={time}>{time}</option>)}</select></label>
      <label>证券代码<input type="search" placeholder="搜索代码" value={query} onChange={event => setQuery(event.target.value)} /></label>
      <button type="button" onClick={onSettle} disabled={busy || !scoped.length}>{busy ? '读取到期行情…' : '更新到期结果'}</button></div>
    <p>最近 50 份档案中，当前场景与范围共 {scoped.length} 份，筛选后 {filtered.length} 份。</p>
    {!!filtered.length && <div className="on-review-head"><span>证券 / 判断时间</span><span>口径</span><span>上涨概率</span><span>次日收盘涨跌</span><span>方向核验</span></div>}
    {!filtered.length && <div className="overnight-quiet-state"><h4>{scoped.length ? '没有匹配的档案' : '这个范围还没有档案'}</h4>
      {scoped.length ? <button type="button" onClick={() => { setDate(''); setCutoff(''); setQuery(''); }}>清空筛选</button>
        : <p>自动研判形成有效结果后会在这里留档。历史回顾与真实前瞻分别展示。</p>}</div>}
    <div className="overnight-review-list">{filtered.map(item => {
      const direction = item.closeDirection;
      const actual = item.outcome?.closeDirection;
      const probability = direction?.upProbability;
      const actualReturn = probability != null && actual?.status === 'SETTLED' ? actual.actualReturn : undefined;
      const correct = probability != null && actual?.status === 'SETTLED' ? actual.correct : undefined;
      const baseline = isBaselineDirection(direction);
      const targetLabel = direction?.target === 'NEXT_SESSION_CLOSE_VS_DECISION_PRICE'
        ? `相对 ${item.cutoff} 参考价` : direction ? '旧版 · 相对当日收盘' : '未记录涨跌预测';
      return <button type="button" className="overnight-review-row" key={item.id ?? `${item.instrumentCode}-${item.signalDate}-${item.cutoff}`} onClick={() => onSelect(item)}>
        <span><b>{item.instrumentCode}</b><small>{item.signalDate} · {item.cutoff}</small></span>
        <span><small>{targetLabel}</small>{item.jointResearch?.cohort === 'QUANT_POOL' && <small>量化扩展池</small>}</span>
        <span><strong>{percent(probability)}</strong>{baseline && <small>历史上涨比例</small>}</span>
        <span><strong data-change={Math.sign(actualReturn ?? 0)}>{actualReturn != null ? (actualReturn > 0 ? '+' : '') + percent(actualReturn) : !direction ? '未记录该目标' : '待核验'}</strong></span>
        <span className="overnight-review-verdict" data-correct={correct}>{correct != null ? correct ? '方向命中' : '方向未命中' : probability == null ? '预测缺失' : '等待结果'}<small>↗</small></span>
      </button>;
    })}</div>
    <p className="overnight-review-note">新版比较次日收盘与判断时参考价。旧版记录单独标明口径，不混入新版命中率；未记录涨跌预测的档案保留空缺。</p>
  </section>;
}
