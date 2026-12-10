import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { KPIs, Panel, Table } from './DeskStudy';
import { TerminalSeries } from './TerminalSeries';
import { FinancialCrossSection, qualityFields, type CrossSection } from './FinancialCrossSection';
import { HorizonComparison, ResearchExplanation, type HorizonStudy } from './FinancialStudyDetails';
import { FactorDiagnostics } from './FactorDiagnostics';
import './FinancialResearch.css';

const features = {
  ...qualityFields,
  avg_amount_20: '20 日均成交额',
  pe: '市盈率 TTM',
  pb: '市净率 MRQ',
  cap: '总市值',
  roe: '加权 ROE',
  revenue: '营收同比',
  return_1: '日涨跌',
  momentum_5: '5 日动量',
  relative_momentum_20: '20 日动量',
  momentum_60: '60 日动量',
  volatility_20: '20 日日波动',
  drawdown_60: '60 日最大回撤',
  amount_ratio_20: '成交额比',
};
const indices = { 'SH:000300': '沪深300', 'SH:000001': '上证指数', 'SZ:399006': '创业板指' };
const events = { LIMIT_UP: '涨停', BROKEN_LIMIT: '开板', EARNINGS: '财报公告' };
const pct = (x: number | null | undefined) => (x == null ? '—' : (x * 100).toFixed(2) + '%');
const count = (n: number) => n.toLocaleString('zh-CN');
const today = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' });
function fromDay(end: string) {
  const day = new Date(end + 'T12:00:00Z');
  day.setUTCDate(day.getUTCDate() - 61);
  return day.toISOString().slice(0, 10);
}
export function initialPanelQuery(end = today()) {
  return {
    start: fromDay(end),
    end,
    poolDay: '',
    market: 'ALL',
    universe: 'DISCOVERY',
    ranking: 'POOL',
    horizon: 1,
    preprocess: 'RAW',
    earnings: 'ALL',
    snapshotDay: null as string | null,
    benchmark: 'SH:000300' as keyof typeof indices,
    feature: 'relative_momentum_20' as keyof typeof features,
    window: 10,
    event: 'LIMIT_UP' as keyof typeof events,
    radius: 3,
  };
}
export type ResearchQuery = ReturnType<typeof initialPanelQuery>;
interface Point {
  day: string;
  pool: number | null;
  benchmark: number | null;
  volatility: number | null;
  n: number;
  eligible: number;
  sourceDay: string | null;
}
interface EventItem {
  day: string;
  name: string | null;
  code: string;
  industry?: string | null;
  regime?: string | null;
  modelAR?: number[] | null;
  marketFit?: { alpha: number; beta: number; samples: number } | null;
  ar: number[];
  car: number;
  notice?: string;
  period?: string;
  profit?: number | null;
}
interface Result {
  explanationId?: string;
  crossSection?: CrossSection;
  factorStudy?: HorizonStudy;
  days: number;
  stocks: number;
  eligible: number;
  archiveDays: string[];
  series: Point[];
  distribution: { n: number; bins: number[]; mean: number | null; quantiles: (number | null)[] };
  fields: { key: keyof typeof features; label: string }[];
  correlations: { rho: number | null; n: number }[][];
  groups: { mean: number | null; days: number; n: number }[];
  events: {
    covered: string[];
    eligible: number;
    curve: { offset: number; aar: number; caar: number }[];
    observations: EventItem[];
  };
}

function Options({ items }: { items: Record<string, string> }) {
  return (
    <>
      {Object.entries(items).map(([key, label]) => (
        <option key={key} value={key}>
          {label}
        </option>
      ))}
    </>
  );
}

