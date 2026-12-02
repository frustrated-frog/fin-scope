import { useEffect, useRef, useState, type ReactNode, type FormEvent } from 'react';
import { api } from '../../shared/api/client';
import { KPIs, Panel } from './DeskStudy';
import { PortfolioOrders } from './PortfolioOrders';
import { PortfolioRiskTrial } from './PortfolioRiskTrial';
import { ExperimentReturnChart } from './ExperimentReturnChart';
import { methods, pct, yuan, riskModels, type RiskModel, type Method } from './portfolioPlanTypes';

import { CapitalManagement, type CapitalPoint, type CapitalLedger } from './CapitalManagement';
import {
  CapitalPolicyFields,
  parsePolicies,
  allocationMethods,
  cycles,
  objectives,
  twoPeriodNote,
  forecasts,
  costModels,
  type CapitalPolicy,
  type Investment,
} from './CapitalPolicy';

const endpoint = '/api/quant/paper/versions/portfolios';
const algorithms = {
  Immediate: '立即执行',
  TWAP: '分时等量（TWAP）',
  VWAP: '历史成交量加权（VWAP）',
  POV: '成交量参与（POV）',
};
type Policy = {
  riskModel?: RiskModel;
  industryCaps?: Record<string, number>;
  version: number;
  second?: number;
  capital: number;
  split: number;
  method: Method;
  stockCap: number;
  industryCap: number;
  riskCap: number;
  momentumCap: number;
  riskDays: number;
  benchmark: string;
  fraction: number;
  participation: number;
};
type Spec = {
  historyMode?: "RULES" | "FROZEN";
  name: string;
  policy: Policy;
  capitalPolicy?: CapitalPolicy;
  investment?: Investment;
  execution: keyof typeof algorithms;
  slots: number;
  continuous: boolean;
  riskAversion: number;
  tradePenaltyBps: number;
  noTradeBand: number;
};
type Saved = { id: number; spec: Spec; lifecycle: string | null; tested: boolean };
type Trade = { at: string; code: string; side: string; quantity: number; price: number; fee: number };
type RiskEstimate = { vol: number | null; momentum: number | null; contributions: Record<string, number> };
type Run = {
  revision?: number;
  snapshot: {
    capitalLedger?: CapitalLedger | null;
    at: string | null;
    equity: number;
    cash: number;
    fills: number;
    fees: number;
    net: number;
    reason: string;
    trades: Trade[];
    sourceFees: Record<string, number>;
    risk?: {
      forecast?: {
        annual?: Record<string, number>;
        reason?: string;
        through?: string;
        samples?: number;
        activeViews?: number;
      };
      stages?: Record<string, number>[];
      objective?: Investment['objective'];
      day: string;
      window: number;
      actual: RiskEstimate;
      target: RiskEstimate | null;
    } | null;
    holdings: Record<
      string,
      {
        shares: number;
        value: number;
        sources: Record<string, number>;
        target?: { shares: number; weight: number; reasons: string[] } | null;
      }
    >;
  };
  curve: (CapitalPoint & { decisionReady?: boolean; benchmark: number | null })[];
  lifecycle?: string;
  status?: string;
};
type Detail = {
  id: number;
  spec: Spec;
  replayStatus?: string | null;
  history: Run | null;
  account: Run | null;
  stockNames: Record<string, string>;
};
type Operation = 'START' | 'PAUSE' | 'BACKTEST';
const errText = (e: unknown) => (e instanceof Error ? e.message : '请求失败，请重试');

