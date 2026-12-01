import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { Panel, Table } from './DeskStudy';
import { PortfolioIndustryLimits, type IndustryCaps } from './PortfolioIndustryLimits';
import { NumberField } from './PortfolioNumberField';
import { RiskComparisonPanel } from './RiskComparisonPanel';
import { fmt, pct, signed, yuan, type ForecastRisk, type RiskComparison } from './portfolioPlanTypes';

type NumericCaps = { stockCap: number; industryCap: number; riskCap: number };
type Caps = NumericCaps & { industryCaps?: IndustryCaps };
type Position = {
  sector: string;
  currentShares: number;
  currentWeight: number;
  weight: number | null;
  shares: number;
  sizedWeight: number;
  estimate: number;
  reasons: string[];
};
type SizedPlan = {
  risk: RiskComparison;
  targets: Record<string, Position>;
  cost: number;
  cash: number;
  cashBefore: number;
  reason: string;
  breaches: string[];
  blocked: string | null;
};
type Trial = SizedPlan & {
  trial: boolean;
  baseline: SizedPlan | null;
  stockNames: Record<string, string>;
  nextClose: { day: string; risk: ForecastRisk } | null;
  trades: { code: string; at: string; quantity: number; fee: number; side: string }[];
};
type Props = {
  id: number;
  source: 'account' | 'history';
  days: string[];
  revision: string;
  policy: Caps;
  busy: boolean;
  save: (caps: Caps) => void;
};
const message = (e: unknown) => (e instanceof Error ? e.message : '无法读取该日的调仓方案');

