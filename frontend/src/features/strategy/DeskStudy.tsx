import { useEffect, useState, type ReactNode } from 'react';
import { api } from '../../shared/api/client';
import { choices, type TradeOption, type OptionKey } from './AllocationReview';
import { TerminalSeries } from './TerminalSeries';
import type { PaperVersion } from './PaperLab';
import './DeskStudy.css';
import './PortfolioRiskCommand.css';

export const studyTitles = {
  capacity: '策略投资容量',
  execution: '执行与流动性',
  master: '多策略资本管理',
  market: '历史市场切片',
  allocation: '动态调仓比较',
} as const;
export type DeskMode = keyof typeof studyTitles;
interface Holding {
  version: number;
  code: string;
  shares: number;
  value: number;
  requested: number;
  filled: number;
  belowLot: number;
  exitDays: number | null;
}
interface Ledger {
  capital: number;
  gross: number;
  net: number;
  fees: number;
  slippage: number;
  completion: number | null;
  minimumFees: number;
  equity: number;
  curve: { day: string; equity: number }[];
  holdings: Holding[];
  sleeves: {
    version: number;
    budget: number;
    cash: number;
    fees: number;
    equity: number;
    fills: number;
    receivable: number;
  }[];
}
interface Execution {
  parents: { at: string; code: string; price: number; side: string; quantity: number }[];
  parent: number;
  target: number;
  cases: {
    method: string;
    profileDays?: number | null;
    path: {
      at: string;
      done: number;
      target: number;
      sent: number;
      filled: number;
      participation: number | null;
    }[];
    done: number;
    fees: number;
    fills: number;
    shortfall: number | null;
    completion: number | null;
  }[];
}
interface MarketRow {
  code: string;
  close: number | null;
  change: number | null;
  volume: number | null;
}
interface Market {
  days: string[];
  day: string;
  knownAt: string;
  rows: MarketRow[];
  comparison?: { day: string; rows: MarketRow[] };
}
interface Allocation {
  day: string;
  dates: string[];
  at: string;
  equity: number;
  cash: number;
  window: number;
  choice: OptionKey;
  positions: Record<string, { shares: number; sellable: number }>;
  alternatives: (TradeOption & { utility: number | null })[];
}
type Report = { first: string; last: string; stockNames: Record<string, string> } & (
  | { mode: 'capacity'; result: { levels: Ledger[] } }
  | { mode: 'master'; result: Ledger }
  | { mode: 'allocation'; result: Allocation }
  | { mode: 'execution'; result: Execution }
  | { mode: 'market'; result: Market }
);
const endpoint = '/api/quant/paper/versions/desk-studies';
const colors = ['#5acde9', '#d3a86f', '#ae9af7', '#71caa4'];
const num = (n: number | null | undefined, digits = 2) =>
  n == null ? '—' : n.toLocaleString('zh-CN', { maximumFractionDigits: digits, minimumFractionDigits: digits });
const pct = (n: number | null | undefined) => (n == null ? '—' : num(n * 100) + '%');
const cny = (n: number | null) => (n == null ? '—' : '¥ ' + num(n));
const capitalName = (v: number) =>
  v >= 1e8 ? num(v / 1e8, 1) + ' 亿' : (v / 1e4).toLocaleString('zh-CN', { maximumFractionDigits: 3 }) + ' 万';
