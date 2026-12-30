import { shareScale, WeightRiskBars } from './WeightRiskBars';
import { FactorRiskPanel, type FactorModel } from './FactorRiskPanel';
import { useEffect, useState, type CSSProperties } from 'react';
import { api } from '../../shared/api/client';
import './AccountPortfolioRisk.css';
import { ExecutionTape } from './ExecutionTape';
import { TerminalSeries } from './TerminalSeries';
import type { PaperPoint } from './PaperLab';
import type { ClassicRecipe } from './ClassicStrategies';
import './QuantTerminal.css';
import { AccountTrend } from './AccountTrend';

type Metric = number | null;
interface RiskSnapshot { day:string; points:PaperPoint[]; daily:{at:string;equity:number}[] }
interface Holding {
  code: string;
  name?: string;
  industry: string | null;
  industryAsOf?: string;
  weight: Metric;
  riskShare: Metric;
  marginalVol: Metric;
  value: Metric;
  quantity: number;
  stale: boolean;
  days: Metric;
}
interface Industry {
  industry: string | null;
  count: number;
  weight: Metric;
  riskShare: Metric;
}
interface Risk {
  factorModel?: FactorModel;
  days: number;
  marketDays: number;
  first: string | null;
  last: string | null;
  annualVol: Metric;
  beta: Metric;
  systematicShare: Metric;
  residualShare: Metric;
  var95: Metric;
  es95: Metric;
  correlations?: { left: string; right: string; rho: number }[];
  strongestPair: { left: string; right: string; rho: number } | null;
}
interface Shock {
  kind: 'MARKET' | 'EQUITY' | 'SECTOR' | 'HISTORY';
  shock?: number;
  change: number;
  day?: string;
  industry?: string;
}
interface Report {
  state: 'VALUED' | 'UNPRICED' | 'CASH';
  at: string;
  equity: number;
  cash: number;
  receivable: Metric;
  exposure: Metric;
  source: string | null;
  holdings: Holding[];
  industries: Industry[];
  fromDay: string;
  throughDay: string;
  risk: Risk | null;
  shocks: Shock[];
  drawdown: {
    current: number;
    maximum: number;
    peakAt: string | null;
    troughAt: string | null;
    recoveredAt: string | null;
    observations: number;
    underwaterDays: number;
  };
}
type Response = Report | { state: 'NO_OBSERVATION' };
const percent = (value: Metric, places = 1) => (value === null ? '—' : (value * 100).toFixed(places) + '%');
const currency = (value: Metric) =>
  value === null
    ? '—'
    : '¥ ' + value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const stamp = (at: string) => at.slice(0, 16).replace('T', ' ');
const tabs = ['持仓与行业', '市场与尾部风险', '压力与回撤'] as const;
type Tab = (typeof tabs)[number];

const holdingTone = (index: number) => `var(--risk-stock-${index % 6})`;

function CapitalRing({ rows, report, focus, name }: {
  rows: Holding[]; report: Report; focus?: string; name: (code: string) => string;
}) {
  const cash = report.cash;
  const receivable = report.receivable ?? 0;
  if (report.equity <= 0 || cash < 0 || receivable < 0 || rows.some(row => row.value === null || row.value < 0)) {
    return null;
  }
  const parts = rows.map((row, index) => ({ value: row.value!, color: holdingTone(index) }));
  parts.push({ value: cash, color: 'var(--risk-cash)' }, { value: receivable, color: 'var(--risk-receivable)' });
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  if (!total || Math.abs(total - report.equity) > .01 * (parts.length + 1)) {
    return null;
  }
  let cumulative = 0;
  const stops = parts.filter(part => part.value > 0).map(part => {
    const from = cumulative / total * 100;
    cumulative += part.value;
    return `${part.color} ${from}% ${cumulative / total * 100}%`;
  });
  const selectedIndex = rows.findIndex(row => row.code === focus);
  const selected = rows[selectedIndex];
  return <figure className="risk-capital" aria-label="按持仓市值、现金和应收权益分布">
    <div className="risk-ring" style={{ backgroundImage: `conic-gradient(${stops.join(', ')})` }}>
      <div><strong style={{ color: selected && holdingTone(selectedIndex) }}>{percent(selected ? selected.weight : report.exposure)}</strong>
        <span>{selected ? selected.name || name(selected.code) : '股票仓位'}</span></div>
    </div>
    <figcaption>
      <span><i style={{ background: 'var(--risk-cash)' }} />现金 {percent(cash / total)}</span>
      {receivable > 0 && <span><i style={{ background: 'var(--risk-receivable)' }} />应收 {percent(receivable / total)}</span>}
    </figcaption>
  </figure>;
}