function DecisionLesson({ url, body }: { url: string; body: string }) {
  const [value, setValue] = useState<{ lesson: string; execution: string; model: string }>();
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  async function teach() {
    setBusy(true);
    setError('');
    try {
      setValue(await api(url + '/lesson', { method: 'POST', body }));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="pf-risk-lesson">
      <button disabled={busy} onClick={teach}>
        {busy ? '正在解读…' : value ? '重新解读' : 'AI 解读这次调仓'}
      </button>
      {error && <span role="alert">{error}</span>}
      {value && (
        <div className="pf-lesson">
          <small>{value.model}</small>
          <p>{value.lesson}</p>
          <p>{value.execution}</p>
        </div>
      )}
    </div>
  );
}

export function PortfolioRiskTrial({ id, source, days, revision, policy, busy, save }: Props) {
  const initialCaps = {
    stockCap: policy.stockCap,
    industryCap: policy.industryCap,
    riskCap: policy.riskCap,
    industryCaps: policy.industryCaps,
  };
  const [caps, setCaps] = useState<Caps>(initialCaps);
  const [selected, select] = useState('');
  const day = selected || days[days.length - 1];
  const [loaded, setLoaded] = useState<{ key: string; data?: Trial; error?: string }>();
  const [retry, setRetry] = useState(0);
  const url = '/api/quant/paper/versions/portfolios/' + id + '/risk-plan';
  const body = JSON.stringify({ day, source, ...caps });
  const key = body + revision;
  useEffect(() => {
    if (!day) {
      return;
    }
    const ac = new AbortController();
    api<Trial>(url, { method: 'POST', body, signal: ac.signal })
      .then((data) => {
        if (!ac.signal.aborted) {
          setLoaded({ key, data });
        }
      })
      .catch((e) => {
        if (!ac.signal.aborted) {
          setLoaded({ key, error: message(e) });
        }
      });
    return () => ac.abort();
  }, [body, day, key, url, retry]);
  const result = loaded?.key === key ? loaded : undefined;
  const d = result?.data;
  const names = (code: string) => d?.stockNames[code] || '名称待补';
  const labels = { stockCap: '单股上限（%）', industryCap: '行业上限（%）', riskCap: '年化波动上限（%）' };
  if (!day) {
    return <p className="ds-note">首次收盘配置完成后，可按日查看调仓和试算风险预算。</p>;
  }
  return (
    <section className="pf-trial" aria-label="逐日调仓与预算试算">
      <Panel
        title="逐日调仓与预算试算"
        aside={<small>{source === 'account' ? '模拟账户' : '历史回测'}</small>}
      >
        <div className="pf-controls">
          <label>
            决策日
            <select value={selected} onChange={(e) => select(e.target.value)}>
              <option value="">最新 · {days[days.length - 1]}</option>
              {[...days].reverse().map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          {(Object.keys(labels) as (keyof NumericCaps)[]).map((k) => (
            <NumberField
              key={k}
              label={labels[k]}
              value={caps[k]}
              multiplier={100}
              range={[0.001, k === 'riskCap' ? 2 : 1]}
              onChange={(v) => setCaps((old) => ({ ...old, [k]: v }))}
            />
          ))}
          <PortfolioIndustryLimits
            industries={Object.values(loaded?.data?.targets ?? {}).map((t) => t.sector)}
            caps={caps.industryCaps ?? {}}
            limit={caps.industryCap}
            change={(industryCaps) => setCaps((old) => ({ ...old, industryCaps }))}
          />
          {d?.trial && (
            <>
              <button onClick={() => setCaps(initialCaps)}>恢复原预算</button>
              <button disabled={busy} onClick={() => save(caps)}>
                另存预算方案
              </button>
            </>
          )}
        </div>
      </Panel>
      {!result && <p role="status">正在按所选收盘持仓计算…</p>}
      {result?.error && (
        <p role="alert">
          {result.error} <button onClick={() => setRetry((i) => i + 1)}>重试</button>
        </p>
      )}
      {d && (
        <>
          <RiskComparisonPanel name={names} comparison={d.risk} cap={caps.riskCap} />
          <Panel
            title={d.trial ? '预算试算 · 预计调仓' : '原方案 · 预计调仓'}
            aside={
              <small>
                预计可用现金 {yuan(d.cash)} · 预计交易费用 {yuan(d.cost)}
              </small>
            }
          >
            {d.baseline && (
              <p className="ds-note">
                原方案预计年化波动 {pct(d.baseline.risk.target?.vol ?? null)} · 可用现金{' '}
                {yuan(d.baseline.cash)} · 费用 {yuan(d.baseline.cost)}
              </p>
            )}
            {(d.blocked || d.breaches.length > 0) && (
              <p className="pf-alert">{d.blocked || '执行后仍超出预算 · ' + d.breaches.join('、')}</p>
            )}
            {Object.keys(d.targets).length ? (
              <Table
                columns={[
                  '股票 / 行业',
                  '持有股数',
                  '约束后权重',
                  ...(d.baseline ? ['原计划股数'] : []),
                  '可执行股数',
                  '净调整',
                  '预计费用',
                  '约束说明',
                ]}
                rows={Object.entries(d.targets)
                  .sort(
                    ([, a], [, b]) =>
                      Math.abs(b.shares - b.currentShares) - Math.abs(a.shares - a.currentShares),
                  )
                  .map(([c, h]) => [
                    <span className="pf-stock">
                      {names(c)}
                      <small>{h.sector}</small>
                    </span>,
                    fmt(h.currentShares, 0),
                    pct(h.weight),
                    ...(d.baseline ? [fmt(d.baseline.targets[c]?.shares ?? null, 0)] : []),
                    fmt(h.shares, 0),
                    signed(h.shares - h.currentShares),
                    yuan(h.estimate),
                    h.reasons.join('、') || '—',
                  ])}
              />
            ) : (
              <p className="ds-note">当前目标为现金。</p>
            )}
            {Object.keys(d.targets).length > 0 &&
              Object.values(d.targets).every((h) => h.currentShares === h.shares) && (
                <p className="ds-note">{d.blocked || '本次维持当前持仓。'}</p>
              )}
          </Panel>
          <Panel
            title="原方案的执行结果"
            aside={<small>{d.nextClose ? d.nextClose.day + ' 收盘' : '等待下一交易日收盘'}</small>}
          >
            <p className="ds-note">
              {d.trades.length} 笔成交 · 实际费用 {yuan(d.trades.reduce((sum, t) => sum + t.fee, 0))}
              {d.nextClose && ' · 按决策日模型重估实际持仓波动 ' + pct(d.nextClose.risk.vol)}
            </p>
            {d.trades.length > 0 && (
              <details className="pf-fill-detail">
                <summary>展开逐笔成交</summary>
                <Table
                  columns={['成交时间', '股票', '方向', '股数', '手续费']}
                  rows={d.trades.map((t) => [
                    t.at.slice(5, 16).replace('T', ' '),
                    names(t.code),
                    t.side === 'BUY' ? '买入' : '卖出',
                    fmt(t.quantity, 0),
                    yuan(t.fee),
                  ])}
                />
              </details>
            )}
            <DecisionLesson key={key} url={url} body={body} />
          </Panel>
        </>
      )}
    </section>
  );
}
