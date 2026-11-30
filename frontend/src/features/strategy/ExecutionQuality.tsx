import { useState } from 'react';
import { namedRationale } from './ClassicStrategies';
import { amount } from './deskPerformance';
import './ExecutionQuality.css';

const sources = { ai: 'AI 账户', rule: '规则对照' } as const;
const parts = {
  delay: '等待成交的价差', slippage: '模拟滑点', commission: '佣金', tax: '印花税', opportunity: '未成交机会成本',
} as const;
const metrics = { total: '总执行缺口', ...parts, friction: '已成交交易成本', estimate: '批准时预估成本' } as const;
type Source = keyof typeof sources;
type Part = keyof typeof parts;
type Metric = keyof typeof metrics;
type Components = Record<Part, number | null>;
const sides: Source[] = ['ai', 'rule'];
const keys = Object.keys(metrics) as Metric[];
const formulas: Record<Metric, string> = {
  total: '已成交股数的价格差、交易费用，加上剩余股数截至结束时的机会成本。',
  delay: '逐笔按成交股数计算，从批准参考价到撮合开盘价的价差。卖出按相反方向计算。',
  slippage: '逐笔按成交股数计算，比较模拟成交价与撮合开盘价。卖出按相反方向计算。',
  commission: '汇总每一笔模拟成交回报中的佣金。',
  tax: '汇总每一笔模拟成交回报中的印花税。',
  opportunity: '剩余股数乘以结束参考价与批准参考价之差。卖出按相反方向计算。',
  friction: '已成交部分的模拟滑点、佣金与印花税之和。',
  estimate: '按全部批准股数与批准参考价估算滑点、佣金和印花税。',
};
interface Approval {
  start: string; approvedAt?: string | null; planAt: string; until: string; side: 'BUY' | 'SELL'; before: number; target: number;
  quantity: number; price: number | null; estimate: number | null;
  estimateTerms: { commission: number; tax: number; slippage: number } | null;
  reason?: string | null;
}
interface Receipt {
  at: string; quantity: number; price: number; available: string | null; executionOpen: number | null;
  commission: number | null; stampTax: number | null;
}
interface End { end: string; price: number | null; reason: string; comparable: boolean }
interface LedgerResult {
  opening: Approval; close: End | null; fills: Receipt[]; filled: number; remaining: number; completion: number;
  components: Components; total: number | null; friction: number | null; largest: Part | null;
  averagePrice: number | null; through: string; reason?: string | null;
}
interface QualityCase { id: string; code: string; start: string; planAt: string; ai?: LedgerResult; rule?: LedgerResult }
export interface QualityReport { recorded: boolean; cases: QualityCase[] }
export interface ExecutionLesson {
  source: Source; asOf: string; text: string; caseId: string;
  evidence: { approval: Approval; end: End | null; fills: Receipt[]; code: string; total: number | null;
    components: Components; remaining: number; filled: number; largest: Part | null; reason?: string | null };
}
const time = (at?: string | null) => at ? at.slice(0, 19).replace('T', ' ') : '—';
const price = (v: number | null) => v == null ? '缺价' : v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

function value(result: LedgerResult, key: Metric) {
  if (key === 'estimate') {
    return result.opening.estimate;
  }
  if (key === 'friction' || key === 'total') {
    return result[key];
  }
  return result.components[key];
}

function Receipts({ opening, fills, end, through, remaining, explain }: {
  opening: Approval; fills: Receipt[]; end: End | null; through: string; remaining: number; explain: (s: string) => string;
}) {
  return <div className="quality-receipts">
    <div className="quality-receipt">
      <h6>批准{opening.side === 'BUY' ? '买入' : '卖出'} {opening.quantity} 股 <time>{time(opening.approvedAt ?? opening.start)}</time></h6>
      <p>持有 {opening.before} 股 → 目标 {opening.target} 股 · 参考收盘价 {price(opening.price)} 元 · {time(opening.start)}</p>
      <p>原计划 {time(opening.planAt)} · 有效至 {time(opening.until)}</p>
      {opening.estimateTerms && <p>预估佣金 {amount(opening.estimateTerms.commission)} · 税 {amount(opening.estimateTerms.tax)} · 滑点 {amount(opening.estimateTerms.slippage)} 元</p>}
      {opening.reason && <p>{explain(opening.reason)}</p>}
    </div>
    {fills.map((fill, i) => <div className="quality-receipt" key={fill.at + '/' + i}>
      <h6>成交 {fill.quantity} 股 <time>{time(fill.at)}</time></h6>
      <p>撮合开盘价 {price(fill.executionOpen)} · 成交价 {price(fill.price)} 元</p>
      <p>佣金 {amount(fill.commission)} · 印花税 {amount(fill.stampTax)} 元 · 委托可用 {time(fill.available)}</p>
    </div>)}
    <div className="quality-receipt"><h6>{end ? explain(end.reason) : '等待后续执行'} <time>{time(end?.end ?? through)}</time></h6>
      <p>剩余 {remaining} 股{end && <> · 结束参考价 {price(end.price)} 元</>}</p>
    </div>
  </div>;
}

