import { useEffect, useState, type ReactNode } from 'react';
import { api } from '../../shared/api/client';
import type { PaperVersion } from './PaperLab';
import { KPIs, Panel } from './DeskStudy';
import { AttributionView, Capital, Construction, Risk } from './PortfolioPlanViews';
import { methods, pct, riskModels, views, yuan, type RiskModel, type Method, type Plan, type View } from './portfolioPlanTypes';
import { PortfolioIndustryLimits, type IndustryCaps } from './PortfolioIndustryLimits';
import { NumberField } from './PortfolioNumberField';
import { ManagedPortfolio } from './ManagedPortfolio';
import './PortfolioPlan.css';
import './PortfolioRiskCommand.css';

const endpoint = '/api/quant/paper/versions/desk-studies';
const defaults = {
  capital: 10000,
  split: 50,
  participation: 0.05,
  stockCap: 0.35,
  industryCap: 0.55,
  riskCap: 0.35,
  momentumCap: 1,
  riskDays: 10,
  fraction: 1,
};
const limits = {
  capital: [1000, 100000000],
  split: [1, 99],
  participation: [0.001, 0.2],
  stockCap: [0.001, 1],
  industryCap: [0.001, 1],
  riskCap: [0.001, 2],
  momentumCap: [0.01, 5],
  riskDays: [5, 60],
  fraction: [0, 1],
};
type Scenario = typeof defaults & {
  version: number;
  second: number;
  date: string;
  benchmark: string;
  method: Method;
  riskModel: RiskModel;
  industryCaps: IndustryCaps;
};
type Report = { result: Plan; stockNames: Record<string, string> };
type Lesson = { lesson: string; hypothesis: string; criterion: string; method: Method | 'HOLD'; model: string };
const urlKey = (field: string) => 'pf' + field.charAt(0).toUpperCase() + field.slice(1);
function initial(versions: PaperVersion[]): Scenario {
  const url = new URLSearchParams(window.location.search);
  const version = Number(url.get('pfVersion')) || versions[0].id;
  const other = versions.find((v) => v.id !== version);
  const second = url.has('pfSecond') ? Number(url.get('pfSecond')) : (other?.id ?? 0);
  const options = { ...defaults };
  for (const k of Object.keys(defaults) as (keyof typeof defaults)[]) {
    const raw = url.get(urlKey(k));
    if (
      raw !== null &&
      Number.isFinite(Number(raw)) &&
      Number(raw) >= limits[k][0] &&
      Number(raw) <= limits[k][1]
    ) {
      options[k] = Number(raw);
    }
  }
  if (![0, 0.5, 1].includes(options.fraction)) {
    options.fraction = 1;
  }
  const method = url.get('pfMethod') as Method;
  const savedModel = url.get('pfRiskModel') as RiskModel;
  const riskModel = Object.prototype.hasOwnProperty.call(riskModels, savedModel) ? savedModel : 'FACTOR_V1';
  if (riskModel === 'STYLE6_V1') {
    options.riskDays = Math.max(options.riskDays, 20);
  }
  let industryCaps: IndustryCaps = {};
  try {
    const values = JSON.parse(url.get('pfIndustryCaps') || '{}');
    if (values && typeof values === 'object' && !Array.isArray(values)) {
      industryCaps = Object.fromEntries(Object.entries(values).filter(([, v]) => typeof v === 'number' && v >= 0 && v <= 1)) as IndustryCaps;
    }
  } catch {
    // An invalid saved URL opens with the common sector limit.
  }
  return {
    ...options,
    industryCaps,
    version,
    second,
    date: url.get('pfDate') ?? '',
    benchmark: url.get('pfBenchmark') === 'FIRST' ? 'FIRST' : 'POOL',
    riskModel,
    method: Object.prototype.hasOwnProperty.call(methods, method) ? method : 'STRATEGY',
  };
}

