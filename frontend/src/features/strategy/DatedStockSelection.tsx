import { DatedSignalEvidence, FlowRate, type SignalEvidence } from './DatedSignalEvidence';
import { ExposureDecision, type Sizing } from './ExposureDecision';
import { useEffect, useState } from 'react';
import { api } from '../../shared/api/client';
import { qualityFields } from './FinancialCrossSection';

type Session = SignalEvidence & {
  universe: number;
  candidates: string[];
  ready: string[];
  supplemented?: number;
  minuteGaps?: Record<string, number>;
  liquid?: number;
  allocations?: ({ method?: string; horizon?: number; intervals?: number; reason?: string; sizing?: Sizing } | null)[];
  weights?: Record<string, number> | null;
  control?: Record<string, number> | null;
};

export type Selection = {
  mode: 'MARKET_DAILY' | 'MARKET_MINUTE';
  rule: {
    rankBy: string;
    factors?: { field: string; weight: number }[];
    industryRelative?: boolean;
    descending: boolean;
    count: number;
    filters: { field: string; minimum: number | null; maximum: number | null }[];
  };
  days?: string[];
  sessions?: Record<string, Session>;
  names?: Record<string, string>;
};

type DaySelection = {
  day: string;
  session: Session;
  names: Record<string, string>;
};

const labels: Record<string, string> = {
  ...qualityFields, cap: '总市值', pe: '市盈率', pb: '市净率', roe: 'ROE', revenue: '营收同比',
  earnings_yoy: '净利润同比', filing_age: '披露天数', return_1: '日涨跌', momentum_5: '5 日动量',
  relative_momentum_20: '20 日动量', momentum_60: '60 日动量', volatility_20: '20 日波动',
  drawdown_60: '60 日回撤', avg_amount_20: '20 日均成交额', amount_ratio_20: '成交额比',
};

const gaps: Record<string, string> = {
  INCOMPLETE_SESSION: '分钟线不完整', HISTORY_UNAVAILABLE: '行情源不可用', TIMEOUT: '超时',
  NO_HISTORY: '无历史行情', PRICE_CONFLICT: '价格冲突', FETCH_LIMIT: '本轮补数限额', NO_ARCHIVE: '无完整档案',
};
const methods: Record<string, string> = { EQUAL: '等权', MIN_VARIANCE: '最小方差', RISK_PARITY: '风险平价' };

function ranking(rule: Selection['rule']) {
  const fields = rule.factors?.length
    ? rule.factors.map(f => (labels[f.field] ?? f.field) + ' × ' + f.weight).join('、')
    : labels[rule.rankBy] ?? rule.rankBy;
  if (rule.industryRelative) {
    return '行业内百分位（' + fields + '）';
  }
  return rule.factors?.length ? '标准化组合（' + fields + '）' : fields;
}

function weight(targets: Session['weights'], code: string) {
  return targets == null ? '沿用' : ((targets[code] ?? 0) * 100).toFixed(1) + '%';
}

export function DatedStockSelection({ selection, job, family, fiveMinuteExecution }: {
  selection: Selection; job?: number; family?: string; fiveMinuteExecution?: boolean;
}) {
  const days = selection.days ?? Object.keys(selection.sessions ?? {}).sort().reverse();
  const [chosen, choose] = useState('');
  const [all, expand] = useState(false);
  const [loaded, setLoaded] = useState<DaySelection>();
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const day = days.includes(chosen) ? chosen : days[0];
  const inline = selection.sessions?.[day];
  useEffect(() => {
    if (!day || inline || !job || !family) {
      return;
    }
    const controller = new AbortController();
    setFailed(false);
    setLoaded(undefined);
    api<DaySelection>('/api/quant/paper/versions/desk-studies', {
      method: 'POST', signal: controller.signal,
      body: JSON.stringify({ mode: 'alphaSelection', version: 1, researchJob: job, researchFamily: family, date: day }),
    }).then(result => {
      if (!controller.signal.aborted) {
        setLoaded(result);
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        setFailed(true);
      }
    });
    return () => controller.abort();
  }, [job, family, day, inline, attempt]);
  if (!day) {
    return <p>区间内缺少可用日频截面。</p>;
  }
  const session = inline ?? (loaded?.day === day ? loaded.session : undefined);
  const names = inline ? selection.names : loaded?.names;
  return <section aria-label="逐日选股名单">
    <header><strong>逐日选股名单</strong>{' '}
      <select aria-label="选股日期" value={day} onChange={e => { choose(e.target.value); expand(false); }}>
        {days.map(d => <option key={d}>{d}</option>)}
      </select></header>
    {session ? <SelectionRows session={session} names={names ?? {}} rule={selection.rule}
      fiveMinuteExecution={fiveMinuteExecution} minute={selection.mode === 'MARKET_MINUTE'} all={all} toggle={() => expand(!all)} />
      : failed ? <p role="alert">未能加载当日名单。<button onClick={() => retry(n => n + 1)}>重试</button></p>
        : <p role="status">正在读取 {day} 的选股名单…</p>}
  </section>;
}

