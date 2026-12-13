import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { ReactionChart } from './ReactionChart';
import { dateTime, type ReactionCalculation, type ReactionSample, signed, statusLabels } from './reactionTypes';

export function ReactionExtended({ sample }: { sample: ReactionSample }) {
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<ReactionCalculation>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!open) {
      return;
    }
    const controller = new AbortController();
    setResult(undefined);
    setError('');
    void api<ReactionCalculation>(`/api/investment-reactions/${sample.id}/extended`, { signal: controller.signal })
      .then(value => {
        if (value.baselineDate !== sample.calculation?.baselineDate || ![11, 16, 21, 26].includes(value.points?.length)
            || ![10, 20].every(day => value.windows?.some(item => item.sessions === day))) {
          throw new Error('时间区间与原记录不符');
        }
        if (!controller.signal.aborted) {
          setResult(value);
        }
      }).catch(reason => {
        if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : '延伸行情读取失败');
        }
      });
    return () => controller.abort();
  }, [sample.id, sample.calculation?.baselineDate, open, attempt]);
  return <details className="io-extended" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>延伸观察 · 10 / 20 个交易日</summary>
    <p>按当前日历与前复权行情单独复算，保留原五日快照。未到期的窗口不估算。</p>
    {error ? <p role="alert">{error} <button onClick={() => setAttempt(value => value + 1)}>重试</button></p>
      : !result ? <p role="status">正在核验交易日历与日线…</p> : <>
        <div className="reaction-window-grid">{result.windows.filter(item => item.sessions > 5).map(item => <article key={item.sessions}>
          <span>T+{item.sessions} · {item.endDate || '到期日待核验'}</span>
          <strong>{item.status === 'READY' ? signed(item.relativeReturnPp, ' pp') : statusLabels[item.status]}</strong>
          <small>个股 {signed(item.stockReturnPct, '%')} / 沪深300 {signed(item.benchmarkReturnPct, '%')}</small>
        </article>)}</div>
        <ReactionChart relative series={[{ label: sample.instrumentName ?? sample.instrumentCode, points: result.points,
          metric: 'relativeReturnPp', color: 'var(--reaction-teal)' }]} />
        <p>{dateTime(result.calculatedAt)} · {result.stockSource} 截至 {result.stockAsOf} / {result.benchmarkSource} 截至 {result.benchmarkAsOf}</p>
        {result.warnings.map((warning, index) => <p key={index}>{warning}</p>)}
      </>}
  </details>;
}
