import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { dateTime, type ReactionSample, type RelatedEvent } from './reactionTypes';

export function ReactionOverlaps({ sample, onOpen, rows, setRows }: {
  sample: ReactionSample;
  onOpen: (id: number) => void;
  rows?: RelatedEvent[];
  setRows: (rows?: RelatedEvent[]) => void;
}) {
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const start = sample.calculation?.baselineDate;
  const end = sample.calculation?.windows.find(window => window.sessions === 5)?.endDate;
  useEffect(() => {
    if (!start || !end) {
      return;
    }
    const controller = new AbortController();
    setRows(undefined);
    setFailed(false);
    void api<RelatedEvent[]>(`/api/investment-reactions/${sample.id}/overlaps`, { signal: controller.signal })
      .then(result => {
        if (!controller.signal.aborted) {
          if (!Array.isArray(result)) {
            throw new Error('同期事件返回异常');
          }
          setRows(result);
        }
      }).catch(() => {
        if (!controller.signal.aborted) {
          setFailed(true);
        }
      });
    return () => controller.abort();
  }, [start, end, sample.id, sample.revision, retry, setRows]);
  if (!start || !end) {
    return <p>缺少完整观察区间，暂无法检查同期事件。</p>;
  }
  if (failed) {
    return <p role="alert">同期事件读取失败 <button onClick={() => setRetry(value => value + 1)}>重试</button></p>;
  }
  if (!rows) {
    return <p role="status">正在核对同期事件…</p>;
  }
  if (!rows.length) {
    return <p className="reaction-note">{start} 至 {end} · 库内未发现同股其他已登记事件</p>;
  }
  return <details className="reaction-overlaps">
    <summary>同期另有 {rows.length === 100 ? '至少 ' : ''}{rows.length} 件同股事件 · 无法单独归因</summary>
    <p>基准日至第 5 个交易日（{start} 至 {end}），按公开时间列出最多 100 件。</p>
    {rows.map(item => <button type="button" key={item.sampleId} onClick={() => onOpen(item.sampleId)}>
      {dateTime(item.publishedAt)} · {item.title}
    </button>)}
  </details>;
}