function Correlations({ result }: { result: Result }) {
  return (
    <Panel title="因子秩相关" aside={<small>Spearman · 逐截面等权均值</small>}>
      <div className="fr-matrix">
        <table>
          <thead>
            <tr>
              <th scope="col">因子</th>
              {result.fields.map((f) => (
                <th scope="col" key={f.key}>
                  {f.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.fields.map((f, i) => (
              <tr key={f.key}>
                <th scope="row">{f.label}</th>
                {result.correlations[i].map((cell, j) => (
                  <td
                    key={j}
                    title={f.label + ' × ' + result.fields[j].label + ' · ' + cell.n + ' 个有效截面'}
                    style={
                      cell.rho == null
                        ? undefined
                        : {
                            backgroundColor:
                              'color-mix(in srgb, ' +
                              (cell.rho >= 0 ? 'var(--fr-positive)' : 'var(--fr-negative)') +
                              ' ' +
                              (8 + 56 * Math.abs(cell.rho)) +
                              '%, transparent)',
                          }
                    }
                  >
                    {cell.rho?.toFixed(2) ?? '—'}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="ds-note">每对因子在同日成对取样。缺失、常量或少于三只股票的截面跳过。</p>
    </Panel>
  );
}

function SampleStatistics({
  result,
  query,
  openDay,
}: {
  result: Result;
  query: ResearchQuery;
  openDay: (s: string) => void;
}) {
  const [mode, setMode] = useState('收益');
  const [index, setIndex] = useState(result.series.length - 1);
  const point = result.series[index];
  const dist = result.distribution;
  const names = ['低于 −3%', '−3% 至 −1%', '−1% 至 0%', '0% 至 1%', '1% 至 3%', '3% 及以上'];
  const max = Math.max(1, ...dist.bins);
  return (
    <>
      <KPIs
        items={[
          ['有效股票', count(result.stocks) + ' 只'],
          ['有效交易日', result.days + ' 天'],
          ['股票 × 交易日', count(dist.n)],
          ['行情覆盖率', result.eligible ? pct(dist.n / result.eligible) : '—'],
          ['平均日超额', pct(dist.mean)],
        ]}
      />
      <div className="fr-grid fr-sample-grid">
        <Panel
          title="股票池时间序列"
          aside={
            <div className="fr-switch">
              {['收益', '波动'].map((x) => (
                <button key={x} aria-pressed={mode === x} onClick={() => setMode(x)}>
                  {x}
                </button>
              ))}
            </div>
          }
        >
          <TerminalSeries
            labels={result.series.map((s) => s.day)}
            selected={index}
            onPick={setIndex}
            format={pct}
            title={mode === '收益' ? '当日等权收益' : query.window + ' 日滚动年化波动'}
            height={164}
            baseline={0}
            lines={
              mode === '收益'
                ? [
                    { name: '股票池', color: '#52cbd9', values: result.series.map((s) => s.pool) },
                    {
                      name: indices[query.benchmark],
                      color: '#9aafd5',
                      dashed: true,
                      values: result.series.map((s) => s.benchmark),
                    },
                  ]
                : [{ name: '年化波动', color: '#b098e3', values: result.series.map((s) => s.volatility) }]
            }
          />
          <footer className="fr-foot">
            <small>
              当日可比 {point?.n ?? 0} / {point?.eligible ?? 0} 只
            </small>
            {point?.sourceDay && (
              <button onClick={() => openDay(point.sourceDay!)}>查看 {point.sourceDay} 成分 ↗</button>
            )}
          </footer>
        </Panel>
        <Panel title="日超额收益分布" aside={<small>个股收盘收益 − 基准收益</small>}>
          <div className="fr-hist">
            {dist.bins.map((n, i) => (
              <div key={names[i]}>
                <span>{names[i]}</span>
                <i>
                  <b style={{ width: (100 * n) / max + '%' }} />
                </i>
                <strong>{count(n)}</strong>
              </div>
            ))}
          </div>
          <footer className="fr-foot">
            {['5% 分位', '中位数', '95% 分位'].map((q, i) => (
              <small key={q}>
                {q} <b>{pct(dist.quantiles[i])}</b>
              </small>
            ))}
          </footer>
        </Panel>
        <Panel title="按因子分组的后续收益" aside={<small>{features[query.feature]}</small>}>
          <Table
            columns={['开盘前排名', query.horizon + ' 日超额', '样本数', '交易日']}
            rows={result.groups.map((g, i) => [
              ['低值组', '中间组', '高值组'][i],
              <strong>{pct(g.mean)}</strong>,
              count(g.n),
              g.days,
            ])}
          />
          <p className="ds-note">
            按开盘前可用的因子值分三组。同值同组，各组先对股票等权，再对交易日等权。从信号日开盘持有至第{' '}
            {query.horizon} 个交易日收盘，减去同期指数收益。
          </p>
        </Panel>
      </div>
      <Correlations result={result} />
      {result.factorStudy && (
        <HorizonComparison study={result.factorStudy} horizon={query.horizon} ranking={query.ranking} />
      )}
    </>
  );
}

function EventAnalysis({ result, query }: { result: Result; query: ResearchQuery }) {
  const { covered, eligible } = result.events;
  const [model, setModel] = useState('ADJUSTED');
  const [industry, setIndustry] = useState('');
  const [regime, setRegime] = useState('');
  const observations = result.events.observations.flatMap(row => {
    if ((industry && row.industry !== industry) || (regime && row.regime !== regime)) {
      return [];
    }
    const ar = model === 'MODEL' ? row.modelAR : row.ar;
    return ar ? [{...row, ar, car:ar.reduce((a,b)=>a+b,0)}] : [];
  });
  let sum = 0;
  const curve = (model === 'ADJUSTED' && !industry && !regime) ? result.events.curve :
    (observations[0]?.ar ?? []).map((_,i) => {
      const aar = observations.reduce((total,r)=>total+r.ar[i],0)/observations.length;
      sum += aar;
      return { offset:i-query.radius, aar, caar:sum };
    });
  const [index, pick] = useState(query.radius);
  const [selected, select] = useState<EventItem>();
  const [page, turn] = useState(0);
  const size = 10;
  const dates = [...observations].reverse();
  function filter(set: (v:string)=>void, value:string) {
    set(value);
    select(undefined);
    turn(0);
    pick(query.radius);
  }
  const cumulative = selected?.ar.map((_, i, arr) => arr.slice(0, i + 1).reduce((a, b) => a + b, 0));
  const offset = (i: number) => (i > 0 ? 'T+' + i : i < 0 ? 'T' + i : 'T0');
  return (
    <>
      <div className="pf-controls">
        <label>正常收益模型<select value={model} onChange={e=>filter(setModel,e.target.value)}>
          <option value="ADJUSTED">市场调整法</option><option value="MODEL">市场回归模型</option>
        </select></label>
        <label>事件行业<select value={industry} onChange={e=>filter(setIndustry,e.target.value)}>
          <option value="">全部行业</option>{[...new Set(result.events.observations.map(r=>r.industry).filter(Boolean))].sort().map(v=><option key={v} value={v!}>{v}</option>)}
        </select></label>
        <label>事件前市场状态<select value={regime} onChange={e=>filter(setRegime,e.target.value)}>
          <option value="">全部状态</option><option>上涨</option><option>下跌</option></select></label>
      </div>
      <KPIs
        items={[
          [query.event === 'EARNINGS' ? '有公告的反应日' : '事件归档日', covered.length + ' 天'],
          ['池内事件', count(eligible)],
          ['完整窗口', count(observations.length)],
          ['事件日平均异常收益', pct(curve[query.radius]?.aar)],
          ['窗口累计平均异常收益', pct(curve[curve.length - 1]?.caar)],
        ]}
      />
      <div className="fr-grid">
        <Panel
          title={
            selected ? (selected.name ?? '名称缺失') + ' · ' + selected.day : events[query.event] + '事件窗口'
          }
          aside={
            selected ? (
              <button onClick={() => select(undefined)}>返回全部事件</button>
            ) : (
              <small>基准 · {indices[query.benchmark]}</small>
            )
          }
        >
          <TerminalSeries
            labels={curve.map((p) => offset(p.offset))}
            selected={index}
            onPick={pick}
            format={pct}
            title="异常收益路径"
            baseline={0}
            height={174}
            lines={[
              {
                name: selected ? '异常收益 AR' : '平均异常收益 AAR',
                color: '#52cbd9',
                values: selected?.ar ?? curve.map((p) => p.aar),
              },
              {
                name: selected ? '累计异常收益 CAR' : '累计平均异常收益 CAAR',
                color: '#ba9cde',
                values: cumulative ?? curve.map((p) => p.caar),
              },
            ]}
          />
          <p className="ds-note">
            {query.event === 'EARNINGS'
              ? '数据源只提供公告日期，T0 统一取公告后的首个交易日。增长与下降按当时已披露的归母净利润同比分类。'
              : 'T0 为事件发生日。'}
            {model === 'MODEL' ? '用事件窗口之前最多 60 个交易日估计截距和市场 Beta，至少需要 20 对收盘收益。AR 为个股收益减模型预期收益。' : 'AR 等于个股收盘收益减同期基准收益。'} 市场状态按事件前 20 日基准累计收益划分，CAR 为窗口内 AR 之和。平均曲线在每个时点使用同一批完整事件。
          </p>
        </Panel>
        <Panel
          title="事件样本覆盖"
          aside={
            <small>
              {covered.length} 个{query.event === 'EARNINGS' ? '公告反应日' : '归档日'}
            </small>
          }
        >
          <div className="fr-coverage">
            <strong>{eligible ? pct(observations.length / eligible) : '—'}</strong>
            <span>池内事件具有完整行情窗口</span>
          </div>
          <progress max={Math.max(1, eligible)} value={observations.length} aria-label="完整事件窗口覆盖" />
          <p className="ds-note">
            排除 {count(eligible - observations.length)}{' '}
            个未满足当前筛选、估计样本或窗口要求的事件。仅统计交易日开盘前已在研究池中的股票。
          </p>
          <div className="fr-dates">
            {covered.map((day) => (
              <time key={day}>{day}</time>
            ))}
          </div>
          {!covered.length && <p className="ds-note">所选区间尚无完整事件归档。</p>}
        </Panel>
      </div>
      <Panel title="事件明细" aside={<small>最近在前 · 点击股票查看单次事件</small>}>
        <Table
          columns={[
            query.event === 'EARNINGS' ? '首个反应日' : '事件日',
            '股票',
            ...(query.event === 'EARNINGS' ? ['报告期', '公告日', '归母净利润同比'] : ['事件类型']),
            '事件日 AR',
            '窗口 CAR',
          ]}
          rows={dates.slice(page * size, (page + 1) * size).map((e) => [
            e.day,
            <button
              aria-pressed={selected === e}
              onClick={() => {
                select(e);
                pick(query.radius);
              }}
            >
              {e.name ?? '名称缺失'} ↗
            </button>,
            ...(query.event === 'EARNINGS' ? [e.period, e.notice, pct(e.profit)] : [events[query.event]]),
            pct(e.ar[query.radius]),
            pct(e.car),
          ])}
        />
        <footer className="fr-foot">
          <small>{count(observations.length)} 个完整事件</small>
          <span>
            <button disabled={!page} onClick={() => turn(page - 1)}>
              上一页
            </button>{' '}
            {page + 1} / {Math.max(1, Math.ceil(dates.length / size))}{' '}
            <button disabled={(page + 1) * size >= dates.length} onClick={() => turn(page + 1)}>
              下一页
            </button>
          </span>
        </footer>
      </Panel>
    </>
  );
}

export function FinancialResearch({
  query,
  apply,
  openDay,
  factorView = false,
}: {
  factorView?: boolean;
  query: ResearchQuery;
  apply: (next: ResearchQuery) => void;
  openDay?: (day: string) => void;
}) {
  const [draft, edit] = useState(query);
  const [tab, show] = useState<'样本统计' | '历史截面' | '事件研究'>('样本统计');
  const [loaded, save] = useState<{ query: ResearchQuery; data: Result }>();
  const result = loaded?.query === query ? loaded.data : undefined;
  const [error, fail] = useState('');
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    fail('');
    save(undefined);
    api<Result>('/api/quant/financial-research', {
      method: 'POST',
      signal: ctrl.signal,
      body: JSON.stringify({ ...query, poolDay: query.poolDay || null }),
    })
      .then((value) => {
        if (!ctrl.signal.aborted) {
          save({ query, data: value });
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          fail(e.message || '读取研究样本失败');
        }
      });
    return () => ctrl.abort();
  }, [query, attempt]);
  function change<K extends keyof ResearchQuery>(key: K, value: ResearchQuery[K]) {
    edit((old) => ({ ...old, [key]: value }));
  }
  const knownDays = [...(result?.archiveDays ?? [])].filter((day) => day <= draft.end).sort();
  const defaultFixedDay =
    [...knownDays].reverse().find((day) => day <= draft.start) ?? knownDays[0] ?? draft.start;
  const changed = JSON.stringify(draft) !== JSON.stringify(query);
  return (
    <section
      className="desk-study fr-workspace"
      aria-label={factorView ? '历史因子研究' : '股票池与事件研究'}
    >
      <header className="ds-heading">
        <div>
          <h3>{factorView ? '历史因子研究' : '股票池与事件研究'}</h3>
          <small>
            {query.universe === 'VALUATION' ? '沪深历史估值池' : '股票发现候选池'} ·{' '}
            {query.poolDay ? query.poolDay + ' 固定归档池' : '按历史发布时间滚动选取成分'} · {query.start} 至{' '}
            {query.end} · {indices[query.benchmark]}
          </small>
        </div>
        {!factorView && (
          <nav className="fr-switch" aria-label="研究方法">
            {(['样本统计', '历史截面', '事件研究'] as const).map((t) => (
              <button key={t} type="button" aria-pressed={t === tab} onClick={() => show(t)}>
                {t}
              </button>
            ))}
          </nav>
        )}
      </header>
      <form
        className="fr-controls"
        onSubmit={(e) => {
          e.preventDefault();
          const next = {
            ...draft,
            snapshotDay:
              draft.snapshotDay && draft.snapshotDay >= draft.start && draft.snapshotDay <= draft.end
                ? draft.snapshotDay
                : null,
          };
          edit(next);
          apply(next);
        }}
      >
        <label>
          样本来源
          <select
            value={draft.universe}
            onChange={(e) => edit((prev) => ({ ...prev, universe: e.target.value, poolDay: '' }))}
          >
            <Options items={{ DISCOVERY: '股票发现候选池', VALUATION: '沪深历史估值池' }} />
          </select>
        </label>
        <label>
          股票池
          <select
            value={draft.poolDay ? 'fixed' : 'rolling'}
            onChange={(e) => change('poolDay', e.target.value === 'fixed' ? defaultFixedDay : '')}
          >
            <option value="rolling">滚动归档池</option>
            <option value="fixed">固定归档池</option>
          </select>
        </label>
        {draft.poolDay && (
          <label>
            成分归档日
            <input
              type="date"
              list="fr-archive-days"
              required
              max={draft.end}
              value={draft.poolDay}
              onChange={(e) => change('poolDay', e.target.value)}
            />
          </label>
        )}
        <datalist id="fr-archive-days">
          {knownDays.map((day) => (
            <option key={day} value={day} />
          ))}
        </datalist>
        <label>
          市场
          <select value={draft.market} onChange={(e) => change('market', e.target.value)}>
            <Options items={{ ALL: '沪深 A 股', SH: '沪市', SZ: '深市' }} />
          </select>
        </label>
        <label>
          起始日
          <input
            type="date"
            required
            value={draft.start}
            max={draft.end}
            onChange={(e) => change('start', e.target.value)}
          />
        </label>
        <label>
          截止日
          <input
            type="date"
            required
            value={draft.end}
            min={draft.start}
            max={today()}
            onChange={(e) => change('end', e.target.value)}
          />
        </label>
        <label>
          基准
          <select
            value={draft.benchmark}
            onChange={(e) => change('benchmark', e.target.value as ResearchQuery['benchmark'])}
          >
            <Options items={indices} />
          </select>
        </label>
        {tab === '样本统计' ? (
          <>
            <label>
              分组指标
              <select
                value={draft.feature}
                onChange={(e) => change('feature', e.target.value as ResearchQuery['feature'])}
              >
                <Options items={features} />
              </select>
            </label>
            <label>
              因子预处理
              <select value={draft.preprocess} onChange={(e) => change('preprocess', e.target.value)}>
                <Options items={{ RAW: '原始值', STANDARD: '去极值与标准化', NEUTRAL: '行业与市值中性化' }} />
              </select>
            </label>
            <label>
              排名范围
              <select value={draft.ranking} onChange={(e) => change('ranking', e.target.value)}>
                <Options items={{ POOL: '全池排名', INDUSTRY: '行业内排名' }} />
              </select>
            </label>
            <label>
              持有期
              <select value={draft.horizon} onChange={(e) => change('horizon', Number(e.target.value))}>
                {[1, 5, 20].map((n) => (
                  <option key={n} value={n}>
                    {n} 个交易日
                  </option>
                ))}
              </select>
            </label>
            {!factorView && (
              <label>
                波动窗口
                <select value={draft.window} onChange={(e) => change('window', Number(e.target.value))}>
                  {[5, 10, 20].map((n) => (
                    <option key={n} value={n}>
                      {n} 日
                    </option>
                  ))}
                </select>
              </label>
            )}
          </>
        ) : tab === '历史截面' ? (
          <label>
            截面日期
            <input
              type="date"
              min={draft.start}
              max={draft.end}
              value={draft.snapshotDay ?? draft.end}
              onChange={(e) => change('snapshotDay', e.target.value || null)}
            />
          </label>
        ) : (
          <>
            <label>
              事件类型
              <select
                value={draft.event}
                onChange={(e) => change('event', e.target.value as ResearchQuery['event'])}
              >
                <Options items={events} />
              </select>
            </label>
            {draft.event === 'EARNINGS' && (
              <label>
                业绩分组
                <select value={draft.earnings} onChange={(e) => change('earnings', e.target.value)}>
                  <Options
                    items={{ ALL: '全部公告', GROWTH: '归母净利润同比增长', DECLINE: '归母净利润同比下降' }}
                  />
                </select>
              </label>
            )}
            <label>
              事件窗口
              <select value={draft.radius} onChange={(e) => change('radius', Number(e.target.value))}>
                {[1, 3, 5].map((n) => (
                  <option key={n} value={n}>
                    前后 {n} 日
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        <button className="fr-run" type="submit" disabled={!changed}>
          应用条件
        </button>
      </form>
      {error ? (
        <p role="alert" className="ds-note">
          {error} <button onClick={() => retry(attempt + 1)}>重试</button>
        </p>
      ) : !result ? (
        <p role="status" className="ds-note fr-loading">
          正在对齐归档成分与交易日行情…
        </p>
      ) : (
        <>
          {!result.days && (
            <p role="status" className="ds-note">
              该条件下没有可比的已发布股票池和连续收盘行情。可选择其他归档日，或扩大日期区间。
            </p>
          )}
          {factorView ? (
            <>
              {result.factorStudy && (
                <FactorDiagnostics
                  study={result.factorStudy}
                  feature={features[query.feature]}
                  ranking={query.ranking}
                  horizon={query.horizon}
                />
              )}
              <Correlations result={result} />
            </>
          ) : tab === '样本统计' ? (
            <SampleStatistics
              result={result}
              query={query}
              openDay={(day) => {
                if (query.universe === 'DISCOVERY') {
                  openDay?.(day);
                  return;
                }
                const next = { ...query, start: day < query.start ? day : query.start, snapshotDay: day };
                edit(next);
                apply(next);
                show('历史截面');
              }}
            />
          ) : tab === '历史截面' ? (
            result.crossSection && <FinancialCrossSection data={result.crossSection} />
          ) : (
            <EventAnalysis result={result} query={query} />
          )}
          {result.explanationId && (
            <ResearchExplanation
              key={result.explanationId + tab}
              id={result.explanationId}
              view={tab === '样本统计' ? 'sample' : tab === '事件研究' ? 'event' : 'snapshot'}
              refresh={() => retry(attempt + 1)}
            />
          )}
        </>
      )}
    </section>
  );
}
