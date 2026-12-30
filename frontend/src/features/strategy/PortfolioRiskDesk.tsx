import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { AccountPortfolioRisk } from './AccountPortfolioRisk';
import type { PaperPoint, PaperVersion } from './PaperLab';
import './PortfolioRiskDesk.css';
import './PortfolioRiskCommand.css';

interface Snapshot {
  day: string;
  days: string[];
  points: PaperPoint[];
  daily: { at: string; equity: number }[];
  stockNames?: Record<string, string>;
}

export function PortfolioRiskDesk({
  accounts,
  preferred,
  loading,
  error,
  open,
}: {
  accounts: PaperVersion[];
  preferred?: number;
  loading: boolean;
  error: string;
  open: (id: number, day?: string) => void;
}) {
  const [chosen, setChosen] = useState(
    () => Number(new URLSearchParams(location.search).get('riskAccount')) || preferred
  );
  const [day, setDay] = useState(() => new URLSearchParams(location.search).get('riskDay') ?? '');
  const account =
    accounts.find((a) => a.id === chosen) ??
    accounts.find((a) => Object.keys(a.book?.positions ?? {}).length) ??
    accounts[0];
  const id = account?.id,
    tick = account?.book?.last;
  const [snapshot, setSnapshot] = useState<{ id: number; day: string; value: Snapshot }>();
  useEffect(() => {
    if (!id) {
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.set('riskAccount', String(id));
    if (day) {
      url.searchParams.set('riskDay', day);
    } else {
      url.searchParams.delete('riskDay');
    }
    window.history.replaceState(window.history.state, '', url);
  }, [id, day]);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    if (!id) {
      return;
    }
    const controller = new AbortController();
    setNotice('');
    api<Snapshot>('/api/quant/paper/versions/' + id + (day ? '?day=' + day : ''), {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) {
          setSnapshot({ id, day, value });
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setNotice(e.message || '逐笔记录读取失败');
        }
      });
    return () => controller.abort();
  }, [id, tick, day]);
  if (!account) {
    return <p role="status">{error || (loading ? '正在读取模拟账户…' : '当前没有已启动的模拟账户。')}</p>;
  }
  const data = snapshot?.id === account.id && snapshot.day === day ? snapshot.value : undefined;
  const dates = data?.days ?? [],
    selected = day || data?.day || tick?.slice(0, 10) || '';
  return (
    <section className="qt-terminal risk-desk">
      <header className="qt-controls">
        <div className="pr-desk-brand">
          <span className="pr-kicker">PORTFOLIO RISK</span>
          <h4><i className="risk-scope-icon" aria-hidden="true" />账户持仓风险</h4>
        </div>
        <div className="pr-desk-controls">
          <label>
            <span>模拟账户</span>
            <select
              aria-label="风险分析账户"
              title={account.spec.rule.name}
              value={account.id}
              onChange={(e) => {
                setChosen(Number(e.target.value));
                setDay('');
              }}
            >
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  #{a.id} · {a.spec.rule.name}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={() => open(account.id, selected)}>查看该日执行 ↗</button>
        </div>
      </header>
      {notice && <div className="pr-alert-card" role="alert"><div className="pr-alert-copy"><strong>账户快照读取提示</strong><small>{notice}</small></div></div>}
      <AccountPortfolioRisk
        snapshot={data}
        key={account.id}
        terminal
        version={account.id}
        day={selected}
        days={dates}
        tick={tick}
        onDay={setDay}
        name={(c) => data?.stockNames?.[c] || '名称待补'}
        recipe={account.spec.rule.kind === 'python' ? account.spec.rule.recipe : undefined}
        openDay={(d) => open(account.id, d)}
      />
    </section>
  );
}
