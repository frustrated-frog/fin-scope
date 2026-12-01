import { useState } from 'react';
import { Panel, Table } from './DeskStudy';
import { TerminalSeries } from './TerminalSeries';
import './FinancialResearch.css';

type Value = number | null;
const models = {
  rolling: '滚动标准差',
  ewma: 'EWMA',
  arch: 'ARCH(1)',
  garch: 'GARCH(1,1)',
  realized: '事后实现波动',
};
const colors = {
  rolling: '#9caec4',
  ewma: '#f0bd66',
  arch: '#ae99ec',
  garch: '#48cbd5',
  realized: '#e0818e',
};
type Model = keyof typeof models;
type Test = {
  test: string;
  series?: string;
  n: number;
  statistic: Value;
  p: Value;
  bound?: string;
  start?: string;
  end?: string;
};
export interface EconometricsResult {
  volatility: ({ day: string } & Record<Model, Value>)[];
  horizon: number;
  comparable: number;
  mae: Record<string, Value>;
  contiguous: number;
  first: string | null;
  last: string | null;
  autocorrelation: { series: string; lag: number; acf: Value; pacf: Value }[];
  tests: Test[];
  cointegration: Test;
  regression: { day: string; beta: Value; intercept: Value }[];
}
const pct = (x: Value) => (x == null ? '—' : (x * 100).toFixed(2) + '%');
const num = (x: Value) => (x == null ? '—' : x.toFixed(3));
function testRow(t: Test) {
  const variable = t.series === 'logPrice' ? '对数价格' : t.series === 'return' ? '日收益' : '两资产对数价格';
  return [
    variable,
    t.test,
    t.n,
    num(t.statistic),
    t.p == null ? '—' : (t.bound || '') + (t.p < 0.001 ? '<0.001' : t.p.toFixed(3)),
  ];
}
export function EconometricsPanel({
  data,
  window,
  asset,
  peer,
}: {
  data: EconometricsResult;
  window: number;
  asset: string;
  peer: string;
}) {
  const [index, pick] = useState(Math.max(0, data.volatility.length - 1 - data.horizon));
  const [kind, choose] = useState('return');
  const [lag, pickLag] = useState(0);
  const [reg, pickReg] = useState(Math.max(0, data.regression.length - 1));
  const corr = data.autocorrelation.filter((x) => x.series === kind);
  return (
    <div className="desk-study fr-workspace">
      <div className="fr-grid">
        <Panel title={asset + ' · 波动率预测对照'} aside={<small>未来 {data.horizon} 个交易日 · 年化</small>}>
          <TerminalSeries
            title="预测起点"
            labels={data.volatility.map((p) => p.day)}
            selected={index}
            onPick={pick}
            format={pct}
            height={178}
            lines={(Object.keys(models) as Model[]).map((k) => ({
              name: models[k],
              color: colors[k],
              dashed: k === 'realized',
              values: data.volatility.map((p) => p[k]),
            }))}
          />
          <p className="ds-note">
            在每个收盘时点预测随后五日风险。虚线用随后五日实际收益的均方根年化，区间尾部须等窗口走完。
          </p>
        </Panel>
        <Panel title="同日起点的预测误差" aside={<small>{data.comparable} 个共同窗口</small>}>
          <Table
            columns={['模型', '平均绝对误差', '估计方法']}
            rows={Object.entries(data.mae).map(([k, v]) => [
              models[k as Model],
              v == null ? '—' : (100 * v).toFixed(2) + ' 个百分点',
              (
                {
                  rolling: window + ' 日收益标准差',
                  ewma: '指数衰减 λ = 0.94',
                  arch: '单期冲击',
                  garch: '冲击与条件方差持续性',
                } as Record<string, string>
              )[k],
            ])}
          />
          <p className="ds-note">
            ARCH 与 GARCH 至少使用 60 个连续收益，每 20
            日重估参数。误差仅比较四种预测均有效的日期，越小越接近实现波动。
          </p>
        </Panel>
      </div>
      <div className="fr-grid">
        <Panel
          title="时间依赖"
          aside={
            <div className="fr-switch">
              {[
                ['return', '收益'],
                ['squared', '收益平方'],
              ].map(([k, label]) => (
                <button key={k} aria-pressed={k === kind} onClick={() => choose(k)}>
                  {label}
                </button>
              ))}
            </div>
          }
        >
          <TerminalSeries
            columns
            title="自相关与偏自相关"
            labels={corr.map((p) => p.lag + ' 阶')}
            selected={lag}
            onPick={pickLag}
            format={num}
            baseline={0}
            lines={[
              { name: 'ACF', color: '#58c7d4', values: corr.map((p) => p.acf) },
              { name: 'PACF', color: '#af95d9', values: corr.map((p) => p.pacf) },
            ]}
          />
          <p className="ds-note">
            最近连续样本 {data.first ?? '—'} 至 {data.last ?? '—'}，共 {data.contiguous}{' '}
            个日收益。收益平方的自相关描述波动聚集。
          </p>
        </Panel>
        <Panel title="平稳性与长期关系" aside={<small>常数项 · p 值</small>}>
          <Table
            columns={['序列', '检验', '样本', '统计量', 'p 值']}
            rows={[...data.tests, data.cointegration].map(testRow)}
          />
          <p className="ds-note">
            ADF 的原假设为单位根，KPSS 为平稳。Engle–Granger
            检验两条对数价格是否存在长期关系，采用两资产最近一段连续共同样本。
          </p>
        </Panel>
      </div>
      <Panel
        title={'滚动回归 · ' + asset + ' 对 ' + peer}
        aside={<small>{window} 个共同交易日 · OLS 含截距</small>}
      >
        <TerminalSeries
          title="滚动 Beta"
          labels={data.regression.map((p) => p.day)}
          selected={reg}
          onPick={pickReg}
          format={num}
          lines={[{ name: 'Beta', color: '#57c5d7', values: data.regression.map((p) => p.beta) }]}
        />
        <p className="ds-note">
          所选日的日收益截距 {pct(data.regression[reg]?.intercept ?? null)}。交易日不连续时重新积累窗口。
        </p>
      </Panel>
    </div>
  );
}
