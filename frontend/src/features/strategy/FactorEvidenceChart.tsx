import { useState } from 'react';
import { api } from '../../shared/api/client';

export function FactorLesson({ path }: {path: string}) {
  const [lesson, setLesson] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function explain() {
    setBusy(true);
    setError('');
    try {
      setLesson(await api<string>(path, {method:'POST'}));
    } catch (err) {
      setError(err instanceof Error ? err.message : '解读暂未生成');
    } finally {
      setBusy(false);
    }
  }
  return <div className="factor-lesson">
    <button type="button" className="quant-record-link" disabled={busy} onClick={explain}>
      {busy ? '正在解读分组结果…' : lesson ? '重新解读' : '让 AI 解读这张图'}</button>
    {lesson && <p>{lesson}</p>}{error && <p role="alert">{error}</p>}
  </div>;
}

export function FactorEvidenceChart({values}: {values: (number | null)[]}) {
  const scale = Math.max(...values.map(x => Math.abs(x ?? 0)), 0.000001);
  if (!values.some(x => x != null && Number.isFinite(x))) {
    return <p>这次检验没有可展示的分组收益。</p>;
  }
  return <figure className="factor-quintiles"><figcaption>按因子值分组的平均收益</figcaption>
    {values.map((value, i) => <div className="factor-quintile" key={i}>
      <span>第 {i+1} 组{i === 0 ? ' · 低' : i === values.length-1 ? ' · 高' : ''}</span>
      <div className="factor-bar-axis"><i data-negative={value != null && value < 0}
        style={{width:Math.abs(value ?? 0)/scale*49+'%'}} /></div>
      <b>{value == null ? '缺失' : (value > 0 ? '+' : '')+(value*100).toFixed(2)+'%'}</b>
    </div>)}
  </figure>;
}