function SelectionRows({ session, names, rule, minute, all, toggle, fiveMinuteExecution }: {
  fiveMinuteExecution?: boolean;
  session: Session; names: Record<string, string>; rule: Selection['rule']; minute: boolean; all: boolean; toggle: () => void;
}) {
  const confirmed = new Set(session.ready);
  const ranked = session.candidates.map((code, index) => ({ code, rank: index + 1 }));
  const visible = all ? ranked : ranked.filter(({ code, rank }) =>
    rank <= 10 || (session.weights?.[code] ?? 0) > 0 || (session.control?.[code] ?? 0) > 0);
  const targets = new Set([...Object.keys(session.weights ?? {}), ...Object.keys(session.control ?? {})]);
  const outside = [...targets].filter(code => !session.candidates.includes(code) &&
    ((session.weights?.[code] ?? 0) > 0 || (session.control?.[code] ?? 0) > 0));
  return <>
    <p>有效截面 {session.universe.toLocaleString()} 只
      {session.contracts ? ` · 流动性初筛 ${session.liquid} 只 · 订单与风险关联 ${session.candidates.length} 只` :
        ` · 按${ranking(rule)}${rule.descending ? '降序' : '升序'}取前 ${rule.count} 只 · 初筛入围 ${session.candidates.length} 只`}
      {minute ? ' · 完整五分钟行情 ' + session.ready.length + ' 只' : fiveMinuteExecution ? ' · 日线选股，次日开盘五分钟撮合' : ' · 日线直接回测'}
      {minute && !!session.supplemented && ` · 其中补齐 ${session.supplemented} 只`}
      {minute && Object.entries(session.minuteGaps ?? {}).map(([reason, count]) =>
        <span key={reason}> · {gaps[reason] ?? '补数失败'} {count} 只</span>)}</p>
    {(session.contracts || session.migration) && <DatedSignalEvidence data={session} />}
    {!session.migration && session.flowCoverage && <p>事后补取的资金流 · {session.flowCoverage.dates.join('、')}
      {' · '}连续三日齐全 {session.flowCoverage.complete}/{session.flowCoverage.screened} 只</p>}
    {session.allocations?.map((allocation, index) => allocation && <div key={index}><p>
      {index ? '对照' : '策略'}配置 · {allocation.method ? methods[allocation.method] ?? allocation.method : '未分配'}
      {allocation.intervals && ` · 每 ${allocation.horizon} 个交易日估计一次收益，共 ${allocation.intervals} 个不重叠区间`}
      {allocation.reason && ' · ' + allocation.reason}
    </p>
      {allocation.sizing && <ExposureDecision data={allocation.sizing} />}
    </div>)}
    {rule.filters.length > 0 && <p>{rule.filters.map(f => [labels[f.field],
      f.minimum != null && '≥ ' + f.minimum, f.maximum != null && '≤ ' + f.maximum,
      f.minimum == null && f.maximum == null && '有值'].filter(Boolean).join(' ')).join(' · ')}</p>}
    {visible.length < ranked.length && <p>显示前 10 名及策略、对照的其余目标。仓位为收盘计划，实际持仓以成交为准。</p>}
    {visible.length > 0 || outside.length > 0 ? <table><thead><tr>
      <th>{session.contracts ? '序号' : '初筛名次'}</th><th>股票</th>
      {session.migration?.stocks && <><th>当日行业</th><th>个股前窗强度</th><th>个股近窗强度</th></>}{minute && <th>分钟数据</th>}<th>策略目标仓位</th><th>对照目标仓位</th>
    </tr></thead><tbody>
      {[...visible, ...outside.map(code => ({ code, rank: 0 }))].map(({ code, rank }) => <tr key={code}>
        <td>{rank || '池外持仓'}</td><th>{names[code] ?? code} <small>{names[code] ? code : ''}</small></th>
        {session.migration?.stocks && <StockFlow data={session.migration.stocks[code]} />}
        {minute && <td>{!rank ? '未参与初筛' : confirmed.has(code) ? '48 根齐全' : '缺完整窗口'}</td>}
        <td>{weight(session.weights, code)}</td><td>{weight(session.control, code)}</td>
      </tr>)}</tbody></table> : <p>{session.contracts ? '当日没有进入价格筛查或需处理风险的证券。' : '当日没有股票符合初筛条件。'}</p>}
    {(all || visible.length < ranked.length) && <button onClick={toggle}>{all ? '收起名单' : '查看全部 ' + session.candidates.length + ' 只'}</button>}
  </>;
}

function StockFlow({ data }: { data?: { industry: string; before: number; after: number } }) {
  if (!data) {
    return <td colSpan={3}>未进入可比行业样本</td>;
  }
  return <><td>{data.industry}</td><td><FlowRate value={data.before} /></td><td><FlowRate value={data.after} /></td></>;
}
