import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import type { AlphaAccount } from './alphaCatalog';
import type { PaperVersion } from './PaperLab';
import type { LedgerReport } from './PerformanceLedger';
import { ledgerCurve, amount } from './deskPerformance';
import { TerminalSeries } from './TerminalSeries';

type Point = { day: string; equity: number; benchmark: number | null };
export function alignForward(left: Point[], right: Point[]) {
  const other = new Map(right.filter((p) => p.benchmark != null && p.benchmark > 0).map((p) => [p.day, p]));
  const common = left.filter((p) => p.benchmark != null && p.benchmark > 0 && other.has(p.day));
  const b = common.map((p) => other.get(p.day)!);
  const excess = (list: Point[]) =>
    list.map((p) => 100 * (p.equity / list[0].equity - p.benchmark! / list[0].benchmark!));
  return { days: common.map((p) => p.day), left: excess(common), right: excess(b) };
}
export function ForwardExcess({ regular, research, preferredPair = [] }: {
  regular: PaperVersion[]; research: AlphaAccount[]; preferredPair?: PaperVersion[];
}) {
  const options = [
    ...research.map((a) => ({ id: a.id, name: a.title })),
    ...regular.map((v) => ({ id: String(v.id), name: '#' + v.id + ' ' + v.spec.rule.name })),
  ];
  const [a, setA] = useState(''),
    [b, setB] = useState(''),
    [open, expand] = useState(false),
    [cursor, pick] = useState(-1);
  const pairKey = preferredPair.map(v => v.id).join(',');
  useEffect(() => {
    setA('');
    setB('');
    pick(-1);
  }, [pairKey]);
  const left = options.find((o) => o.id === a) ?? options.find(o => o.id === String(preferredPair[0]?.id)) ?? options[0];
  const others = options.filter((o) => o.id !== left?.id);
  const right = others.find((o) => o.id === b) ?? others.find(o => o.id === String(preferredPair[1]?.id)) ?? others[0];
  const [normal, setNormal] = useState<Record<string, Point[]>>({});
  const [error, fail] = useState('');
  useEffect(() => {
    if (!open) {
      return;
    }
    const ctrl = new AbortController();
    fail('');
    setNormal({});
    async function read(id: string) {
      const r = await api<LedgerReport>(
        '/api/quant/paper/versions/' + id + '/performance-ledger?source=FORWARD',
        { signal: ctrl.signal },
      );
      return [
        id,
        r.state === 'READY'
          ? ledgerCurve(r).map((p) => ({ day: p.at, equity: p.equity, benchmark: p.benchmark }))
          : [],
      ] as const;
    }
    Promise.all([left?.id, right?.id].filter((id): id is string => !!id && /^\d+$/.test(id)).map(read))
      .then((rows) => {
        if (!ctrl.signal.aborted) {
          setNormal(Object.fromEntries(rows));
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(String(e));
        }
      });
    return () => ctrl.abort();
  }, [open, left?.id, right?.id]);
  function curve(id?: string) {
    return (
      research
        .find((s) => s.id === id)
        ?.curve.map((p) => ({ day: p.day, equity: 1 + p.net, benchmark: p.index == null || p.stale?.length || p.rights?.length ? null : 1 + p.index })) ??
      normal[id ?? ''] ??
      []
    );
  }
  const chart = alignForward(curve(left?.id), curve(right?.id));
  return (
    <details className="rw-disclosure" onToggle={(e) => expand(e.currentTarget.open)}>
      <summary>
        <span>开户后超额收益对照 · 沪深 300</span>
        {left && right && (
          <span className="pa-excess-preview">
            {left.name} vs {right.name}
          </span>
        )}
      </summary>
      {open && (
        <div className="rw-body">
          <div className="rw-tools">
            {[left, right].map((v, i) => (
              <label key={i}>
                {i ? '对照账户　' : '主账户　'}
                <select
                  aria-label={i ? '对照账户' : '主账户'}
                  value={v?.id ?? ''}
                  onChange={(e) => {
                    (i ? setB : setA)(e.target.value);
                    pick(-1);
                  }}
                >
                  {(i ? others : options).map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          {error ? (
            <p role="alert">{error}</p>
          ) : chart.days.length < 2 ? (
            <p>两账户至少需要两个共同收盘日，尚不能比较这个区间。</p>
          ) : (
            <TerminalSeries
              title="共同区间累计超额"
              labels={chart.days}
              selected={cursor < 0 ? chart.days.length - 1 : cursor}
              onPick={pick}
              format={(n) => amount(n, true) + ' pp'}
              height={170}
              baseline={0}
              lines={[
                { name: left.name, color: '#5be0cf', values: chart.left },
                { name: right.name, color: '#f5b84c', values: chart.right },
              ]}
            />
          )}
          <p>各账户与同期沪深 300 从第一个共同收盘日重新起算，差值以百分点表示，仅比较前向收益。</p>
        </div>
      )}
    </details>
  );
}
