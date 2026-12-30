import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { FactorRiskPanel, type FactorModel } from './FactorRiskPanel';

interface StyleResult {
  model: FactorModel;
  parts: { label: string; value: number }[];
}
export function StyleScenario({ version, attribution = false }: { version: number; attribution?: boolean }) {
  const [report, setReport] = useState<StyleResult>(),
    [error, setError] = useState(''),
    [attempt, retry] = useState(0);
  const [shocks, setShocks] = useState<Record<string, number>>({ POOL_EQ: -3 });
  useEffect(() => {
    const c = new AbortController();
    setReport(undefined);
    setError('');
    api<{ result: StyleResult }>('/api/quant/paper/versions/desk-studies', {
      method: 'POST',
      body: JSON.stringify({ mode: 'style', version }),
      signal: c.signal,
    })
      .then((r) => {
        if (!c.signal.aborted) {
          setReport(r.result);
        }
      })
      .catch((e) => {
        if (!c.signal.aborted) {
          setError(e.message);
        }
      });
    return () => c.abort();
  }, [version, attempt]);
  if (error) {
    return (
      <div className="pr-alert-card" role="alert">
        <div className="pr-alert-copy">
          <strong>风格因子情景暂未生成</strong>
          <small>{error}</small>
        </div>
        <button type="button" onClick={() => retry(attempt + 1)}>重试</button>
      </div>
    );
  }
  if (!report) {
    return <p className="pr-loading-card" role="status">正在对齐股票池因子与策略收益…</p>;
  }
  const model = report.model;
  const change = model.factors.reduce((sum, f) => sum + (f.beta ?? 0) * (shocks[f.key] ?? 0), 0);
  if (attribution && model.risk) {
    const total = report.parts.reduce((s, r) => s + r.value, 0),
      scale = Math.max(0.000001, ...report.parts.map((p) => Math.abs(p.value)));
    return (
      <section className="ds-panel">
        <header>
          <h4>共同样本的风格收益归因</h4>
          <small>
            {model.first} — {model.last} · {model.n} 段
          </small>
        </header>
        <div className="ds-effect">
          {report.parts.map((p) => (
            <div key={p.label}>
              <span>{p.label}</span>
              <i
                style={{
                  width: (Math.abs(p.value) / scale) * 95 + '%',
                  background: p.value < 0 ? '#5fae9c' : '#cc8881',
                }}
              />
              <b>{(100 * p.value).toFixed(2)} pp</b>
            </div>
          ))}
        </div>
        <p>
          日收益算术合计 {(total * 100).toFixed(2)} 个百分点。每项为样本内 β
          乘以对应因子日收益之和，剩余为截距与残差。复利区间收益见收盘账本。
        </p>
      </section>
    );
  }
  return (
    <>
      <FactorRiskPanel model={model} subject="历史规则 · 研究池三因子" />
      {model.risk && (
        <section className="ds-panel fs-stress-lab" aria-label="联合因子压力情景模拟器">
          <header>
            <div className="pr-pane-title">
              <span className="pr-kicker is-warn">STRESS SIMULATOR</span>
              <h4>联合因子压力情景</h4>
            </div>
            <div className="fs-stress-presets">
              <button type="button" onClick={() => setShocks({ POOL_EQ: -5 })}>大盘急跌 −5%</button>
              <button type="button" onClick={() => setShocks({ POOL_EQ: -10 })}>极端熊市 −10%</button>
              <button type="button" onClick={() => setShocks({ POOL_EQ: 0 })}>重置 0%</button>
            </div>
          </header>
          <div className="fs-stress-stage">
            <div className="fs-stress-hero" data-sign={Math.sign(change)}>
              <span>估算组合收益变化</span>
              <strong data-sign={Math.sign(change)}>
                {change > 0 ? '+' : ''}
                {change.toFixed(2)}%
              </strong>
              <small>按历史回归因子 β 线性估算联合冲击</small>
            </div>
            <div className="fs-stress-sliders">
              {model.factors.map((f) => {
                const shockVal = shocks[f.key] ?? 0;
                const contrib = (f.beta ?? 0) * shockVal;
                return (
                  <div className="fs-shock-card" key={f.key}>
                    <div className="fs-shock-top">
                      <strong>{f.name}</strong>
                      <span className="fs-beta-pill">β {f.beta != null ? f.beta.toFixed(2) : '—'}</span>
                    </div>
                    <label>
                      <span>设定冲击</span>
                      <select
                        value={shockVal}
                        onChange={(e) => setShocks({ ...shocks, [f.key]: +e.target.value })}
                      >
                        {[-10, -5, -3, -1, 0, 1, 3, 5, 10].map((n) => (
                          <option key={n} value={n}>
                            {n > 0 ? `+${n}%` : `${n}%`}
                          </option>
                        ))}
                      </select>
                    </label>
                    <small>
                      贡献 <b data-sign={Math.sign(contrib)}>{contrib > 0 ? '+' : ''}{contrib.toFixed(2)}%</b>
                    </small>
                  </div>
                );
              })}
            </div>
          </div>
          <p className="ds-note">
            采用回归暴露作线性估计。动量、低波使用前一收盘的五日数据分组，取高低组下一日的等权收益差；选组后缺少收益的日期跳过。
          </p>
        </section>
      )}
    </>
  );
}
