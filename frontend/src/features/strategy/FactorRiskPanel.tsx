import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import './FactorRiskPanel.css';

type Nullable = number | null;
export type FactorModel = {
  state: 'READY' | 'INSUFFICIENT_DATA' | 'CONSTANT_FACTOR' | 'COLLINEAR';
  modelVersion: string;
  annualRiskFree: number;
  asOf: string;
  minimum: number;
  subjectDays: number;
  n: number;
  first: string | null;
  last: string | null;
  factors: {
    key: string;
    name: string;
    version: string;
    source: string;
    basis: 'RAW_RETURN' | 'EXCESS_RETURN';
    matched: number;
    beta: Nullable;
    varianceShare: Nullable;
  }[];
  risk: {
    annualAlpha: number;
    rSquared: Nullable;
    residualShare: Nullable;
    totalVol: number;
    systematicVol: number;
    residualVol: number;
  } | null;
};
const percent = (v: Nullable) => v === null ? '—' : (v * 100).toFixed(1) + '%';
const coefficient = (v: Nullable) => v === null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2);

export function FactorRiskPanel({ model, subject }: { model: FactorModel; subject: string }) {
  const risk = model.risk;
  const reason = {
    READY: '',
    INSUFFICIENT_DATA: '需要至少 ' + model.minimum + ' 个起止日期一致的日收益区间，目前可用 ' + model.n + ' 个。',
    CONSTANT_FACTOR: '区间内有因子收益保持不变，无法估计暴露。',
    COLLINEAR: '因子收益高度共线，当前样本无法区分各因子的暴露。',
  }[model.state];
  return (
    <section className="factor-risk" aria-label={subject + '风险因子分析'}>
      <div className="fr-heading">
        <div><small>{subject}</small><h4>风险因子暴露</h4></div>
        <span>{model.n} / {model.subjectDays} 个日收益区间</span>
      </div>
      {model.first && model.last && <p className="fr-period">共同样本　{model.first} — {model.last}</p>}
      {risk ? (
        <>
          <div className="fr-readings">
            <div className="fr-exposures">
              {model.factors.map(f => <div key={f.key}>
                <span>{f.name} β</span><strong>{coefficient(f.beta)}</strong>
              </div>)}
            </div>
            <div className="fr-variance">
              <div><span>模型解释的方差 R²</span><b>{percent(risk.rSquared)}</b></div>
              {risk.rSquared !== null && <div className="fr-track" aria-hidden="true">
                <i style={{ width: 100 * risk.rSquared + '%' }} />
              </div>}
              <div><span>剩余方差</span><b>{percent(risk.residualShare)}</b></div>
            </div>
          </div>
          {risk.rSquared === null && <p>样本收益没有变化，方差占比无定义。</p>}
          <div className="fr-metrics">
            <span>总波动 <b>{percent(risk.totalVol)}</b></span>
            <span>因子波动 <b>{percent(risk.systematicVol)}</b></span>
            <span>残差波动 <b>{percent(risk.residualVol)}</b></span>
            <span title="日回归截距 × 252">回归 α <b>{percent(risk.annualAlpha)}</b></span>
            <small>均为年化</small>
          </div>
        </>
      ) : <p className="fr-empty">{reason}</p>}
      <details>
        <summary>因子来源与解读</summary>
        <p>β 衡量样本中因子收益变化 1 个百分点时，对象超额收益的平均变化幅度。剩余方差也可能包含尚未纳入的风险来源。年化 α 等于日回归截距乘以 252，短区间的年化值容易被放大。</p>
        {model.factors.map(f => <p key={f.key}>
          <b>{f.name}</b> · 定义 v{f.version} · {f.source} · 对齐 {f.matched} 日
          {risk && ' · 方差贡献 ' + percent(f.varianceShare)}
          {' · '}{f.basis === 'RAW_RETURN' ? '日收益扣除无风险利率' : '直接使用因子超额收益'}
        </p>)}
        {model.factors.length === 1 && model.factors[0].key === 'CSI300_MARKET' &&
          <p>沪深300使用本地归档的价格指数，相邻交易日收盘后可计算。行情修订可能改变历史估计。规模、价值、动量、波动率与行业因子收益待接入。</p>}
        <p>模型 {model.modelVersion} · 截止 {model.asOf.slice(0, 10)} · 无风险年利率 {percent(model.annualRiskFree)} · 252 个交易日年化。各风险项按方差分解。</p>
      </details>
    </section>
  );
}

export function LedgerFactorRisk({ version, source, day }: {
  version: number; source: 'HISTORY' | 'FORWARD'; day?: string;
}) {
  const path = '/api/quant/paper/versions/' + version + '/factor-risk?source=' + source + (day ? '&day=' + day : '');
  const [attempt, retry] = useState(0);
  const [response, setResponse] = useState<{ path: string; attempt: number; model?: FactorModel; error?: string }>();
  useEffect(() => {
    const ctrl = new AbortController();
    api<FactorModel>(path, { signal: ctrl.signal }).then(model => {
      if (!ctrl.signal.aborted) {
        setResponse({ path, attempt, model });
      }
    }).catch(e => {
      if (!ctrl.signal.aborted) {
        setResponse({ path, attempt, error: e instanceof Error ? e.message : '读取账本失败' });
      }
    });
    return () => ctrl.abort();
  }, [path, attempt]);
  if (response?.path !== path || response.attempt !== attempt) {
    return <p role="status">正在对齐策略收盘净值与市场行情…</p>;
  }
  if (!response.model) {
    return <p role="alert">{response.error} <button type="button" onClick={() => retry(n => n + 1)}>重试</button></p>;
  }
  const label = source === 'HISTORY' ? '回测净值' : '模拟账户净值';
  return <FactorRiskPanel model={response.model} subject={label + ' · 近 120 个交易日'} />;
}