export function ExecutionQuality({ report, lesson, observations, name }: {
  report: QualityReport; lesson?: ExecutionLesson | null; observations: number; name: (code: string) => string;
}) {
  const [selectedId, selectCase] = useState('');
  const [side, selectSide] = useState<Source>('ai');
  const [metric, selectMetric] = useState<Metric>('total');
  const row = report.cases.find(item => item.id === selectedId) ?? report.cases[0];
  const source = row?.[side] ? side : row?.ai ? 'ai' : 'rule';
  const result = row?.[source];
  const explain = (s: string) => namedRationale(s, name);
  const frozen = lesson?.evidence;
  return <section className="qt-terminal quality-panel" id="paper-execution-quality" aria-label="执行质量复盘">
    <header className="qt-controls"><h4>执行质量复盘</h4>
      {row && <label>调仓指令　<select aria-label="执行质量案例" value={row.id} onChange={e => {
        selectCase(e.target.value);
        selectMetric('total');
      }}>
        {report.cases.map(item => <option key={item.id} value={item.id}>{name(item.code)} · {time(item.start)}</option>)}
      </select></label>}
    </header>
    {row && result ? <div className="quality-grid">
      <div className="qt-pane">
        <header><h5>执行缺口对照</h5><small>人民币元 · 正值增加成本，负值改善结果</small></header>
        <table className="quality-table"><thead><tr><th scope="col">归因项目</th>{sides.map(s => <th scope="col" key={s}>{sources[s]}</th>)}</tr></thead>
          <tbody><tr><th scope="row">成交 / 批准股数</th>{sides.map(s => <td key={s}>{row[s] ? row[s].filled + ' / ' + row[s].opening.quantity : '无调仓指令'}</td>)}</tr>
            {keys.map(k => <tr key={k} data-metric={k}><th scope="row">{metrics[k]}</th>{sides.map(s => {
              const entry = row[s];
              if (!entry) {
                return <td key={s}>—</td>;
              }
              const n = value(entry, k);
              const awaitingEnd = !entry.close && entry.opening.price != null && (k === 'total' || k === 'opportunity');
              const display = n === null ? (awaitingEnd ? '待结算' : '缺少数据') : amount(n, true);
              return <td key={s}><button type="button" aria-pressed={s === source && k === metric}
                aria-label={sources[s] + ' · ' + metrics[k] + ' · ' + display}
                onClick={() => { selectSide(s); selectMetric(k); }}>{display}</button></td>;
            })}</tr>)}
            <tr><th scope="row">成交均价（元）</th>{sides.map(s => <td key={s}>{row[s]?.averagePrice != null ?
              <button type="button" aria-label={sources[s] + ' · 成交均价'} onClick={() => { selectSide(s); selectMetric('slippage'); }}>{price(row[s].averagePrice)}</button> : '—'}</td>)}</tr>
          </tbody></table>
      </div>
      <div className="qt-pane quality-evidence" aria-label="归因原始记录">
        <header><h5>{sources[source]} · {metrics[metric]}</h5><small>{name(row.code)}</small></header>
        <p className="quality-formula">{formulas[metric]}</p>
        <p className="quality-status">截至 {time(result.through)} · 已完成 {(result.completion * 100).toFixed(0)}%{!result.close && result.reason && ' · ' + explain(result.reason)}</p>
        {result.largest && <p className="quality-driver">绝对影响最大　<b>{parts[result.largest]}</b>　{amount(result.components[result.largest], true)} 元</p>}
        <Receipts opening={result.opening} fills={result.fills} end={result.close} through={result.through} remaining={result.remaining} explain={explain}/>
      </div>
    </div> : <p className="quality-empty">{observations === 0 ? '等待首个盘中观察。首笔调仓获批后，可在这里对照 AI 与规则执行。'
      : report.recorded ? '本日没有需要跟踪的调仓股数。维持原仓的决策可在盘中账户回放查看。' : '所选交易日尚无按批准股数归档的执行证据。'}</p>}
    {lesson && frozen && <div className="quality-lesson"><h5>收盘案例 · {name(frozen.code)}</h5>
      <small>{sources[lesson.source]} · 证据截至 {time(lesson.asOf)}</small><p>{explain(lesson.text)}</p>
      <details><summary>查看收盘讲解的原始记录</summary>
        <p>{frozen.total === null ? '收盘时缺口尚未结算' : '收盘时总执行缺口 ' + amount(frozen.total, true) + ' 元'} · 已成交 {frozen.filled} 股</p>
        <dl className="quality-frozen-costs">{(Object.keys(parts) as Part[]).map(k =>
          <div key={k}><dt>{parts[k]}</dt><dd>{amount(frozen.components[k], true)}</dd></div>)}</dl>
        <Receipts opening={frozen.approval} end={frozen.end} fills={frozen.fills} through={lesson.asOf} remaining={frozen.remaining} explain={explain}/>
      </details></div>}
  </section>;
}
