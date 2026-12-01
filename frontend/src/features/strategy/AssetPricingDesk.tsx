import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api } from '../../shared/api/client';
import { PricingAttribution } from './PricingAttribution';
import { PricingCrossSection } from './PricingCrossSection';
import { PricingFactorCurves } from './PricingFactorCurves';
import type { PricingReport } from './pricingTypes';
import type { PaperVersion } from './PaperLab';
import './AssetPricingDesk.css';

type Props = {
  start: string;
  end: string;
  asset?: string;
  accounts?: PaperVersion[];
  names?: Record<string, string>;
  annualRiskFree?: number;
  market?: string;
  universe?: string;
  poolDay?: string;
  benchmark?: string;
};
const benchmarks: Record<string, string> = {
  'SH:000300': '沪深300',
  'SH:000001': '上证指数',
  'SZ:399006': '创业板指',
};
function initial(p: Props) {
  const earliest = new Date(p.end + 'T00:00:00Z');
  earliest.setUTCDate(earliest.getUTCDate() - 366);
  const start = earliest.toISOString().slice(0, 10);
  return {
    start: p.start < start ? start : p.start,
    end: p.end,
    asset: p.asset ?? null,
    account: null as number | null,
    window: 20,
    annualRiskFree: p.annualRiskFree ?? 0,
    market: p.market ?? 'ALL',
    universe: p.universe ?? 'VALUATION',
    poolDay: p.poolDay || null,
    benchmark: p.benchmark ?? 'SH:000300',
  };
}
export function AssetPricingDesk(p: Props) {
  const [form, setForm] = useState(() => initial(p));
  const [submitted, run] = useState(form);
  const [attempt, retry] = useState(0);
  const [subject, chooseSubject] = useState(p.asset ?? '');
  const [custom, setCustom] = useState('');
  const [invalid, setInvalid] = useState('');
  const [report, load] = useState<PricingReport>();
  const [error, fail] = useState('');
  const [day, pickDay] = useState(0);
  const [factor, pickFactor] = useState('momentum');
  const curve = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    load(undefined);
    fail('');
    api<PricingReport>('/api/quant/asset-pricing', {
      method: 'POST',
      body: JSON.stringify(submitted),
      signal: controller.signal,
    })
      .then((r) => {
        if (!controller.signal.aborted) {
          load(r);
          pickDay(Math.max(0, r.rows.length - 1));
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          fail(e instanceof Error ? e.message : '读取定价模型失败');
        }
      });
    return () => controller.abort();
  }, [submitted, attempt]);
  function submit(e: FormEvent) {
    e.preventDefault();
    let asset: string | null = null,
      account: number | null = null;
    if (subject.startsWith('#')) {
      account = Number(subject.slice(1));
    } else if (subject === 'custom') {
      asset = custom.trim().toUpperCase();
      if (/^[036]\d{5}$/.test(asset)) {
        asset = (asset.startsWith('6') ? 'SH:' : 'SZ:') + asset;
      }
      if (!/^(SH|SZ):\d{6}$/.test(asset)) {
        setInvalid('请输入六位沪深股票代码，例如 600000。');
        return;
      }
    } else {
      asset = subject || null;
    }
    setInvalid('');
    run({ ...form, asset, account });
  }
  const subjectNames = { ...benchmarks, ...p.names };
  const subjectName = submitted.account
    ? (p.accounts?.find((v) => v.id === submitted.account)?.spec.rule.name ?? report?.name)
    : (subjectNames[submitted.asset ?? ''] ?? report?.name);
  return (
    <section className="asset-pricing desk-study" aria-label="多因子资产定价">
      <header className="ds-heading">
        <h3>{p.asset ? '多因子资产定价' : '定价因子收益'}</h3>
        <small>
          {report
            ? [subjectName, benchmarks[submitted.benchmark] + '基准', report.start + ' — ' + report.end]
                .filter(Boolean)
                .join(' · ')
            : '日频 · 收盘到收盘'}
        </small>
      </header>
      <form className="ds-controls ap-controls" onSubmit={submit}>
        {p.asset && (
          <label>
            定价对象
            <select value={subject} onChange={(e) => chooseSubject(e.target.value)}>
              <optgroup label="指数与自选股">
                {Object.entries(subjectNames).map(([k, n]) => (
                  <option key={k} value={k}>
                    {n}
                  </option>
                ))}
              </optgroup>
              <option value="custom">其他沪深股票…</option>
              {!!p.accounts?.length && (
                <optgroup label="模拟账户">
                  {p.accounts.map((v) => (
                    <option key={v.id} value={'#' + v.id}>
                      #{v.id} · {v.spec.rule.name}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          </label>
        )}
        {subject === 'custom' && (
          <input
            aria-label="其他股票代码"
            placeholder="六位代码"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
            required
          />
        )}
        <label>
          起始日
          <input
            type="date"
            value={form.start}
            max={form.end}
            onChange={(e) => setForm({ ...form, start: e.target.value })}
            required
          />
        </label>
        <label>
          截止日
          <input
            type="date"
            value={form.end}
            min={form.start}
            onChange={(e) => setForm({ ...form, end: e.target.value })}
            required
          />
        </label>
        <label>
          因子股票池
          <select value={form.universe} onChange={(e) => setForm({ ...form, universe: e.target.value })}>
            <option value="VALUATION">历史估值池</option>
            <option value="DISCOVERY">历史发现池</option>
          </select>
        </label>
        <label>
          市场
          <select value={form.market} onChange={(e) => setForm({ ...form, market: e.target.value })}>
            <option value="ALL">沪深</option>
            <option value="SH">沪市</option>
            <option value="SZ">深市</option>
          </select>
        </label>
        <label>
          基准
          <select value={form.benchmark} onChange={(e) => setForm({ ...form, benchmark: e.target.value })}>
            {Object.entries(benchmarks).map(([k, n]) => (
              <option key={k} value={k}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label>
          暴露窗口
          <select value={form.window} onChange={(e) => setForm({ ...form, window: +e.target.value })}>
            {[20, 40, 60].map((n) => (
              <option key={n} value={n}>
                {n} 日
              </option>
            ))}
          </select>
        </label>
        <button type="submit">计算定价</button>
        {form.poolDay && <small>固定名单 {form.poolDay}</small>}
      </form>
      {invalid && <p role="alert">{invalid}</p>}
      {error ? (
        <p role="alert">
          {error} <button onClick={() => retry((n) => n + 1)}>重试定价</button>
        </p>
      ) : !report ? (
        <p role="status">正在按历史名单分组并计算收盘收益…</p>
      ) : (
        <>
          {report.study && (
            <PricingAttribution
              study={report.study}
              report={report}
              window={submitted.window}
              refresh={() => retry((n) => n + 1)}
              inspect={(key, date) => {
                pickFactor(key);
                pickDay(
                  Math.max(
                    0,
                    report.rows.findIndex((r) => r.day === date),
                  ),
                );
                curve.current?.scrollIntoView({ block: 'center' });
              }}
            />
          )}
          {report.crossSection && report.rows.length > 0 && (
            <PricingCrossSection data={report.crossSection} factors={report.factors} factor={factor} selectFactor={pickFactor} day={day} selectDay={pickDay} />
          )}
          {report.rows.length > 0 ? (
            <div ref={curve}>
              <PricingFactorCurves
                report={report}
                day={day}
                factor={factor}
                selectDay={pickDay}
                selectFactor={pickFactor}
              />
            </div>
          ) : (
            <p role="status">所选区间没有可用交易日。</p>
          )}
        </>
      )}
    </section>
  );
}