function LessonPanel({ body, apply }: { body: string; apply: (m: Lesson['method']) => void }) {
  const [lesson, setLesson] = useState<Lesson>(),
    [pending, setPending] = useState(false),
    [error, setError] = useState('');
  async function compare() {
    setPending(true);
    setError('');
    try {
      setLesson(await api<Lesson>(endpoint + '/lesson', { method: 'POST', body }));
    } catch (err) {
      setError(err instanceof Error ? err.message : '解读失败');
    } finally {
      setPending(false);
    }
  }
  return (
    <Panel
      title="AI 方案比较"
      aside={
        <button type="button" disabled={pending} onClick={compare}>
          {pending ? '正在比较…' : lesson ? '重新解读' : '比较四种配置'}
        </button>
      }
    >
      {error && <p role="alert">{error}</p>}
      {lesson ? (
        <div className="pf-lesson">
          <p>
            <b>{lesson.model}</b> {lesson.lesson}
          </p>
          <p>{lesson.hypothesis}</p>
          <p>{lesson.criterion}</p>
          <button type="button" onClick={() => apply(lesson.method)}>
            查看{lesson.method === 'HOLD' ? '维持持仓' : methods[lesson.method]}方案 ↗
          </button>
        </div>
      ) : (
        <p className="ds-note">结合所选日的风险、换手与费用比较配置。可将建议带入当前方案。</p>
      )}
    </Panel>
  );
}
function PlanDesk({ versions }: { versions: PaperVersion[] }) {
  const [scenario, setScenario] = useState(() => initial(versions));
  const [view, setView] = useState<View>(() => {
    const key = new URLSearchParams(location.search).get('pfView') as View;
    return Object.prototype.hasOwnProperty.call(views, key) ? key : 'build';
  });
  const [loaded, setLoaded] = useState<{ body: string; report: Report }>();
  const [failure, setFailure] = useState<{ body: string; message: string }>();
  const [revision, retry] = useState(0);
  const [dateOptions, setDates] = useState<{ pair: string; dates: string[] }>();
  const managing = view === 'manage';
  const pair = scenario.version + '/' + scenario.second;
  const body = JSON.stringify({
    ...scenario,
    mode: 'portfolio',
    date: scenario.date || undefined,
    second: scenario.second || undefined,
  });
  const report = loaded?.body === body ? loaded.report : undefined;
  const problem = failure?.body === body ? failure.message : undefined;
  const p = report?.result;
  const dates = dateOptions?.pair === pair ? dateOptions.dates : [];
  const patch = (fields: Partial<Scenario>) => setScenario((s) => ({ ...s, ...fields }));
  useEffect(() => {
    const url = new URL(location.href);
    for (const [k, v] of Object.entries({ ...scenario, view })) {
      if (v === '' || (k === 'industryCaps' && !Object.keys(scenario.industryCaps).length)) {
        url.searchParams.delete(urlKey(k));
      } else {
        url.searchParams.set(urlKey(k), k === 'industryCaps' ? JSON.stringify(v) : String(v));
      }
    }
    window.history.replaceState(window.history.state, '', url);
  }, [scenario, view]);
  useEffect(() => {
    if (managing) {
      return;
    }
    const controller = new AbortController();
    setFailure(undefined);
    api<Report>(endpoint, { method: 'POST', body, signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) {
          setLoaded({ body, report: value });
          setDates({ pair, dates: value.result.dates });
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setFailure({ body, message: err instanceof Error ? err.message : '无法计算组合' });
        }
      });
    return () => controller.abort();
  }, [body, pair, revision, managing]);
  const name = (code: string) => report?.stockNames[code] || '名称待补';
  const benchmark = scenario.benchmark === 'POOL' ? '当日股票池等权' : '策略一目标组合';
  function field(key: keyof typeof defaults, label: string, multiplier = 1) {
    return (
      <NumberField
        label={label}
        value={scenario[key]}
        range={key === 'riskDays' && scenario.riskModel === 'STYLE6_V1' ? [20, 60] : limits[key]}
        multiplier={multiplier}
        onChange={(n) => patch({ [key]: n })}
      />
    );
  }
  function selector(label: string, value: string | number, options: ReactNode, onChange: (value: string) => void) {
    return (
      <label>
        {label}
        <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
          {options}
        </select>
      </label>
    );
  }
  const options = (list: PaperVersion[]) =>
    list.map((v) => (
      <option value={v.id} key={v.id}>
        #{v.id} · {v.spec.rule.name}
      </option>
    ));
  return (
    <section className="desk-study pf-desk">
      <header className="ds-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">PORTFOLIO BUILDER</span>
            <h3>组合方案</h3>
          </div>
          <p className="pr-heading-sub">双策略资金切分、风险预算约束与收盘调仓情景推演</p>
        </div>
        <small>{managing ? '收盘决策 · 模拟账户' : p ? p.at.slice(0, 16).replace('T', ' ') + ' 收盘情景' : '收盘情景'}</small>
      </header>
      <div className="pf-controls">
        {selector('策略一', scenario.version, options(versions), (v) =>
          patch({ version: +v, second: +v === scenario.second ? scenario.version : scenario.second, date: '' }),
        )}
        {selector(
          '策略二',
          scenario.second,
          <>
            <option value={0}>仅策略一</option>
            {options(versions.filter((v) => v.id !== scenario.version))}
          </>,
          (v) => patch({ second: +v, date: '' }),
        )}
        {field('capital', '初始本金（元）')}
        {scenario.second > 0 && field('split', '策略一预算（%）')}
        {!managing && selector(
          '持仓日',
          scenario.date,
          <>
            <option value="">自动选择收盘日</option>
            {(scenario.date && !dates.includes(scenario.date) ? [...dates, scenario.date] : dates).map((d) => (
              <option key={d}>{d}</option>
            ))}
          </>,
          (v) => patch({ date: v }),
        )}
        {selector(
          '归因基准',
          scenario.benchmark,
          <>
            <option value="POOL">当日股票池等权</option>
            <option value="FIRST">策略一目标组合</option>
          </>,
          (v) => patch({ benchmark: v }),
        )}
      </div>
      <nav className="pf-nav" aria-label="组合方案视图">
        {(Object.keys(views) as View[]).map((k) => (
          <button key={k} aria-pressed={view === k} onClick={() => setView(k)}>
            {views[k]}
          </button>
        ))}
      </nav>
      <div className="pf-tools">
        {selector(
          '配置',
          scenario.method,
          Object.entries(methods).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          )),
          (v) => patch({ method: v as Method }),
        )}
        {selector(
          '调整',
          scenario.fraction,
          <>
            <option value={0}>维持持仓</option>
            <option value={0.5}>调整一半</option>
            <option value={1}>调整至目标</option>
          </>,
          (v) => patch({ fraction: +v }),
        )}
        <details className="pf-budgets" open={view === 'risk'} key={view === 'risk' ? 'risk' : 'compact'}>
          <summary>风险与流动性参数</summary>
          <div className="pf-controls">
            {selector('风险模型', scenario.riskModel, Object.entries(riskModels).map(([k, v]) => (
              <option key={k} value={k}>{v}</option>
            )), (v) => patch({ riskModel: v as RiskModel, riskDays: v === 'STYLE6_V1' ? Math.max(20, scenario.riskDays) : scenario.riskDays }))}
            {field('stockCap', '单股上限（%）', 100)}
            {field('industryCap', '行业上限（%）', 100)}
            {field('riskCap', '年化波动上限（%）', 100)}
            {field('momentumCap', '动量暴露上限')}
            {field('participation', '成交参与率（%）', 100)}
            {field('riskDays', '风险窗口（交易日）')}
            <PortfolioIndustryLimits industries={(p?.sectors ?? []).map(s => s.name)}
              caps={scenario.industryCaps} limit={scenario.industryCap} change={industryCaps => patch({ industryCaps })} />
          </div>
        </details>
      </div>
      {managing ? (
        <ManagedPortfolio body={body} choices={versions.map(v=>({ id:v.id, name:v.spec.rule.name }))} member={id=>versions.find(v=>v.id===id)?.spec.rule.name ?? '策略 #'+id}
          loadPolicy={p=>{
            const values = { ...defaults };
            for (const key of Object.keys(defaults) as (keyof typeof defaults)[]) {
              values[key] = p[key];
            }
            setScenario({ ...values, version:p.version, second:p.second ?? 0, method:p.method, benchmark:p.benchmark, riskModel:p.riskModel ?? 'SHRINK_V1', industryCaps:p.industryCaps ?? {}, date:'' });
            setView('build');
          }}/>
      ) : problem ? (
        <div className="pr-alert-card" role="alert">
          <div className="pr-alert-copy">
            <strong>组合方案暂未生成</strong>
            <small>{problem}</small>
          </div>
          <button type="button" onClick={() => retry((i) => i + 1)}>重新计算</button>
        </div>
      ) : !p ? (
        <p className="pr-loading-card" role="status">正在合并持仓并比较配置…</p>
      ) : (
        <>
          <KPIs
            items={[
              ['调整前总权益', yuan(p.equity)],
              ['调整后股票仓位', pct(p.selected.weight)],
              ['调整后可用现金', yuan(p.selected.cash)],
              ['预计年化波动', pct(p.selected.vol)],
              ['预计调仓费用', yuan(p.selected.cost)],
            ]}
          />
          {p.receivable > 0 && <small>权益含应收股利 {yuan(p.receivable)}。</small>}
          {p.selected.blocked && <p className="pf-alert">{p.selected.blocked}</p>}
          {p.selected.breaches.length > 0 && (
            <p className="pf-alert">执行约束下仍超出预算 · {p.selected.breaches.join('、')}</p>
          )}
          {view === 'build' && <Construction plan={p} name={name} pick={(method) => patch({ method })} />}
          {view === 'capital' && <Capital plan={p} name={name} />}
          {view === 'risk' && <Risk plan={p} name={name} limits={scenario} />}
          {view === 'attribution' && <AttributionView plan={p} benchmark={benchmark} />}
          <LessonPanel
            key={body}
            body={body}
            apply={(method) => {
              patch(method === 'HOLD' ? { fraction: 0 } : { method });
              setView('build');
            }}
          />
        </>
      )}
    </section>
  );
}
export function PortfolioPlan({
  versions,
  loading,
  error,
}: {
  versions: PaperVersion[];
  loading: boolean;
  error: string;
}) {
  if (!versions.length && new URLSearchParams(location.search).get('pfView') === 'manage') {
    return <section className="desk-study pf-desk"><ManagedPortfolio member={id=>'策略 #'+id}/></section>;
  }
  if (!versions.length) {
    return (
      <div className="desk-study">
        <p role="status">{error || (loading ? '正在读取策略版本…' : '暂无带冻结行情与选股记录的策略版本。')}</p>
      </div>
    );
  }
  return <PlanDesk versions={versions} />;
}
