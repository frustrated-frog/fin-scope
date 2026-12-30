import { useEffect, useState } from 'react';
import type { PaperVersion } from './PaperLab';
import { api } from '../../shared/api/client';
import { CapitalManagement, type CapitalRun } from './CapitalManagement';
import { DeskStudy } from './DeskStudy';
import { ManagedPortfolio } from './ManagedPortfolio';
import './PortfolioRiskCommand.css';

export function CapitalPreview({ body, member }: { body: string; member: (n: number) => string }) {
  const [reply, setReply] = useState<{
    body: string;
    data?: CapitalRun & { stockNames: Record<string, string> };
    error?: string;
  }>();
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api<CapitalRun & { stockNames: Record<string, string> }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      body: JSON.stringify({ ...JSON.parse(body), mode: 'capitalPreview' }),
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setReply({ body, data });
        }
      })
      .catch((error: Error) => {
        if (!controller.signal.aborted) {
          setReply({ body, error: error.message });
        }
      });
    return () => controller.abort();
  }, [body, attempt]);
  if (reply?.body !== body) {
    return (
      <p className="pr-loading-card" role="status">
        正在从成员策略的冻结行情重放资本配置…
      </p>
    );
  }
  if (!reply.data) {
    return (
      <div className="pr-alert-card" role="alert">
        <div className="pr-alert-copy">
          <strong>资本配置预览暂未生成</strong>
          <small>{reply.error}</small>
        </div>
        <button
          type="button"
          onClick={() => {
            setReply(undefined);
            retry((i) => i + 1);
          }}
        >
          重新读取预览
        </button>
      </div>
    );
  }
  return (
    <CapitalManagement
      preview
      run={reply.data}
      member={member}
      names={reply.data.stockNames}
      windowDays={JSON.parse(body).riskDays}
    />
  );
}

export function CapitalWorkspace({
  versions,
  loading,
  error,
}: {
  versions: PaperVersion[];
  loading: boolean;
  error: string;
}) {
  const [one, setOne] = useState(0),
    [two, setTwo] = useState<number | null>(null),
    [legacy, setLegacy] = useState(false);
  const first = versions.find((v) => v.id === one)?.id ?? versions[0]?.id;
  const others = versions.filter((v) => v.id !== first);
  const second = two === 0 ? undefined : (others.find((v) => v.id === two)?.id ?? others[0]?.id);
  const choices = versions.map((v) => ({ id: v.id, name: v.spec.rule.name }));
  const member = (id: number) => choices.find((v) => v.id === id)?.name ?? '策略';
  const [capital, setCapital] = useState(10000);
  const body = first
    ? JSON.stringify({
        mode: 'portfolio',
        version: first,
        second,
        capital,
        split: 50,
        riskModel: 'SHRINK_V1',
        riskDays: 10,
        method: 'STRATEGY',
        benchmark: 'POOL',
        fraction: 1,
        stockCap: 0.35,
        industryCap: 0.55,
        riskCap: 0.35,
        momentumCap: 1,
        participation: 0.05,
      })
    : undefined;
  return (
    <section className="desk-study pf-desk cm-workspace">
      <header className="ds-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">MULTI-STRATEGY CAPITAL</span>
            <h3>多策略资本管理</h3>
          </div>
          <p className="pr-heading-sub">设定成员策略权重、风控预算与资本政策，预览冻结行情下的多策略资金调拨</p>
        </div>
      </header>
      {error && <div className="pr-alert-card" role="alert"><div className="pr-alert-copy"><strong>策略列表读取异常</strong><small>{error}</small></div></div>}
      <div className="cm-studio-grid">
        <aside className="pf-rail" aria-label="资本池成员配置">
          {first ? (
            <div className="pf-rail-group">
              <div className="pf-rail-title">
                <span>01 · 成员策略与本金</span>
                <b>{capital / 10000} 万</b>
              </div>
              <label>
                第一成员
                <select value={first} onChange={(e) => setOne(+e.target.value)}>
                  {choices.map((v) => (
                    <option value={v.id} key={v.id}>
                      #{v.id} · {v.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                第二成员
                <select value={second ?? 0} onChange={(e) => setTwo(+e.target.value)}>
                  <option value={0}>单策略</option>
                  {others.map((v) => (
                    <option value={v.id} key={v.id}>
                      #{v.id} · {v.spec.rule.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                初始本金
                <select value={capital} onChange={(e) => setCapital(+e.target.value)}>
                  {[10000, 100000, 1000000, 10000000].map((v) => (
                    <option key={v} value={v}>
                      {v / 10000} 万元
                    </option>
                  ))}
                </select>
              </label>
            </div>
          ) : (
            <p className="ds-note">{loading ? '正在读取策略版本…' : '暂无可用于新建政策的归档策略版本。'}</p>
          )}
          <details className="cm-details" onToggle={(e) => setLegacy(e.currentTarget.open)}>
            <summary>02 · 固定资金历史对照</summary>
            {legacy && <DeskStudy mode="master" versions={versions} />}
          </details>
        </aside>

        <div className="pf-canvas">
          <ManagedPortfolio
            body={body}
            member={member}
            choices={choices}
            capitalDesk
            preview={body && <CapitalPreview body={body} member={member} />}
          />
        </div>
      </div>
    </section>
  );
}