function DefinitionForm({
  body,
  busy,
  save,
  choices,
  member,
  capitalDesk,
}: {
  choices: { id: number; name: string }[];
  member: (id: number) => string;
  capitalDesk: boolean;
  body: string;
  busy: boolean;
  save: (spec: Spec) => void;
}) {
  const [algorithm, setAlgorithm] = useState<Spec['execution']>('Immediate');
  const [continuous, setContinuous] = useState(false);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const { date: _date, ...policy } = JSON.parse(body);
    save({
      name: String(form.get('name')).trim(),
      policy,
      ...parsePolicies(form, policy),
      historyMode: form.get("historyMode") === "RULES" ? "RULES" : "FROZEN",
      execution: algorithm,
      slots: Number(form.get('slots')),
      continuous,
      riskAversion: Number(form.get('aversion') ?? 1),
      tradePenaltyBps: Number(form.get('penalty') ?? 15),
      noTradeBand: Number(form.get('band') ?? 0.5) / 100,
    });
  }
  return (
    <form onSubmit={submit} className="pf-controls pf-save">
      <label>
        组合名称
        <input name="name" required maxLength={64} pattern=".*\S.*" placeholder="给当前配置命名" />
      </label>
      <label>
        历史信号来源
        <select name="historyMode">
          <option value="FROZEN">冻结信号回放 · 归档目标</option>
          <option value="RULES">全流程回测 · 按子账本重算规则</option>
        </select>
      </label>
      <label>
        执行算法
        <select value={algorithm} onChange={(e) => setAlgorithm(e.target.value as Spec['execution'])}>
          {Object.entries(algorithms).map(([k, label]) => (
            <option value={k} key={k}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        开盘执行窗口（5 分钟）
        <input name="slots" type="number" required min="1" max="48" defaultValue="6" />
      </label>
      <label>
        <input type="checkbox" checked={continuous} onChange={(e) => setContinuous(e.target.checked)} />
        连续权重优化
      </label>
      {continuous && (
        <>
          <label>
            风险厌恶系数
            <input name="aversion" type="number" min="0" max="20" step=".1" defaultValue="1" required />
          </label>
          <label>
            换手惩罚（bp）
            <input name="penalty" type="number" min="0" max="500" step=".1" defaultValue="15" required />
          </label>
          <label>
            免交易偏差（%）
            <input name="band" type="number" min="0" max="10" step=".1" defaultValue=".5" required />
          </label>
        </>
      )}
      <CapitalPolicyFields
        key={body}
        policy={JSON.parse(body)}
        choices={choices}
        member={member}
        capitalDesk={capitalDesk}
      />
      <button disabled={busy} type="submit">
        保存当前配置
      </button>
    </form>
  );
}

function Ledger({
  run,
  detail,
  mode,
  member,
}: {
  run: Run;
  detail: Detail;
  mode: string;
  member: (v: number) => string;
}) {
  const { snapshot: s } = run;
  const stock = (c: string) => detail.stockNames[c] || '名称待补';
  const side = (v: string) => (v === 'BUY' ? '买入' : '卖出');
  const holdings = Object.entries(s.holdings).sort(
    (a, b) => b[1].value - a[1].value || a[0].localeCompare(b[0]),
  );
  return (
    <>
      <KPIs
        items={[
          [mode + '权益', yuan(s.equity)],
          ['累计收益', pct(s.net)],
          ['可用现金', yuan(s.cash)],
          ['累计费用', yuan(s.fees)],
          ['模拟成交', s.fills + ' 笔'],
        ]}
      />
      <div className="pf-grid pf-ledgers">
        <Panel title="组合与基准收益" aside={<small>{run.curve.length} 个收盘日</small>}>
          {run.curve.length ? (
            <ExperimentReturnChart
              key={detail.id + mode}
              points={run.curve.map((p) => ({ ...p, at: p.day + 'T15:00:00+08:00' }))}
              name={mode + '组合'}
              capital={detail.spec.policy.capital}
              benchmarkLabel={detail.spec.policy.benchmark === 'FIRST' ? '策略一目标' : '股票池等权'}
            />
          ) : (
            <p className="ds-note">首个交易日收盘后生成收益曲线。</p>
          )}
        </Panel>
        <Panel
          title="实际持仓与目标"
          aside={<small>{s.at?.slice(0, 16).replace('T', ' ') ?? '等待行情'}</small>}
        >
          <p className="ds-note">{s.reason}</p>
          {holdings.length ? (
            <table>
              <thead>
                <tr>
                  <th>股票</th>
                  <th>持仓市值</th>
                  <th>持有股数</th>
                  <th>目标股数</th>
                  <th>目标权重</th>
                </tr>
              </thead>
              <tbody>
                {holdings.map(([c, h]) => (
                  <tr key={c}>
                    <th>{stock(c)}</th>
                    <td>{yuan(h.value)}</td>
                    <td>{h.shares}</td>
                    <td>{h.target?.shares ?? '—'}</td>
                    <td>{pct(h.target?.weight ?? null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="ds-note">当前持有现金。</p>
          )}
        </Panel>
        <Panel title="最近成交" aside={<small>按最新在前排列</small>}>
          {s.trades.length ? (
            <div className="pf-ledger-scroll">
              <table>
                <thead>
                  <tr>
                    <th>时点</th>
                    <th>股票</th>
                    <th>方向</th>
                    <th>股数</th>
                    <th>成交价</th>
                    <th>费用</th>
                  </tr>
                </thead>
                <tbody>
                  {[...s.trades].reverse().map((t) => (
                    <tr key={t.at + t.code}>
                      <td>{t.at.slice(5, 16).replace('T', ' ')}</td>
                      <th>{stock(t.code)}</th>
                      <td>{side(t.side)}</td>
                      <td>{t.quantity}</td>
                      <td>{yuan(t.price)}</td>
                      <td>{yuan(t.fee)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="ds-note">暂无成交。</p>
          )}
        </Panel>
        {s.risk?.objective && (
          <Panel
            title="本次股票配置"
            aside={
              <small>
                {objectives[s.risk.objective]} · {s.risk.day}
              </small>
            }
          >
            {s.risk.forecast?.annual && Object.keys(s.risk.forecast.annual).length ? (
              <div className="cm-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>股票</th>
                      <th>预期年化收益</th>
                      <th>本期目标</th>
                      {(s.risk.stages?.length ?? 0) > 1 && <th>下一期计划</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(s.risk.forecast.annual).map(([code, mu]) => (
                      <tr key={code}>
                        <th>{stock(code)}</th>
                        <td>{pct(mu)}</td>
                        <td>{pct(s.risk?.stages?.[0]?.[code] ?? null)}</td>
                        {(s.risk?.stages?.length ?? 0) > 1 && (
                          <td>{pct(s.risk?.stages?.[1]?.[code] ?? null)}</td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="ds-note">{s.risk.forecast?.reason ?? s.reason}</p>
            )}
            <p className="ds-note">
              收益样本 {s.risk.forecast?.samples ?? 0} 日 · 纳入计算的观点 {s.risk.forecast?.activeViews ?? 0}{' '}
              条
            </p>
          </Panel>
        )}
        {s.risk && !('model' in s.risk) && (
          <Panel title="收盘风险预算" aside={<small>{s.risk.day} · 已存快照</small>}>
            <p>
              实际持仓年化波动 {pct(s.risk.actual.vol)} · 计划成交后 {pct(s.risk.target?.vol ?? null)}
            </p>
            <p>
              动量暴露 {s.risk.actual.momentum?.toFixed(2) ?? '—'} · 计划成交后{' '}
              {s.risk.target?.momentum?.toFixed(2) ?? '—'}
            </p>
          </Panel>
        )}
        {!s.capitalLedger && (
          <Panel title="策略资本与费用">
            <table>
              <thead>
                <tr>
                  <th>策略成员</th>
                  <th>资本预算</th>
                  <th>归属持仓市值</th>
                  <th>累计分摊费用</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(s.sourceFees).map(([v, fee]) => {
                  const policy = detail.spec.policy;
                  const budget = !policy.second
                    ? 1
                    : Number(v) === policy.version
                      ? policy.split / 100
                      : 1 - policy.split / 100;
                  const value = holdings.reduce(
                    (sum, [, h]) => sum + (h.shares ? (h.value * (h.sources[v] ?? 0)) / h.shares : 0),
                    0,
                  );
                  return (
                    <tr key={v}>
                      <th>{member(Number(v))}</th>
                      <td>{pct(budget)}</td>
                      <td>{yuan(value)}</td>
                      <td>{yuan(fee)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Panel>
        )}
      </div>
    </>
  );
}

export function ManagedPortfolio({
  body,
  member,
  loadPolicy,
  choices = [],
  capitalDesk = false,
  preview,
}: {
  choices?: { id: number; name: string }[];
  capitalDesk?: boolean;
  preview?: ReactNode;
  body?: string;
  member: (id: number) => string;
  loadPolicy?: (p: Policy) => void;
}) {
  const [previewOnly, setPreviewOnly] = useState(false);
  const [listed, setListed] = useState(false);
  const [rows, setRows] = useState<Saved[]>([]);
  const [id, select] = useState(Number(new URLSearchParams(location.search).get('pfAccount')) || 0);
  const [detail, setDetail] = useState<Detail>();
  const [mode, setMode] = useState<'account' | 'history'>('account');
  const [busy, setBusy] = useState(''),
    [error, setError] = useState(''),
    [reload, refresh] = useState(0);
  const pending = useRef(false);
  const current = detail?.id === id ? detail : undefined;
  const replaying = current?.replayStatus === 'RUNNING';
  const running = current?.account?.lifecycle === 'RUNNING';
  useEffect(() => {
    const ac = new AbortController();
    api<Saved[]>(endpoint, { signal: ac.signal })
      .then((list) => {
        if (!ac.signal.aborted) {
          setRows(list);
          setListed(true);
          select((v) => (list.some((row) => row.id === v) ? v : (list[0]?.id ?? 0)));
        }
      })
      .catch((e) => {
        if (!ac.signal.aborted) {
          setError(errText(e));
        }
      });
    return () => ac.abort();
  }, [reload]);
  useEffect(() => {
    if (!id) {
      return;
    }
    const ac = new AbortController();
    const url = new URL(location.href);
    url.searchParams.set('pfAccount', String(id));
    window.history.replaceState(window.history.state, '', url);
    async function read() {
      try {
        const result = await api<Detail>(endpoint + '/' + id, { signal: ac.signal });
        if (!ac.signal.aborted && !pending.current) {
          setDetail(result);
          setError('');
        }
      } catch (e) {
        if (!ac.signal.aborted) {
          setError(errText(e));
        }
      }
    }
    void read();
    const timer = running || replaying ? window.setInterval(read, replaying ? 2500 : 30000) : undefined;
    return () => {
      ac.abort();
      window.clearInterval(timer);
    };
  }, [id, reload, running, replaying]);
  async function act(operation: Spec | Operation) {
    if (pending.current) {
      return;
    }
    pending.current = true;
    setError('');
    setPreviewOnly(false);
    const saving = typeof operation !== 'string';
    setBusy(saving ? '正在保存…' : operation === 'BACKTEST' ? '正在回测…' : '正在更新账户…');
    try {
      if (saving) {
        const saved = await api<{ id: number }>(endpoint, { method: 'POST', body: JSON.stringify(operation) });
        select(saved.id);
      } else {
        const result = await api<Detail>(endpoint + '/' + id + '/' + operation, { method: 'POST', body: '{}' });
        setDetail(result);
        setMode(operation === 'BACKTEST' ? 'history' : 'account');
      }
      refresh((x) => x + 1);
    } catch (e) {
      setError(errText(e));
    } finally {
      pending.current = false;
      setBusy('');
    }
  }
  const spec = current?.spec,
    q = spec?.policy;
  const selectedMode = mode === 'account' && current?.account ? 'account' : 'history';
  const run = current?.[selectedMode];
  const showingPreview = capitalDesk && listed && (!rows.length || previewOnly) && !!preview;
  return (
    <div className="pf-managed">
      {body &&
        (capitalDesk ? (
          <details className="cm-details">
            <summary>新建组合与资本政策</summary>
            <DefinitionForm
              body={body}
              busy={!!busy}
              save={act}
              choices={choices}
              member={member}
              capitalDesk
            />
          </details>
        ) : (
          <Panel title="将当前方案保存为投资组合" aside={<small>收盘配置 · 下一交易日执行</small>}>
            <DefinitionForm
              body={body}
              busy={!!busy}
              save={act}
              choices={choices}
              member={member}
              capitalDesk={false}
            />
          </Panel>
        ))}
      {(!capitalDesk || !!rows.length || !!error || !!busy) && (
        <Panel
          title="投资组合"
          aside={
            <button disabled={!!busy} onClick={() => refresh((x) => x + 1)}>
              刷新
            </button>
          }
        >
          <div className="pf-tools">
            {rows.length > 0 && (
              <label>
                已保存组合{' '}
                <select
                  aria-label="已保存组合"
                  disabled={!!busy}
                  value={id}
                  onChange={(e) => {
                    setPreviewOnly(false);
                    select(+e.target.value);
                    setError('');
                  }}
                >
                  {rows.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.spec.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {current && (
              <>
                <small>
                  {running
                    ? '模拟运行中'
                    : current.account
                      ? '模拟已暂停'
                      : current.history
                        ? '已完成回测'
                        : replaying ? '正在按历史行情重算成员策略…' : current.replayStatus || '待回测'}
                </small>
                {(!current.history || !current.history.snapshot.capitalLedger) && (
                  <button disabled={!!busy || replaying} onClick={() => act('BACKTEST')}>
                    {current.history ? '补算历史资本账本' : '运行历史回测'}
                  </button>
                )}
                {current.history && (
                  <button disabled={!!busy} onClick={() => act(running ? 'PAUSE' : 'START')}>
                    {running ? '暂停组合模拟' : current.account ? '恢复组合模拟' : '启动组合模拟'}
                  </button>
                )}
                {q && loadPolicy && (
                  <button disabled={!!busy} onClick={() => loadPolicy(q)}>
                    载入构建参数 ↗
                  </button>
                )}
              </>
            )}
            {capitalDesk && preview && !!rows.length && (
              <button onClick={() => setPreviewOnly((v) => !v)}>
                {previewOnly ? '返回已保存组合' : '预览所选成员'}
              </button>
            )}
            {busy && <small role="status">{busy}</small>}
          </div>
          {error && (
            <p className="pf-alert" role="alert">
              {error}
            </p>
          )}
          {!rows.length && !error && (
            <p className="ds-note">保存一份配置，即可回测并启动独立的组合模拟账户。</p>
          )}
          {spec && q && !showingPreview && (
            <div className="pf-run-spec">
              <div>
                <small>历史信号来源</small>
                <b>{spec.historyMode === 'RULES' ? '按成员资金和持仓重算规则' : '沿用归档选股及退出信号'}</b>
                <span>AI 成员历史使用规则或归档目标，持续模拟调用模型。</span>
              </div>
              <div>
                <small>策略预算</small>
                {Object.entries(
                  spec.capitalPolicy?.members && Object.keys(spec.capitalPolicy.members).length
                    ? spec.capitalPolicy.members
                    : {
                        [q.version]: q.second ? q.split / 100 : 1,
                        ...(q.second ? { [q.second]: 1 - q.split / 100 } : {}),
                      },
                ).map(([key, w]) => (
                  <b key={key}>
                    {member(+key)} · {pct(w * (1 - (spec.capitalPolicy?.reserve ?? 0)))}
                  </b>
                ))}
                {spec.capitalPolicy && (
                  <span>
                    {allocationMethods[spec.capitalPolicy.method]} · {cycles[spec.capitalPolicy.cycle]}调拨
                  </span>
                )}
              </div>
              <div>
                <small>初始本金 / 配置</small>
                <b>
                  {yuan(q.capital)} · {methods[q.method]}
                </b>
                <span>
                  {spec.investment
                    ? forecasts[spec.investment.forecast.model] + ' · ' + objectives[spec.investment.objective]
                    : spec.continuous
                      ? '连续权重优化'
                      : '按目标比例调整'}{' '}
                  · 调整 {pct(q.fraction)}
                </span>
                {spec.investment?.objective === 'TWO_PERIOD' && <span>{twoPeriodNote}</span>}
                {spec.investment?.forecast.views.map((v, i) => (
                  <span key={i}>
                    {current?.stockNames[v.asset] || '名称待补'}
                    {v.relativeTo && ' 相对 ' + (current?.stockNames[v.relativeTo] || '名称待补')}
                    {' · '}{pct(v.periodReturn)} · 置信度 {pct(v.confidence)} · {' '}
                    {v.formedAt ? v.formedAt.replace('T', ' ') + ' 形成 · ' + v.effective + ' 至 ' + v.expires : '旧观点缺少日期，后续配置停用'}
                  </span>
                ))}
                {spec.continuous && (
                  <span>
                    风险厌恶 {spec.riskAversion} · 换手惩罚 {spec.tradePenaltyBps} bp · 免交易偏差{' '}
                    {pct(spec.noTradeBand)}
                  </span>
                )}
              </div>
              <div>
                <small>风险预算</small>
                <b>
                  单股 {pct(q.stockCap)} · 行业 {pct(q.industryCap)}
                </b>
                <span>
                  {riskModels[q.riskModel ?? 'SHRINK_V1']} · 波动 {pct(q.riskCap)} · {q.riskDays} 日窗口
                </span>
              </div>
              <div>
                <small>成交计划</small>
                <b>
                  {algorithms[spec.execution]} · {spec.slots * 5} 分钟
                </b>
                <span>参与率 {pct(q.participation)}</span>
                {spec.investment && (
                  <span>
                    {costModels[spec.investment.costs]} · {spec.investment.feeBps} bp
                  </span>
                )}
              </div>
            </div>
          )}
        </Panel>
      )}
      {showingPreview && preview}
      {current?.history && !showingPreview && (
        <nav className="pf-nav" aria-label="组合账本">
          <button aria-pressed={selectedMode === 'history'} onClick={() => setMode('history')}>
            历史回测
          </button>
          <button
            disabled={!current.account}
            aria-pressed={selectedMode === 'account'}
            onClick={() => setMode('account')}
          >
            持续模拟
          </button>
          <small>{selectedMode === 'account' ? current.account?.status : spec?.historyMode === 'RULES' ? '全流程规则回测 · AI 成员使用规则 · 扣费后' : '冻结信号回放 · 归档目标 · 扣费后' }</small>
        </nav>
      )}
      {run && current && !showingPreview && (
        <>
          <CapitalManagement
            key={'capital/' + current.id + selectedMode}
            run={run}
            member={member}
            names={current.stockNames}
            windowDays={spec?.capitalPolicy?.window}
          />
          <PortfolioOrders
            key={current.id + '/' + selectedMode}
            id={current.id}
            source={selectedMode}
            revision={run.revision ?? 0}
            running={!!running}
            member={member}
            onChange={() => refresh((x) => x + 1)}
          />
          <PortfolioRiskTrial
            key={current.id + selectedMode}
            id={current.id}
            source={selectedMode}
            days={run.curve.filter((p) => p.decisionReady ?? selectedMode === 'history').map((p) => p.day)}
            revision={run.curve.length + '/' + run.snapshot.fills}
            policy={current.spec.policy}
            busy={!!busy}
            save={(caps) =>
              act({
                ...current.spec,
                name: current.spec.name.slice(0, 57) + ' · 预算调整',
                policy: { ...current.spec.policy, ...caps },
              })
            }
          />
          <Ledger
            member={member}
            detail={current}
            run={run}
            mode={selectedMode === 'account' ? '模拟' : '回测'}
          />
        </>
      )}
    </div>
  );
}
