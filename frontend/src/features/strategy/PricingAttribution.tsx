import { useState } from 'react';
import { KPIs, Panel, Table } from './DeskStudy';
import { ResearchExplanation } from './FinancialStudyDetails';
import { TerminalSeries } from './TerminalSeries';
import {
  compounded,
  factorColor,
  number,
  percent,
  type PricingReport,
  type PricingStudy,
} from './pricingTypes';

const modelStatus: Record<string, string> = {
  READY: '已估计',
  CONSTANT_FACTOR: '因子无变动',
  COLLINEAR: '因子共线',
  INSUFFICIENT_DATA: '共同日不足',
};
export function PricingAttribution({
  report,
  study,
  window,
  refresh,
  inspect,
}: {
  report: PricingReport;
  study: PricingStudy;
  window: number;
  refresh: () => void;
  inspect: (key: string, day: string) => void;
}) {
  const [periodKey, setPeriod] = useState<'latest' | 'drawdown'>('latest');
  const [betaFactor, setBeta] = useState('market');
  const [betaCursor, setBetaCursor] = useState(Math.max(0, study.series.length - 1));
  const [cursor, setCursor] = useState(study.periods.latest?.n ?? 0);
  const period = study.periods[periodKey];
  const rows = period ? study.series.filter((p) => p.day > period.start && p.day <= period.end) : [];
  const holdings = study.method === 'HOLDINGS';
  const firstExposure = study.series.findIndex(
    (p) => (holdings ? p.holdingBeta : p.rolling)?.[betaFactor] != null,
  );
  const exposures = firstExposure < 0 ? [] : study.series.slice(firstExposure);
  const { market, multi } = study;
  const labels: Record<string, string> = {
    cashRate: '无风险项',
    alpha: '截距 α',
    residual: '剩余收益',
    ...Object.fromEntries(report.factors.map((f) => [f.key, f.name])),
  };
  const amounts = period
    ? [...report.factors.map((f) => f.key), 'alpha', 'cashRate', 'residual']
        .map((key) => ({ key, value: period.contributions[key] }))
        .filter((a) => a.value != null)
    : [];
  const scale = Math.max(...amounts.map((a) => Math.abs(a.value)), 1e-10);
  const active = report.factors.find((f) => f.key === betaFactor)!;
  return (
    <>
      <div className="ap-grid">
        <Panel
          title="同样本模型比较"
          aside={
            <small>
              {multi.n} 个共同收益日 · 最少 {multi.minimum} 日
            </small>
          }
        >
          <Table
            columns={['模型', '状态', '日截距 α', '市场 β', '解释度 R²']}
            rows={[['单市场', market] as const, ['市场 + 五种风格', multi] as const].map(([label, m]) => [
              label,
              modelStatus[m.state] ?? m.state,
              percent(m.alpha),
              number(m.beta?.market),
              percent(m.r2),
            ])}
          />
          {multi.r2 != null && market.r2 != null && (
            <p className="ds-note">
              加入五种风格后，样本内解释度增加 {((multi.r2 - market.r2) * 100).toFixed(2)} 个百分点。
            </p>
          )}
          {multi.beta && (
            <Table
              columns={report.factors.map((f) => f.name + ' β')}
              rows={[report.factors.map((f) => number(multi.beta?.[f.key]))]}
            />
          )}
          <p className="ds-note">
            {holdings
              ? '账户自身回归未能估计。下方按前一收盘实际持仓权重和各股票此前的风格暴露估算贡献，现金按闲置处理。'
              : '两个模型使用相同收盘区间和无风险利率。截距与暴露在所选样本内估计。'}
          </p>
        </Panel>
        <Panel
          title={holdings ? '期初持仓加权暴露' : '滚动因子暴露'}
          aside={
            <select aria-label="暴露因子" value={betaFactor} onChange={(e) => setBeta(e.target.value)}>
              {report.factors.map((f) => (
                <option key={f.key} value={f.key}>
                  {f.name}
                </option>
              ))}
            </select>
          }
        >
          <TerminalSeries
            title={active.name + ' β · ' + window + ' 日窗口'}
            baseline={0}
            height={132}
            format={number}
            labels={exposures.map((p) => p.day)}
            selected={betaCursor}
            onPick={setBetaCursor}
            lines={[
              {
                name: active.name,
                color: factorColor[active.key],
                values: exposures.map((p) => (holdings ? p.holdingBeta : p.rolling)?.[betaFactor] ?? null),
              },
            ]}
          />
        </Panel>
      </div>
      <Panel
        title="区间收益归因"
        aside={
          <div className="ap-switch">
            {(['latest', 'drawdown'] as const).map((k) => (
              <button
                key={k}
                aria-pressed={periodKey === k}
                onClick={() => {
                  setPeriod(k);
                  setCursor(study.periods[k]?.n ?? 0);
                }}
              >
                {k === 'latest' ? '最近连续区间' : '最大回撤区间'}
              </button>
            ))}
          </div>
        }
      >
        {period ? (
          <>
            <KPIs
              items={[
                [
                  periodKey === 'drawdown' ? '峰值 → 谷底' : '连续收盘区间',
                  period.start + ' → ' + period.end,
                ],
                ['实际累计收益', percent(period.actual)],
                ['模型累计收益', percent(period.fitted)],
                ['剩余贡献', percent(period.contributions.residual)],
                holdings
                  ? ['最低持仓覆盖率', percent(period.minHoldingCoverage)]
                  : ['收益日', String(period.n)],
              ]}
            />
            <div className="ap-grid">
              <TerminalSeries
                title="区间累计收益"
                height={168}
                baseline={0}
                labels={[period.start, ...rows.map((p) => p.day)]}
                selected={cursor}
                onPick={setCursor}
                format={percent}
                lines={[
                  {
                    name: '实际收益',
                    color: '#69d0e3',
                    values: [0, ...compounded(rows.map((p) => p.actual))],
                  },
                  {
                    name: holdings ? '持仓模型估算' : '模型拟合',
                    color: '#ba9bfc',
                    dashed: true,
                    values: [0, ...compounded(rows.map((p) => p.fitted))],
                  },
                ]}
              />
              <div className="ap-contrib">
                <h5>对区间实际收益的贡献</h5>
                {amounts.map(({ key, value }) => (
                  <div key={key}>
                    {factorColor[key] ? (
                      <button title="查看区间末日的因子分组" onClick={() => inspect(key, period.end)}>
                        {labels[key]} ↗
                      </button>
                    ) : (
                      <span>{labels[key]}</span>
                    )}
                    <i>
                      <b
                        style={{
                          width: (Math.abs(value) / scale) * 49 + '%',
                          left: value < 0 ? 50 - (Math.abs(value) / scale) * 49 + '%' : '50%',
                          background: value < 0 ? '#79cbb8' : '#ffa698',
                        }}
                      />
                    </i>
                    <b>
                      {value > 0 ? '+' : ''}
                      {percent(value)}
                    </b>
                  </div>
                ))}
              </div>
            </div>
            <p className="ds-note">
              各项日贡献按当日期初实际权益累加，合计等于实际累计收益。图中模型线按每日拟合收益独立复利。剩余项可包含模型未解释的行情、盘中交易和费用。
            </p>
            {report.explanationId && (
              <ResearchExplanation
                key={report.explanationId + periodKey}
                id={report.explanationId}
                view={periodKey === 'drawdown' ? 'drawdown' : 'pricing'}
                refresh={refresh}
              />
            )}
          </>
        ) : (
          <>
            <p role="status">
              {periodKey === 'drawdown' && study.periods.latest
                ? '当前可归因区间没有出现回撤。'
                : '当前区间缺少可连续归因的收盘收益。'}
            </p>
            {!study.periods.latest && study.series.some((p) => p.actual != null) && (
              <TerminalSeries
                title="实际日收益"
                selected={cursor}
                onPick={setCursor}
                format={percent}
                columns
                baseline={0}
                labels={study.series.map((p) => p.day)}
                lines={[
                  {
                    name: '实际日收益',
                    color: factorColor.market,
                    values: study.series.map((p) => p.actual),
                  },
                ]}
              />
            )}
          </>
        )}
      </Panel>
    </>
  );
}
