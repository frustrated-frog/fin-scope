import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { PaperPoint, PaperVersion } from './PaperLab';
import { ExecutionTape } from './ExecutionTape';

export function StockExecutionEvidence({
  stock,
  day,
  versions,
  onInspect,
}: {
  stock: { code: string; name: string };
  day?: string;
  versions: PaperVersion[];
  onInspect: (date: string, label: string) => void;
}) {
  const accounts = versions.filter((v) => v.started);
  const [chosen, setChosen] = useState<number>(),
    [request, setRequest] = useState<{ id: number; date: string }>();
  const [result, setResult] = useState<{ points?: PaperPoint[]; error?: string }>();
  const account = accounts.find((v) => v.id === chosen) ?? accounts[0];
  useEffect(() => {
    if (!request) {
      return;
    }
    const ctrl = new AbortController();
    api<{ day: string; points: PaperPoint[] }>(
      '/api/quant/paper/versions/' + request.id + '?day=' + request.date,
      { signal: ctrl.signal }
    )
      .then((v) => {
        if (!ctrl.signal.aborted) {
          setResult({ points: v.day === request.date ? v.points : [] });
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setResult({ error: e.message || '读取模拟信号失败' });
        }
      });
    return () => ctrl.abort();
  }, [request]);
  if (!account) {
    return (
      <section className="qt-pane">
        <header><h5>个股历史信号与成交</h5></header>
        <p className="qt-empty">关联版本尚无模拟账户。</p>
      </section>
    );
  }
  const events =
    result?.points?.flatMap((p) =>
      (p.events ?? []).filter((e) => e.code === stock.code).map((e) => ({ ...e, at: p.at }))
    ) ?? [];
  return (
    <section className="qt-pane">
      <header>
        <h5>个股历史信号与成交</h5>
        <select
          aria-label="个股信号账户"
          value={account.id}
          onChange={(e) => {
            setChosen(Number(e.target.value));
            setRequest(undefined);
            setResult(undefined);
          }}
        >
          {accounts.map((v) => (
            <option key={v.id} value={v.id}>
              #{v.id} · {v.spec.rule.name}
            </option>
          ))}
        </select>
      </header>
      <button
        className="qt-range-action"
        disabled={!day}
        onClick={() => {
          setResult(undefined);
          setRequest({ id: account.id, date: day! });
        }}
      >
        读取 {day} 的模拟记录
      </button>
      {request && (
        <>
          {result?.points && (
            <button
              className="qt-stock-link"
              onClick={() => {
                const fills = events.filter((e) => e.action === '成交');
                const label = fills.length
                  ? '买入 ' +
                    fills.filter((e) => e.side === 'BUY').length +
                    ' / 卖出 ' +
                    fills.filter((e) => e.side === 'SELL').length +
                    ' 笔'
                  : events.length + ' 条信号与检查';
                onInspect(request.date, label);
              }}
            >
              在 K 线定位 {request.date} ↗
            </button>
          )}
          {result?.error ? (
            <p role="alert">{result.error}</p>
          ) : result ? (
            <ExecutionTape events={events} name={() => stock.name} />
          ) : (
            <p role="status">读取该日归档…</p>
          )}
        </>
      )}
    </section>
  );
}