const methodName: Record<string, string> = { Immediate: '立即执行', TWAP: '时间均分', VWAP: '历史成交量加权', POV: '成交量参与' };
const stamp = (v: string) => v.slice(5, 16).replace('T', ' ');
const message = (e: unknown) => (e instanceof Error ? e.message : '读取研究结果失败');
export function KPIs({ items }: { items: [string, string][] }) {
  return (
    <dl className="ds-kpis">
      {items.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}
export function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="ds-panel">
      <header>
        <h4>{title}</h4>
        {aside}
      </header>
      {children}
    </section>
  );
}
export function Table({ columns, rows }: { columns: string[]; rows: ReactNode[][] }) {
  return (
    <div className="ds-scroll">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((v, j) => (
                <td key={j}>{v}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function Holdings({ ledger, name }: { ledger: Ledger; name: (c: string) => string }) {
  return (
    <Table
      columns={['股票', '策略', '期末市值', '累计目标量', '累计成交', '未完成', '目标不足一手次数', '退出交易日¹']}
      rows={ledger.holdings.map((h) => [
        name(h.code),
        '#' + h.version,
        cny(h.value),
        num(h.requested, 0),
        num(h.filled, 0),
        num(h.requested - h.filled, 0),
        h.belowLot,
        h.exitDays ?? '—',
      ])}
    />
  );
}
function Capacity({ levels, name }: { levels: Ledger[]; name: (c: string) => string }) {
  const [index, pick] = useState(0);
  const i = Math.min(index, levels.length - 1),
    active = levels[i];
  if (!active) {
    return <p>该本金范围没有可计算的档位。</p>;
  }
  return (
    <>
      <KPIs
        items={[
          ['所选本金', cny(active.capital)],
          ['扣费收益', pct(active.net)],
          ['成交完成率', pct(active.completion)],
          ['佣金与税', cny(active.fees)],
          ['成交滑点', cny(active.slippage)],
        ]}
      />
      <div className="ds-grid">
        <Panel title="本金规模与收益" aside={<small>人民币 · 各档独立撮合</small>}>
          <TerminalSeries
            height={177}
            title="规模敏感性"
            labels={levels.map((l) => capitalName(l.capital))}
            selected={i}
            onPick={pick}
            format={pct}
            lines={[
              { name: '成交后成本前', color: colors[1], dashed: true, values: levels.map((v) => v.gross) },
              { name: '扣费收益', color: colors[0], values: levels.map((v) => v.net) },
            ]}
          />
        </Panel>
        <Panel title="资金档位" aside={<small>点选查看股票</small>}>
          <Table
            columns={['本金', '净收益', '完成率', '费税']}
            rows={levels.map((r, j) => [
              <button aria-pressed={i === j} onClick={() => pick(j)}>
                {capitalName(r.capital)}
              </button>,
              pct(r.net),
              <span className="ds-meter">
                {pct(r.completion)}
                {r.completion != null && (
                  <i aria-hidden="true">
                    <b style={{ width: pct(r.completion) }} />
                  </i>
                )}
              </span>,
              cny(r.fees),
            ])}
          />
        </Panel>
      </div>
      <Panel
        title="流动性瓶颈与退出"
        aside={
          <small>
            {capitalName(active.capital)} 元档 · {active.minimumFees} 笔触及最低佣金
          </small>
        }
      >
        <Holdings ledger={active} name={name} />
      </Panel>
      <p className="ds-note">
        每档沿用冻结选股与目标权重，按当时权益重新取整下单。完成率按各次新目标的股数计算。成本前收益按相同成交加回费税和相对开盘的滑点。¹
        按最近最多 20 个观测日的成交量中位数及所选参与率估计，另受停牌、可卖股数影响。
      </p>
    </>
  );
}
function Orders({
  value,
  name,
  choose,
}: {
  value: Execution;
  name: (s: string) => string;
  choose: (n: number) => void;
}) {
  const [cursor, pick] = useState(0),
    [method, setMethod] = useState('TWAP');
  const parent = value.parents[value.parent],
    selected = value.cases.find((r) => r.method === method)!;
  const path = selected.path;
  return (
    <>
      <label className="ds-parent">
        历史指令
        <select aria-label="历史指令" value={value.parent} onChange={(e) => choose(+e.target.value)}>
          {value.parents.map((p, i) => (
            <option value={i} key={i}>
              {stamp(p.at)}　{name(p.code)}　{p.side === 'BUY' ? '买入' : '卖出'} {p.quantity} 股
            </option>
          ))}
        </select>
      </label>
      <KPIs
        items={[
          ['指令标的', name(parent.code)],
          ['决定价', cny(parent.price)],
          ['原始数量', num(value.target, 0) + ' 股'],
          ['所选算法', methodName[method]],
          ['实施缺口', cny(selected.shortfall)],
        ]}
      />
      <div className="ds-grid">
        <Panel title="同一母单的成交进度">
          <TerminalSeries
            title="各时段累计成交股数"
            selected={cursor}
            onPick={pick}
            labels={path.map((p) => p.at.slice(11, 16))}
            format={(v) => num(v, 0)}
            lines={[
              ...value.cases.map((c, i) => ({
                name: methodName[c.method],
                color: colors[i],
                values: c.path.map((p) => p.done),
              })),
              { name: '所选排程目标', color: '#9facba', dashed: true, values: path.map((p) => p.target) },
            ]}
          />
        </Panel>
        <Panel title="算法比较">
          <Table
            columns={['算法', '完成率', '费税', '实施缺口']}
            rows={value.cases.map((c) => [
              <button aria-pressed={method === c.method} onClick={() => setMethod(c.method)}>
                {methodName[c.method]}
              </button>,
              pct(c.completion),
              cny(c.fees),
              cny(c.shortfall),
            ])}
          />
        </Panel>
      </div>
      <Panel title={methodName[method] + ' · 五分钟执行明细'}>
        <Table
          columns={['时段结束', '累计计划', '本次提交', '本段成交', '实际参与率', '累计成交', '剩余股数']}
          rows={path.map((p) => [
            stamp(p.at),
            p.target,
            p.sent,
            p.filled,
            pct(p.participation),
            p.done,
            value.target - p.done,
          ])}
        />
      </Panel>
      <p className="ds-note">
        {method === 'VWAP' && (selected.profileDays ? `按此前 ${selected.profileDays} 个完整交易日的分时量分配。` : '缺少此前完整分时量，本次按时间均分。')}
        各算法使用同一条历史指令和决定价。按指定买入预算或已解冻卖出头寸独立回放。POV
        按前一已完成时段的量排程。缺口包括成交价差、费用及窗口结束时剩余股数的机会成本。正数表示执行损耗。
      </p>
    </>
  );
}
function Master({ ledger, name }: { ledger: Ledger; name: (s: string) => string }) {
  const [i, pick] = useState(0);
  const stocks = ledger.holdings.filter((r) => r.shares > 0);
  const owners = new Set(stocks.map((s) => s.code));
  return (
    <>
      <KPIs
        items={[
          ['统一本金', cny(ledger.capital)],
          ['合计权益', cny(ledger.equity)],
          ['累计收益', pct(ledger.net)],
          ['共持股票', String(stocks.length - owners.size) + ' 只'],
          ['合计费税', cny(ledger.fees)],
        ]}
      />
      <div className="ds-grid">
        <Panel title="主组合权益">
          <TerminalSeries
            title="合并收盘权益"
            labels={ledger.curve.map((p) => p.day)}
            selected={i}
            onPick={pick}
            format={cny}
            lines={[{ name: '主组合', color: colors[0], values: ledger.curve.map((p) => p.equity) }]}
          />
        </Panel>
        <Panel title="策略资金分账">
          <Table
            columns={['策略', '分配本金', '期末权益', '剩余现金', '成交笔数']}
            rows={ledger.sleeves.map((s) => ['#' + s.version, cny(s.budget), cny(s.equity), cny(s.cash), s.fills])}
          />
        </Panel>
      </div>
      <Panel title="持仓归属与交易量">
        <Holdings ledger={ledger} name={name} />
      </Panel>
      <p className="ds-note">
        两份预算各自持有现金、应收权益与股票，使用共同观测时段；同一股票同一根 K
        线共享成交量额度，按所选策略顺序撮合。¹ 退出交易日为成交量中位数对应的流动性估计。
      </p>
    </>
  );
}
function MarketSlice({
  value,
  name,
  choose,
  compare,
}: {
  value: Market;
  name: (c: string) => string;
  choose: (s: string) => void;
  compare: (s: string) => void;
}) {
  const returns = value.rows.filter((r) => r.change != null);
  const up = returns.filter((r) => r.change! > 0).length,
    down = returns.filter((r) => r.change! < 0).length;
  return (
    <>
      <label className="ds-parent">
        历史交易日
        <select value={value.day} onChange={(e) => choose(e.target.value)}>
          {value.days.map((d) => (
            <option key={d}>{d}</option>
          ))}
        </select>
      </label>
      <label className="ds-parent">
        对照交易日
        <select value={value.comparison?.day ?? ''} onChange={(e) => compare(e.target.value)}>
          <option value="">选择对照日</option>
          {value.days.map((d) => (
            <option key={d}>{d}</option>
          ))}
        </select>
      </label>
      {value.comparison && (
        <Panel title="两个交易日的研究池">
          <Table
            columns={['日期', '当时成分', '可比收盘', '上涨', '下跌', '当日等权涨跌']}
            rows={[value.comparison, value].map((o) => {
              const changes = o.rows.flatMap((r) => (r.change == null ? [] : [r.change]));
              return [
                o.day,
                o.rows.length,
                changes.length,
                changes.filter((v) => v > 0).length,
                changes.filter((v) => v < 0).length,
                pct(changes.length ? changes.reduce((a, b) => a + b, 0) / changes.length : null),
              ];
            })}
          />
        </Panel>
      )}
      <KPIs
        items={[
          ['当时研究池', value.rows.length + ' 只'],
          ['上涨', up + ' 只'],
          ['下跌', down + ' 只'],
          ['平盘', returns.length - up - down + ' 只'],
          ['可比收盘', returns.length + ' 只'],
        ]}
      />
      <div className="ds-grid">
        <Panel title="当日涨跌分布" aside={<small>全体可比成分 · 每格一只</small>}>
          <div className="ds-tiles">
            {returns.map((r) => (
              <div key={r.code} data-sign={Math.sign(r.change!)}>
                <b>{name(r.code)}</b>
                <strong>{pct(r.change)}</strong>
              </div>
            ))}
          </div>
          {!returns.length && <p>该日缺少相邻交易日的可比收盘价。</p>}
        </Panel>
        <Panel title="当时成分与行情" aside={<small>名单登记于 {stamp(value.knownAt)}</small>}>
          <Table
            columns={['股票', '收盘价', '日涨跌', '观测成交量（股）']}
            rows={value.rows.map((r) => [name(r.code), cny(r.close), pct(r.change), num(r.volume, 0)])}
          />
        </Panel>
      </div>
    </>
  );
}
function AllocationStudy({
  value,
  name,
  choose,
}: {
  value: Allocation;
  name: (c: string) => string;
  choose: (s: string) => void;
}) {
  const [key, setKey] = useState<OptionKey>('FULL');
  const option = value.alternatives.find((o) => o.key === key)!;
  const codes = [
    ...new Set([...Object.keys(value.positions), ...Object.keys(option.shares), ...Object.keys(option.limits)]),
  ];
  const maxMetric = Math.max(
    1,
    ...value.alternatives.flatMap((o) => [
      Math.abs(o.gross ?? 0),
      Math.abs(o.cost ?? 0),
      Math.abs(o.riskPenalty ?? 0),
    ]),
  );
  return (
    <>
      <div className="da-toolbar">
        <label className="ds-parent">
          配置时点
          <select value={value.day} onChange={(e) => choose(e.target.value)}>
            {value.dates.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
          <span className="da-clock">{value.at.slice(11, 16)}</span>
        </label>
      </div>
      <KPIs
        items={[
          ['配置前权益', cny(value.equity)],
          ['配置前现金', cny(value.cash)],
          ['情景最优', choices[value.choice]],
          ['所选方案净增益', cny(option.net)],
          ['所选方案波动', pct(option.annualVol)],
        ]}
      />
      <section className="da-tradeoff-stage" aria-label="收益、成本与风险的取舍">
        <header className="da-stage-head">
          <div className="pr-pane-title">
            <span className="pr-kicker">TRADEOFF FRONTIER</span>
            <h5>收益、成本与风险的取舍</h5>
          </div>
          <small>点击切换下方逐股调仓明细</small>
        </header>
        <div className="da-tradeoff-grid">
          {value.alternatives.map((o) => {
            const isBest = o.key === value.choice;
            const isActive = o.key === key;
            return (
              <button
                type="button"
                key={o.key}
                className={`da-option-card${isActive ? ' is-selected' : ''}${isBest ? ' is-best' : ''}`}
                aria-pressed={isActive}
                onClick={() => setKey(o.key)}
              >
                <div className="da-opt-top">
                  <strong>{choices[o.key]}</strong>
                  {isBest && <span className="da-best-badge">情景最优</span>}
                </div>
                <div className="da-opt-utility" data-sign={Math.sign(o.utility ?? 0)}>
                  <small>综合效用</small>
                  <b>{cny(o.utility)}</b>
                </div>
                <div className="da-opt-bars">
                  <div>
                    <span>成本前增益</span>
                    <i><b className="is-gross" style={{ width: `${(Math.abs(o.gross ?? 0) / maxMetric) * 100}%` }} /></i>
                    <em>{cny(o.gross)}</em>
                  </div>
                  <div>
                    <span>费用与滑点</span>
                    <i><b className="is-cost" style={{ width: `${(Math.abs(o.cost ?? 0) / maxMetric) * 100}%` }} /></i>
                    <em>{cny(o.cost)}</em>
                  </div>
                  <div>
                    <span>增量风险代价</span>
                    <i><b className="is-risk" style={{ width: `${(Math.abs(o.riskPenalty ?? 0) / maxMetric) * 100}%` }} /></i>
                    <em>{cny(o.riskPenalty)}</em>
                  </div>
                </div>
                <div className="da-opt-foot">
                  <span>预计净增益 <b data-sign={Math.sign(o.net ?? 0)}>{cny(o.net)}</b></span>
                  <small>{o.blocked || '可执行'}</small>
                </div>
              </button>
            );
          })}
        </div>
      </section>
      <Panel title={choices[key] + ' · 逐股变化'}>
        <Table
          columns={['股票', '原持有', '可卖', '方案股数', '调仓量', '预计权重', '约束']}
          rows={codes.map((c) => {
            const before = value.positions[c]?.shares ?? 0,
              after = option.shares[c] ?? 0;
            return [
              name(c),
              before,
              value.positions[c]?.sellable ?? 0,
              after,
              num(after - before, 0),
              pct(option.weights[c] ?? 0),
              option.limits[c] || '—',
            ];
          })}
        />
      </Panel>
      <p className="ds-note">
        在每日首次配置时点回放实际可用资金与 T+1 持仓。情景用此前 {value.window}{' '}
        个收盘收益的均值估算三日收益，用同窗协方差计算风险代价。改变成本倍数或风险厌恶系数后，重新比较三种可执行方案。
      </p>
    </>
  );
}
type Lesson = { model: string; lesson: string; hypothesis: string; criterion: string };
function Tutor({ body }: { body: string }) {
  const [answer, setAnswer] = useState<Lesson>(),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  async function explain() {
    setBusy(true);
    setError('');
    try {
      setAnswer(await api<Lesson>(endpoint + '/lesson', { method: 'POST', body }));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel
      title="AI 研究讲解"
      aside={
        <button disabled={busy} onClick={explain}>
          {busy ? '正在解读…' : answer ? '重新讲解' : '解读本次结果'}
        </button>
      }
    >
      {error && <p role="alert">{error}</p>}
      {answer && (
        <dl className="ds-lesson">
          {[
            ['研究发现 · ' + answer.model, answer.lesson],
            ['下一组实验', answer.hypothesis],
            ['比较指标', answer.criterion],
          ].map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      )}
    </Panel>
  );
}
export function DeskStudy({ mode, versions }: { mode: DeskMode; versions: PaperVersion[] }) {
  const params = new URLSearchParams(window.location.search);
  const saved =
    params.get('quantTab') === mode ||
    (params.get('quantTab') === 'classroom' && (params.get('deskLesson') || 'capacity') === mode);
  const [id, setId] = useState(saved ? Number(params.get('deskVersion')) : 0);
  const [second, setSecond] = useState(saved ? Number(params.get('deskSecond')) : 0);
  const [capital, setCapital] = useState(saved ? Number(params.get('deskCapital')) || 10000 : 10000);
  const [split, setSplit] = useState(saved ? Number(params.get('deskSplit')) || 50 : 50);
  const [part, setPart] = useState(saved ? Number(params.get('deskRate')) || 5 : 5);
  const [impact, setImpact] = useState(saved && params.has('deskImpact') ? Number(params.get('deskImpact')) : 10);
  const [aversion, setAversion] = useState(
    saved && params.has('deskAversion') ? Number(params.get('deskAversion')) : 3
  );
  const [costs, setCosts] = useState(saved ? Number(params.get('deskCosts')) || 1 : 1);
  const [slots, setSlots] = useState(saved ? Number(params.get('deskSlots')) || 6 : 6);
  const [parent, setParent] = useState(saved ? Number(params.get('deskParent')) : 0);
  const [day, setDay] = useState(saved ? params.get('deskDate') || '' : '');
  const [compared, setCompared] = useState(saved ? params.get('deskCompare') || '' : '');
  const [attempt, retry] = useState(0);
  const version = versions.find((v) => v.id === id)?.id ?? versions[0]?.id,
    other = versions.filter((v) => v.id !== version);
  const secondId = other.find((v) => v.id === second)?.id ?? other[0]?.id;
  const body = JSON.stringify({
    mode,
    version,
    ...(mode === 'master' ? { second: secondId, split } : {}),
    ...(mode === 'allocation' ? { aversion, costs, date: day || null } : {}),
    ...(mode === 'market'
      ? { date: day || null, compareDate: compared || null }
      : {
          capital,
          impactBps: impact,
          participation: part / 100,
          ...(mode === 'execution' ? { parent, slots } : {}),
        }),
  });
  const [state, setState] = useState<{ body: string; report?: Report; error?: string }>();
  useEffect(() => {
    if (!version) {
      return;
    }
    const ctrl = new AbortController();
    api<Report>(endpoint, { method: 'POST', body, signal: ctrl.signal })
      .then((report) => {
        if (!ctrl.signal.aborted) {
          setState({ body, report });
        }
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setState({ body, error: message(e) });
        }
      });
    return () => ctrl.abort();
  }, [body, version, attempt]);
  useEffect(() => {
    if (!version) {
      return;
    }
    const url = new URL(window.location.href);
    Object.entries({
      deskVersion: version,
      deskLedger: null,
      deskSource: null,
      deskSecond: mode === 'master' ? secondId : null,
      deskSplit: mode === 'master' ? split : null,
      deskCapital: mode !== 'market' ? capital : null,
      deskRate: mode !== 'market' ? part : null,
      deskImpact: mode !== 'market' ? impact : null,
      deskSlots: mode === 'execution' ? slots : null,
      deskParent: mode === 'execution' ? parent : null,
      deskCompare: mode === 'market' ? compared : null,
      deskDate: mode === 'market' || mode === 'allocation' ? day : null,
      deskAversion: mode === 'allocation' ? aversion : null,
      deskCosts: mode === 'allocation' ? costs : null,
    }).forEach(([k, v]) => {
      if (v != null && v !== '') {
        url.searchParams.set(k, String(v));
      } else {
        url.searchParams.delete(k);
      }
    });
    window.history.replaceState(window.history.state, '', url);
  }, [version, mode, secondId, capital, split, part, impact, slots, parent, day, aversion, costs, compared]);
  const current = body === state?.body ? state : undefined,
    r = current?.report;
  const name = (c: string) => r?.stockNames[c] || '待补名称';
  const modeKickers: Record<DeskMode, string> = {
    allocation: 'DYNAMIC ALLOCATION',
    capacity: 'CAPACITY LAB',
    execution: 'EXECUTION COST',
    master: 'CAPITAL REPLAY',
    market: 'MARKET SLICE',
  };
  return (
    <section className="desk-study">
      <header className="ds-heading">
        <div className="pr-heading-left">
          <div className="pr-heading-row">
            <span className="pr-kicker">{modeKickers[mode]}</span>
            <h3>{studyTitles[mode]}</h3>
          </div>
          <p className="pr-heading-sub">
            {r ? `${r.first} — ${r.last}` : '冻结历史行情'} · {mode === 'market' ? '历史研究池截面' : '独立情景回放与成本敏感度对比'}
          </p>
        </div>
        <label>
          策略版本
          <select
            value={version ?? ''}
            onChange={(e) => {
              setId(+e.target.value);
              setDay('');
              setCompared('');
              setParent(0);
            }}
          >
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                #{v.id} · {v.spec.rule.name}
              </option>
            ))}
          </select>
        </label>
      </header>
      {mode !== 'market' && (
        <div className="ds-controls">
          <label>
            {mode === 'execution' ? '买入预算' : mode === 'capacity' ? '起始本金' : '研究本金'}
            <select value={capital} onChange={(e) => setCapital(+e.target.value)}>
              {(mode === 'capacity'
                ? [1000, 2500, 5000, 10000]
                : [10000, 100000, 1000000, 10000000, 100000000]
              ).map((v) => (
                <option key={v} value={v}>
                  {capitalName(v)} 元
                </option>
              ))}
            </select>
          </label>
          <label>
            成交量上限
            <select value={part} onChange={(e) => setPart(+e.target.value)}>
              {[1, 3, 5, 10, 20].map((v) => (
                <option key={v} value={v}>
                  {v}%
                </option>
              ))}
            </select>
          </label>
          <label>
            冲击系数
            <select value={impact} onChange={(e) => setImpact(+e.target.value)}>
              {[0, 5, 10, 25, 50].map((v) => (
                <option key={v} value={v}>
                  {v} bp
                </option>
              ))}
            </select>
          </label>
          {mode === 'allocation' && (
            <>
              <label>
                风险厌恶
                <select value={aversion} onChange={(e) => setAversion(+e.target.value)}>
                  {[0, 1, 3, 6, 12].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
              <label>
                预计成本倍数
                <select value={costs} onChange={(e) => setCosts(+e.target.value)}>
                  {[0.5, 1, 2, 4].map((n) => (
                    <option key={n} value={n}>
                      {n} ×
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
          {mode === 'execution' && (
            <label>
              执行窗口
              <select value={slots} onChange={(e) => setSlots(+e.target.value)}>
                {[3, 6, 12, 24, 48].map((n) => (
                  <option key={n} value={n}>
                    {n} 个五分钟时段
                  </option>
                ))}
              </select>
            </label>
          )}
          {mode === 'master' && (
            <>
              <label>
                第二策略
                <select value={secondId ?? ''} onChange={(e) => setSecond(+e.target.value)}>
                  {other.map((v) => (
                    <option key={v.id} value={v.id}>
                      #{v.id} · {v.spec.rule.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                本金分配
                <select value={split} onChange={(e) => setSplit(+e.target.value)}>
                  {[10, 25, 50, 75, 90].map((v) => (
                    <option key={v} value={v}>
                      {v}% / {100 - v}%
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
        </div>
      )}
      {!version ? (
        <p className="pr-loading-card">尚无可读取的经典策略版本。</p>
      ) : !current ? (
        <p className="pr-loading-card" role="status">正在读取冻结行情并计算…</p>
      ) : current.error ? (
        <div className="pr-alert-card" role="alert">
          <div className="pr-alert-copy">
            <strong>情景回放暂未生成</strong>
            <small>{current.error}</small>
          </div>
          <button type="button" onClick={() => retry(attempt + 1)}>重试</button>
        </div>
      ) : null}
      {r?.mode === 'allocation' && <AllocationStudy value={r.result} name={name} choose={setDay} />}
      {r?.mode === 'capacity' && <Capacity levels={r.result.levels} name={name} />}
      {r?.mode === 'execution' && <Orders value={r.result} name={name} choose={setParent} />}
      {r?.mode === 'master' && <Master ledger={r.result} name={name} />}
      {r?.mode === 'market' && <MarketSlice value={r.result} name={name} choose={setDay} compare={setCompared} />}
      {r && <Tutor key={body} body={body} />}
    </section>
  );
}