function Positions({ report, name, focus, select }: { report: Report; name: (code: string) => string; focus?:string; select?:(code:string)=>void }) {
  const rows = [...report.holdings].sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0));
  const scale = shareScale(rows.flatMap(row => [row.weight, row.riskShare]));
  const largest = report.industries.find((group) => group.industry && group.weight !== null);
  return (
    <>
      <div className={select ? 'risk-allocation' : undefined}>
      {select && rows.length > 0 && <CapitalRing rows={rows} report={report} focus={focus} name={name} />}
      {largest && (
        <div className="arp-concentration">
          <span>最大已知行业仓位</span>
          <strong>{largest.industry}</strong>
          <b>{percent(largest.weight)}</b>
          <small>占账户权益 · {largest.count} 只股票</small>
        </div>
      )}
      </div>
      {rows.length > 0 && (
        <div className="arp-scroll">
          <table className="arp-table">
            <thead>
              <tr>
                <th>股票 / 行业</th>
                <th>持仓市值</th>
                <th>资金权重 / 风险贡献</th>
                <th title="从现金调入一个百分点仓位时，组合年化波动率的局部变化">增仓 1%¹</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={row.code} data-focus={row.code===focus}>
                  <th scope="row">
                    {select ? <button className="qt-stock-link" aria-pressed={row.code===focus} onClick={()=>select(row.code)}>
                      <i className="risk-key" aria-hidden="true" style={{ background: holdingTone(index) }}/>
                      {row.name || name(row.code)}
                    </button> : row.name || name(row.code)}
                    <small title={row.industryAsOf && '行业观测日 ' + row.industryAsOf}>
                      {row.industry || '行业待核实'}
                      {row.stale && ' · 沿用上次估值'}
                    </small>
                  </th>
                  <td>
                    {currency(row.value)}
                    <small>{row.quantity.toLocaleString('zh-CN')} 股</small>
                  </td>
                  <td><WeightRiskBars weight={row.weight} risk={row.riskShare} scale={scale}/></td>
                  <td>
                    {row.marginalVol == null
                      ? '—'
                      : (row.marginalVol > 0 ? '+' : '') + row.marginalVol.toFixed(2) + ' 个百分点'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > 0 && (
        <p className="arp-note">
          ¹ 从现金调入账户权益的 1%
          至该股，估算年化波动率的边际变化。风险贡献按协方差分摊，负值表示抵消了部分组合波动。
        </p>
      )}
      {!select && <IndustryExposure report={report} />}
      <div className="arp-balances">
        <span>
          账户权益 <b>{currency(report.equity)}</b>
        </span>
        <span>
          现金 <b>{currency(report.cash)}</b>
        </span>
        {!!report.receivable && (
          <span>
            应收权益 <b>{currency(report.receivable)}</b>
          </span>
        )}
      </div>
    </>
  );
}

function IndustryExposure({ report, focus }: { report: Report; focus?: string }) {
  if (!report.holdings.length) {
    return null;
  }
  const known = report.holdings.filter(row => row.industry).length;
  const selected = report.holdings.find(row => row.code === focus);
  return <section className="arp-industries" aria-label="行业集中度">
    <div className="arp-line">
      <h6>行业集中度</h6><small>已核实 {known} / {report.holdings.length} 只</small>
    </div>
    <div className="arp-industry-list">
      {report.industries.map(group => (
        <div key={group.industry || 'unknown'} data-focus={!!selected && selected.industry === group.industry}>
          <strong>{group.industry || '行业待核实'}</strong><small>{group.count} 只持仓</small>
          <b>{percent(group.weight)} <span>资金</span></b>
          <b>{percent(group.riskShare)} <span>风险</span></b>
        </div>
      ))}
    </div>
  </section>;
}

function CorrelationPair({ pair, name }: { pair: Risk['strongestPair']; name: (code: string) => string }) {
  if (!pair) {
    return null;
  }
  return <div className="arp-pair">
    <span>相关性绝对值最高</span>
    <b>{name(pair.left)} × {name(pair.right)}</b>
    <strong>{pair.rho.toFixed(2)}</strong>
  </div>;
}

function MarketRisk({ report, name, showPair = true }: { report: Report; name: (code: string) => string; showPair?: boolean }) {
  const risk = report.risk;
  if (!risk) {
    return (
      <p className="arp-note">
        {report.state === 'CASH' ? '该时点为空仓，无股票风险暴露。' : '缺少能与账户权益对平的历史持仓市值。'}
      </p>
    );
  }
  return (
    <>
      <div className="arp-summary">
        <div>
          <span>组合年化波动率</span>
          <strong>{percent(risk.annualVol, 2)}</strong>
        </div>
        <div>
          <span>相对沪深 300 的 Beta</span>
          <strong>{risk.beta?.toFixed(2) ?? '—'}</strong>
        </div>
        <div>
          <span>单日 95% VaR</span>
          <strong>{percent(risk.var95, 2)}</strong>
        </div>
        <div>
          <span>尾部平均损失 ES</span>
          <strong>{percent(risk.es95, 2)}</strong>
        </div>
      </div>
      {risk.factorModel ? (
        <FactorRiskPanel model={risk.factorModel} subject="按所选时点持仓权重估算" />
      ) : (
        <div className="arp-decomposition">
          <h6>市场能解释多少组合波动？</h6>
          {risk.systematicShare !== null ? (
            <>
              <div className="arp-split">
                <i style={{ width: percent(risk.systematicShare) }} />
              </div>
              <div className="arp-line">
                <span>
                  沪深 300 可解释的方差 <b>{percent(risk.systematicShare)}</b>
                </span>
                <span>
                  剩余方差 <b>{percent(risk.residualShare)}</b>
                </span>
              </div>
            </>
          ) : (
            <p>需要至少 20 个与基准对齐的交易日，并且两组收益均有波动。</p>
        )}
        <p>Beta 衡量组合对指数的历史敏感度。剩余方差还可能包含行业因素。</p>
      </div>
      )}
      {showPair && <CorrelationPair pair={risk.strongestPair} name={name} />}
      <p className="arp-note">
        个股使用前复权收盘收益。VaR 是历史单日损失的 95% 分位数，ES 是最差 5% 样本的平均损失。两者至少需要 60 个共同收益日。
      </p>
    </>
  );
}

function Stress({ report }: { report: Report }) {
  const dd = report.drawdown;
  return (
    <>
      {report.shocks.length > 0 && (
        <div className="arp-shocks">
          {report.shocks.map((s) => (
            <div key={s.kind}>
              <span>
                {s.kind === 'EQUITY'
                  ? '全部持股下跌 10%'
                  : s.kind === 'MARKET'
                    ? '沪深 300 下跌 5%'
                    : s.kind === 'SECTOR'
                      ? s.industry + '下跌 10%'
                      : '窗口内最差交易日'}
              </span>
              <small>
                {s.kind === 'HISTORY' ? s.day : s.kind === 'MARKET' ? '按历史 Beta 估算' : '其余资产价格固定'}
              </small>
              <strong data-gain={s.change > 0}>{currency(report.equity * s.change)}</strong>
              <b>{percent(s.change, 2)}</b>
            </div>
          ))}
        </div>
      )}
      <section className="arp-drawdown">
        <div className="arp-line">
          <h6>账户实际回撤</h6>
          <small>{dd.observations} 个权益观测点</small>
        </div>
        <div className="arp-summary">
          <div>
            <span>历史最大回撤</span>
            <strong>{percent(dd.maximum, 2)}</strong>
          </div>
          <div>
            <span>距最近高点</span>
            <strong>{percent(dd.current, 2)}</strong>
          </div>
          <div>
            <span>当前水下天数</span>
            <strong>
              {dd.underwaterDays} <small>自然日</small>
            </strong>
          </div>
        </div>
        {dd.peakAt && dd.troughAt && (
          <p>
            最大回撤从 {stamp(dd.peakAt)} 的高点至 {stamp(dd.troughAt)} 的低点，
            {dd.recoveredAt ? '于 ' + stamp(dd.recoveredAt) + ' 收复' : '截至所选时点仍未收复'}。
          </p>
        )}
      </section>
      <p className="arp-note">压力情景按所选持仓静态估算。实际回撤按账户初始本金和此后记录的权益逐点计算。</p>
    </>
  );
}

function RiskGrid({ report, name, focus, select, recipe, openDay, snapshot, setDay }: {
  report:Report; name:(code:string)=>string; focus:string; select:(code:string)=>void;
  recipe?:ClassicRecipe; openDay?:(day:string)=>void; snapshot?:RiskSnapshot; setDay:(day:string)=>void;
}) {
  const [drawdownWindow,setDrawdownWindow]=useState(false);
  const [inspected,setInspected]=useState('');
  const start=report.drawdown.peakAt, end=report.drawdown.troughAt;
  const daily=(snapshot?.daily??[]).filter(d=>d.at<=report.at && (!drawdownWindow || !start || !end || (d.at.slice(0,10)>=start.slice(0,10) && d.at.slice(0,10)<=end.slice(0,10))));
  const index=daily.findIndex(d=>d.at===inspected), cursor=index<0?daily.length-1:index;
  const stockEvents=snapshot?.day===report.at.slice(0,10)?snapshot.points.flatMap(p=>(p.events??[]).filter(e=>e.code===focus).map(e=>({...e,at:p.at}))):undefined;
  const holdings=report.holdings, pairs=report.risk?.correlations ?? [];
  const cells=new Map(pairs.flatMap(p=>[[p.left+'/'+p.right,p.rho],[p.right+'/'+p.left,p.rho]] as const));
  const limits: [string,Metric,number|undefined][]=[
    ['股票仓位',report.exposure,recipe?.exposure],['最大单股权重',holdings.length && holdings.every(h=>h.weight!==null) ? Math.max(...holdings.map(h=>h.weight!)) : report.state==='CASH'?0:null,recipe?.maxWeight],
    ['年化波动目标',report.risk?.annualVol??null,recipe?.targetVol],['当前回撤',report.drawdown.current,recipe?.drawdownStop],
  ];
  return <div className="qt-risk-grid">
    <section className="qt-pane"><header><h5>资金分布与风险贡献</h5><small>{holdings.length} 只持仓</small></header>
      <Positions report={report} name={name} focus={focus} select={select}/></section>
    <section className="qt-pane"><header><h5>持仓收益相关性</h5><small>{report.risk?.days??0} 个共同收益日</small></header>
      {pairs.length ? <><div className="risk-scale" aria-label="相关系数色标">
        <span>负相关 −1</span><i aria-hidden="true" /><span>+1 正相关</span>
      </div><div className="qt-matrix-scroll"><table className="qt-matrix" aria-label="持仓收益相关性"><thead><tr><th scope="col">股票</th>{holdings.map(h=><th scope="col" key={h.code} data-focus={h.code===focus}>
        <button aria-pressed={focus===h.code} onClick={()=>select(h.code)}>{name(h.code)}</button>
      </th>)}</tr></thead>
      <tbody>{holdings.map(h=><tr key={h.code}><th scope="row"><button aria-pressed={focus===h.code} onClick={()=>select(h.code)}>{name(h.code)}</button></th>{holdings.map(k=>{
        const rho=cells.get(h.code+'/'+k.code);
        return <td key={k.code} data-focus={focus===h.code || focus===k.code} title={name(h.code)+' × '+name(k.code)}
          data-selected={focus===h.code && focus===k.code}
          style={rho==null?undefined:{'--rho-tone':rho<0?'var(--risk-negative)':'var(--risk-positive)', '--rho-intensity':Math.min(1,Math.abs(rho))*100+'%'} as CSSProperties}>{rho?.toFixed(2)??'—'}</td>;
      })}</tr>)}</tbody></table></div></> : <p className="qt-empty">至少需要两组有波动的收益观测序列才能比较股票间相关性。当前无可用矩阵。</p>}
      <CorrelationPair pair={report.risk?.strongestPair ?? null} name={name} />
      <header><h5>策略约束与实际值</h5><small>归档策略版本</small></header>
      {limits.map(([label,value,limit])=><div className="qt-limit" key={label}><span>{label}</span><meter min="0" max={Math.max(value??0,limit??0,.01)} value={value??0} hidden={value==null || !limit}/><b>{percent(value)}</b><small>{limit ? '设定 '+percent(limit) : '未设阈值'}</small></div>)}
    </section>
    <IndustryExposure report={report} focus={focus} />
    <section className="qt-pane"><header><h5>市场暴露与尾部损失</h5></header><MarketRisk report={report} name={name} showPair={false}/></section>
    <section className="qt-pane"><header><h5>压力情景与回撤</h5></header><Stress report={report}/>
    {start && end && <button className="qt-range-action" aria-pressed={drawdownWindow} onClick={()=>setDrawdownWindow(!drawdownWindow)}>{drawdownWindow?'查看全部估值日':'定位最大回撤区间'}　{start.slice(5,10)} → {end.slice(5,10)}</button>}
    {openDay && report.drawdown.troughAt && <button className="qt-range-action" onClick={()=>openDay(report.drawdown.troughAt!.slice(0,10))}>查看谷底日执行 ↗</button>}</section>
    <section className="qt-pane"><header><h5>历日账户权益</h5><small>各日最后一笔估值 · {daily.length} 日</small></header>
      <TerminalSeries title="日末估值（元）" labels={daily.map(d=>stamp(d.at))} lines={[{name:'账户权益',color:'#71baf1',values:daily.map(d=>d.equity)}]} selected={cursor} onPick={n=>setInspected(daily[n].at)} format={v=>v.toFixed(2)}/>
      {daily[cursor] && <button className="qt-range-action" onClick={()=>setDay(daily[cursor].at.slice(0,10))}>检查 {daily[cursor].at.slice(0,10)} 的持仓与风险 ↗</button>}</section>
    <section className="qt-pane"><header><h5>{focus?name(focus):'持仓'} · 当日执行</h5><small>{report.at.slice(0,10)}</small></header>
    {stockEvents?<ExecutionTape name={name} events={stockEvents}/>:<p className="qt-empty">等待同一估值日的执行记录。</p>}</section>
  </div>;
}

export function AccountPortfolioRisk({
  version,
  day,
  days,
  tick,
  onDay,
  terminal, recipe, openDay, snapshot,
  name,
}: {
  version: number;
  day: string;
  days: string[];
  tick?: string;
  terminal?:boolean; snapshot?:RiskSnapshot; recipe?:ClassicRecipe; openDay?:(day:string)=>void;
  onDay: (day: string) => void;
  name: (code: string) => string;
}) {
  const [windowDays, setWindowDays] = useState(60);
  const [tab, setTab] = useState<Tab>('持仓与行业');
  const [picked,setPicked]=useState('');
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: Response; error?: string }>();
  const path =
    '/api/quant/paper/versions/' +
    version +
    '/portfolio-risk?window=' +
    windowDays +
    (day ? '&day=' + day : '');
  const key = [path, tick, retry].join('|');
  useEffect(() => {
    const controller = new AbortController();
    api<Response>(path, { signal: controller.signal })
      .then((data) => {
        if (!data?.state) {
          throw new Error('账户风险数据暂不可用');
        }
        if (!controller.signal.aborted) {
          setResult({ key, data });
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setResult({ key, error: error instanceof Error ? error.message : '读取账户风险失败' });
        }
      });
    return () => controller.abort();
  }, [key, path]);
  const current = result?.key === key ? result : undefined;
  const data = current?.data;
  const report = data?.state === 'NO_OBSERVATION' ? undefined : data;
  const risk = report?.risk;
  const equityHistory = terminal && report ? snapshot?.daily.filter(point => point.at <= report.at) : undefined;
  const hasDays = days.length > 0;
  const atName = (code: string) => report?.holdings.find((row) => row.code === code)?.name || name(code);
  return (
    <section className="arp" aria-label="模拟账户组合风险">
      <div className="arp-head">
        <div>
          <h5>组合风险分析</h5>
          <small>{report ? stamp(report.at) + ' 估值' : '模拟账户持仓'}</small>
        </div>
        {equityHistory && equityHistory.length >= 2 && <figure className="risk-equity-history">
          <figcaption>日末权益 <span>{equityHistory.length} 日</span></figcaption>
          <AccountTrend values={equityHistory} />
        </figure>}
        <div className="arp-controls">
          {hasDays && (
            <label>
              持仓日
              <select aria-label="风险持仓日" value={day} onChange={(e) => onDay(e.target.value)}>
                {days.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            回看窗口
            <select
              aria-label="风险回看窗口"
              value={windowDays}
              onChange={(e) => setWindowDays(Number(e.target.value))}
            >
              {[20, 60, 120].map((n) => (
                <option key={n} value={n}>
                  {n} 个交易日
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
      {!terminal && <div className="arp-tabs" aria-label="风险分析视图">
        {tabs.map((t) => (
          <button type="button" key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </div>}
      {!current && <p role="status">正在核对账户估值与历史行情…</p>}
      {current?.error && (
        <p role="alert">
          {current.error}{' '}
          <button type="button" onClick={() => setRetry((n) => n + 1)}>
            重试
          </button>
        </p>
      )}
      {data?.state === 'NO_OBSERVATION' && <p>该日尚无账户权益记录。</p>}
      {report && (
        <>
          {report.state === 'UNPRICED' && (
            <p className="arp-notice">此时点缺少可核对的逐股估值，资金权重和风险分解暂缺。</p>
          )}
          {report.state === 'CASH' && tab === '持仓与行业' && <p>此时点账户为空仓。</p>}
          {risk && risk.days < 20 && (
            <p className="arp-notice">
              全部持仓仅有 {risk.days} 个共同收益日，波动率和风险贡献至少需要 20 日。
            </p>
          )}
          {terminal && (() => {
            const vol = risk?.annualVol ?? null;
            const beta = risk?.beta ?? null;
            const topSector = report.industries.find((g) => g.industry && g.weight != null);
            const worstShock = report.shocks.reduce<Shock | null>(
              (worst, s) => (!worst || s.change < worst.change ? s : worst),
              null,
            );
            const riskTone =
              (vol != null && vol >= 0.3) || (beta != null && beta >= 1.35)
                ? 'is-high'
                : (vol != null && vol >= 0.2) || (beta != null && beta >= 1.1)
                  ? 'is-warn'
                  : '';
            const riskLabel =
              riskTone === 'is-high' ? '高波动暴露' : riskTone === 'is-warn' ? '中高波动' : '稳健可控';
            return (
              <div className={`pr-verdict-bar ${riskTone}`} aria-label="持仓风险诊断摘要">
                <div className="pr-verdict-lead">
                  <span className={`pr-kicker ${riskTone === 'is-high' ? 'is-up' : riskTone === 'is-warn' ? 'is-warn' : ''}`}>
                    {riskLabel}
                  </span>
                  <strong>
                    {report.holdings.length} 只持仓 · 仓位 {percent(report.exposure)}
                  </strong>
                </div>
                <div className="pr-verdict-chips">
                  {topSector && (
                    <span className="pr-verdict-chip is-warn">
                      主行业 <b>{topSector.industry} {percent(topSector.weight)}</b>
                    </span>
                  )}
                  {risk?.strongestPair && (
                    <span className={`pr-verdict-chip${Math.abs(risk.strongestPair.rho) >= 0.7 ? ' is-up' : ''}`}>
                      最高相关 <b>{risk.strongestPair.rho.toFixed(2)}</b>
                    </span>
                  )}
                  {risk?.var95 != null && (
                    <span className="pr-verdict-chip">
                      95% VaR <b>{percent(risk.var95, 2)}</b>
                    </span>
                  )}
                  {worstShock && (
                    <span className="pr-verdict-chip is-up">
                      极端情景 <b>{percent(worstShock.change, 1)}</b>
                    </span>
                  )}
                </div>
              </div>
            );
          })()}
          {terminal && <dl className="qt-metrics">{[['组合权益（元）',currency(report.equity)],['股票仓位',percent(report.exposure)],['年化波动',percent(risk?.annualVol??null)],['组合 Beta',risk?.beta?.toFixed(2)??'—'],['历史最大回撤',percent(report.drawdown.maximum)]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
          {terminal ? <RiskGrid snapshot={snapshot} setDay={onDay} report={report} name={atName} focus={report.holdings.find(h=>h.code===picked)?.code ?? report.holdings[0]?.code ?? ''} select={setPicked} recipe={recipe} openDay={openDay}/> : tab === '持仓与行业' ? (
            <Positions report={report} name={name} />
          ) : tab === '市场与尾部风险' ? (
            <MarketRisk report={report} name={atName} />
          ) : (
            <Stress report={report} />
          )}
          <footer>
            {report.source && (
              <span>
                {
                  (
                    { BOOK: '账本估值', SNAPSHOT: '归档估值', MATCHED_QUOTES: '同刻行情核对估值' } as Record<
                      string,
                      string
                    >
                  )[report.source]
                }
              </span>
            )}
            {risk && (
              <span>
                以当时仓位回看 · {report.fromDay} 至 {report.throughDay} · 持仓共同 {risk.days} 日 / 与基准对齐{' '}
                {risk.marketDays} 日
              </span>
            )}
          </footer>
        </>
      )}
    </section>
  );
}
