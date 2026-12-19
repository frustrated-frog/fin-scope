import { useState } from 'react';
import {
  available, intervals, intervalKeys, partKeys, parts, phaseKeys, phases, signed, viewKeys, views,
  type Change, type Detail, type Market, type Part, type Report, type Sample, type Stress, type View,
} from './decayModel';

const explanations: Record<Part, string> = {
  excess: '扣费收益减沪深 300 收益。七项逐日相加，按前一交易日权益折算后取日均。',
  cash: '前收未投股票的权益含现金和应收股息。指数上涨时形成相对拖累，下跌时形成相对缓冲。',
  timing: '开盘新增资金跟随指数日内涨跌，卖出部分避开之后的指数波动。仅衡量市场敞口的变化。',
  buy: '新开和加仓从开盘参考价算到收盘，与同期指数比较。滑点和税费分列。',
  carry: '保留下来的旧股从前收算到当日收盘，含确认的股息，与同期指数比较。',
  sell: '卖出的旧股只算前收到开盘，含确认的股息，与隔夜指数比较。未卖出的部分归续持。',
  fees: '佣金与税费按实际成交记录扣除。负值扩大代表日均负担增加。',
  slippage: '逐笔比较成交价与开盘参考价。买贵或卖低为负，改善为正。',
};

export function Signed({ n, unit = 'bp' }: {
  n?: number | null; unit?: 'bp' | 'cash' | '%' | 'point';
}) {
  if (n == null) {
    return <span className="dc-empty">—</span>;
  }
  const text = signed(n, unit === 'bp' ? 10000 : unit === 'cash' ? 1 : 100);
  return <span className={text.startsWith('+') ? 'dc-up' : text.startsWith('-') ? 'dc-down' : undefined}>
    {text}{unit === '%' && '%'}
  </span>;
}

function Driver({ a, b, change, part }: { a?: Sample; b?: Sample; change?: Change; part: Part }) {
  if (a && b && change && (part === 'buy' || part === 'carry' || part === 'sell')) {
    const item = change.stages[part];
    const x = a.stages[part], y = b.stages[part];
    return <div className="dc-notes">
      <p>{explanations[part]}</p>
      {'reason' in item ? <p>{item.reason}，无法分离资金占比与单位表现。</p> : <>
        <p>资金日均占比 {(100 * x.weight).toFixed(2)}% → {(100 * y.weight).toFixed(2)}%，
          贡献 <Signed n={item.weight} /> 基点/日</p>
        <p>单位资金超额 <Signed n={x.perUnit} /> → <Signed n={y.perUnit} /> 基点，
          贡献 <Signed n={item.perUnit} /> 基点/日</p>
        <p>开发 {x.stockDays} 个股日 / {x.days} 天 · 留出 {y.stockDays} 个股日 / {y.days} 天</p>
      </>}
    </div>;
  }
  return <div className="dc-notes"><p>{explanations[part]}</p>
    {a && b && change && <p>前收平均仓位 {(a.exposure * 100).toFixed(1)}% → {(b.exposure * 100).toFixed(1)}% ·
      日均较对照变化 <Signed n={change.delta.gap} /> 基点</p>}
  </div>;
}

type Props = { data: Report; view: View; change?: Change; select: (next: View) => void };

function Impact({ data, change, part, select }: Omit<Props, 'view'> & { part: Part }) {
  const a = available(data.development), b = available(data.holdout);
  const scale = Math.max(1e-12, ...partKeys.map(k => Math.abs(change?.delta[k] ?? 0)));
  return <>
    <table className="dc-impact" aria-label="日均超额七项分解">
      <thead><tr><th>基点/日</th><th>开发</th><th>留出</th>
        <th>变化</th><th className="dc-mid">−　0　+</th></tr></thead>
      <tbody>{partKeys.map(key => {
        const n = change?.delta[key];
        const width = 50 * Math.abs(n ?? 0) / scale;
        return <tr key={key} data-picked={key === part} onClick={() => select({ kind: 'parts', part: key })}>
          <th scope="row"><button type="button" aria-pressed={key === part}>{parts[key]}</button></th>
          <td><Signed n={a?.mean[key]} /></td><td><Signed n={b?.mean[key]} /></td>
          <td><Signed n={n} /></td><td>{n != null && <div className="dc-track" aria-hidden="true">
            <i className={n < 0 ? 'dc-down' : 'dc-up'} style={{
              left: (n < 0 ? 50 - width : 50) + '%', width: width + '%',
            }} />
          </div>}</td>
        </tr>;
      })}</tbody>
    </table>
    {(part === 'buy' || part === 'carry' || part === 'sell') &&
      (a?.details?.[part] || b?.details?.[part]) && !!(a?.stages[part].stockDays || b?.stages[part].stockDays) &&
      <div className="dc-detail-bar">
        <strong>{parts[part]}</strong>
        <button type="button" onClick={() => select({ kind: 'parts', part, axis: 'band' })}>
          {part === 'buy' ? '区分新开与加仓' : '按持仓天数'}</button>
        <button type="button" onClick={() => select({ kind: 'parts', part, axis: 'code' })}>按证券</button>
      </div>}
    <Driver a={a} b={b} change={change} part={part} />
  </>;
}

function StockDetails({ data, change, view, select }: Omit<Props, 'view'> & { view: Detail }) {
  const { axis, part, focus } = view;
  const [filter, setFilter] = useState('');
  const a = available(data.development), b = available(data.holdout);
  const left = a?.details?.[part][axis], right = b?.details?.[part][axis];
  const delta = (key: string) => (right?.[key]?.mean ?? 0) - (left?.[key]?.mean ?? 0);
  const rank = (key: string) => key === '新开仓' ? 0 : Number(key.match(/\d+/)?.[0] ?? 1);
  const labels = [...new Set([...Object.keys(left ?? {}), ...Object.keys(right ?? {})])]
    .filter(key => axis === 'band' || key.includes(filter));
  labels.sort((x, y) => axis === 'code' ? delta(x) - delta(y) || x.localeCompare(y) : rank(x) - rank(y));
  const band = part === 'buy' ? '新开与加仓' : '持仓天数';
  return <>
    <div className="dc-detail-bar">
      <button type="button" onClick={() => select({ kind: 'parts', part })}>← 七项分解</button>
      <strong>{parts[part]}</strong>
      {axis === 'code' && <input type="search" inputMode="numeric" maxLength={6} placeholder="筛选代码"
        aria-label="筛选证券代码" value={filter} onChange={event => {
          const code = event.target.value.replace(/\D/g, '');
          setFilter(code);
          const exact = code.length === 6 && (left?.[code] || right?.[code]);
          select({ ...view, focus: exact ? code : undefined });
        }} />}
      <div className="dr-phase" role="group" aria-label="交易分组">
        <button type="button" aria-pressed={axis === 'band'} onClick={() => select({ kind: 'parts', part, axis: 'band' })}>{band}</button>
        <button type="button" aria-pressed={axis === 'code'} onClick={() => select({ kind: 'parts', part, axis: 'code' })}>证券</button>
      </div>
    </div>
    <div className="dc-scroll dc-groups" key={axis + filter}>
      <table aria-label={parts[part] + (axis === 'code' ? '证券' : band) + '贡献'}>
        <thead><tr><th>基点/日</th><th>开发</th><th>留出</th><th>变化</th></tr></thead>
        <tbody>
          <tr data-picked={!focus} onClick={() => select({ ...view, focus: undefined })}>
            <th scope="row"><button type="button" aria-pressed={!focus}>全部{parts[part]}</button></th>
            <td><Signed n={a?.mean[part]} /></td><td><Signed n={b?.mean[part]} /></td><td><Signed n={change?.delta[part]} /></td>
          </tr>
          {!labels.length && <tr><td colSpan={4} role="status">没有匹配的证券，清空筛选可查看全部。</td></tr>}
          {labels.map(label => <tr key={label} data-picked={label === focus} onClick={() => select({ ...view, focus: label })}>
            <th scope="row"><button type="button" aria-pressed={label === focus}>{label}</button></th>
            {[left, right].map((group, index) => <td key={phaseKeys[index]}>
              <Signed n={group && (group[label]?.mean ?? 0)} />
              {group && <small>{group[label] ? group[label].stockDays + ' 个股日' : '无该项'}</small>}
            </td>)}
            <td><Signed n={change && left && right ? delta(label) : null} /></td>
          </tr>)}
        </tbody>
      </table>
    </div>
    <div className="dc-notes">
      {focus && <p>{focus} · 单位资金超额　<Signed n={left?.[focus]?.perUnit} /> → <Signed n={right?.[focus]?.perUnit} /> 基点</p>}
      <p>表中贡献按全段收益日平均。选中分组后，右图仅显示出现过该组的日期。</p>
      <p>建仓当天计第 1 日，加仓和部分卖出不重置。股数归零后重新计时。</p>
      <p>一只股票参与一天计一个股日。该项没有发生时贡献为零，单位表现无法计算。</p>
    </div>
  </>;
}

function Environment({ data, view, select, market }: Omit<Props, 'view'> & {
  view: Extract<View, { kind: 'trend' | 'rotation' }>; market: Market;
}) {
  const a = available(data.development), b = available(data.holdout);
  return <>
    <table aria-label={views[view.kind] + '分组核对'}>
      <thead><tr><th>基点/日</th><th>开发</th><th>留出</th><th>频率</th><th>组内</th><th>未配对</th></tr></thead>
      <tbody>{market.groups.map(g => <tr key={g.label} data-picked={view.label === g.label}
        onClick={() => select({ ...view, label: g.label })}>
        <th scope="row"><button type="button" aria-pressed={view.label === g.label}>{g.label}</button></th>
        {phaseKeys.map(p => <td key={p}><Signed n={g[p].mean} /><small>{g[p].days} 日</small></td>)}
        <td><Signed n={g.frequency} /></td><td><Signed n={g.within} /></td>
        <td title={g.reason}><Signed n={g.reason ? g.change : null} /></td>
      </tr>)}
      <tr data-picked={!view.label} onClick={() => select({ kind: view.kind })}>
        <th scope="row"><button type="button" aria-pressed={!view.label}>全段</button></th>
        <td><Signed n={a?.mean.excess} /></td><td><Signed n={b?.mean.excess} /></td>
        <td><Signed n={market.frequency} /></td><td><Signed n={market.within} /></td>
        <td><Signed n={market.unmatched} /></td>
      </tr></tbody>
    </table>
    <div className="dc-notes">
      <p>两段同组各满 {data.regimeMinimum} 日才分解。可比天数为开发 {market.developmentDays} / {a?.days}、
        留出 {market.holdoutDays} / {b?.days}。</p>
      <p>{market.frequency == null ? '没有共同达标的分组，暂时无法区分频率与组内变化。' :
        '频率衡量环境占比变化，组内衡量同类环境的超额变化。其余日期按实际贡献计入未配对。'}</p>
      <p>按前收盘归组，事后补建开发 {a?.reconstructed} 日、留出 {b?.reconstructed} 日。仅供复盘。</p>
    </div>
  </>;
}

function Entries({ data, view, select, change }: Props) {
  const a = available(data.development)?.entries, b = available(data.holdout)?.entries;
  return <>
    <table aria-label="新开仓同期超额">
      <thead><tr><th>时段 / 基点</th><th>开发</th><th>留出</th><th>变化</th></tr></thead>
      <tbody>{intervalKeys.map(key => {
        const left = a?.mean[key], right = b?.mean[key];
        const picked = view.kind === 'entries' && view.interval === key;
        return <tr key={key} data-picked={picked} onClick={() => select({ kind: 'entries', interval: key })}>
          <th scope="row"><button type="button" aria-pressed={picked}>{intervals[key]}</button></th>
          <td><Signed n={left} /></td><td><Signed n={right} /></td>
          <td><Signed n={change && left != null && right != null ? right - left : null} /></td>
        </tr>;
      })}</tbody>
    </table>
    <div className="dc-notes">
      {phaseKeys.map(p => {
        const item = available(data[p])?.entries;
        return item && <p key={p}><strong>{phases[p]}</strong>　{item.total ?
          <>完整 {item.paired} / {item.total} 次，覆盖 {item.days} 个开仓日</> : '无新开仓'}
          {Object.entries(item.missing).map(([reason, count]) => <small key={reason}>{count} 次{reason}</small>)}
        </p>;
      })}
      <p>仅看从零持仓买入。三段观察共用完整样本，同日个股等权，再按开仓日等权。</p>
      <p>前复权行情减同期沪深 300，未计成本。前收至买入时尚未持有，次日开盘仅作观察，不假设卖出。</p>
    </div>
  </>;
}

function Blocks({ view, stress, select }: Pick<Props, 'view' | 'select'> & { stress: Stress }) {
  return <>
    <table aria-label="剔除连续五日的影响">
      <thead><tr><th>变化边界</th><th>开发剔除</th><th>留出剔除</th><th>基点/日</th></tr></thead>
      <tbody>{(['upper', 'lower'] as const).map(bound => {
        const row = stress[bound], selected = view.kind === 'stress' && view.bound === bound;
        return <tr key={bound} data-picked={selected} onClick={() => select({ kind: 'stress', bound })}>
          <th scope="row"><button type="button" aria-pressed={selected}>{bound === 'upper' ? '上界' : '下界'}</button></th>
          {phaseKeys.map(p => <td key={p}>{row[p].start.slice(5)} 至 {row[p].end.slice(5)}
            <small>余下 <Signed n={row[p].mean} /></small></td>)}
          <td><Signed n={row.delta} /></td>
        </tr>;
      })}</tbody>
    </table>
    <div className="dc-notes">
      <p>两段各去掉连续 {stress.days} 个收益日，重新计算日均超额之差。右图显示所选边界剔除的日期。</p>
      <p>上界去掉开发最好、留出最差的一段。下界反过来处理。原成交和持仓保持不变。</p>
      <p>这是对极端交易周影响的检查，无法据此推断统计显著性。</p>
    </div>
  </>;
}

export function Breakdown(props: Props) {
  const { view, change, select } = props;
  function open(kind: View['kind']) {
    if (view.kind === kind) {
      return;
    }
    switch (kind) {
      case 'parts': return select({ kind, part: change?.drag ?? 'excess' });
      case 'entries': return select({ kind, interval: 'session' });
      case 'stress': return select({ kind, bound: 'upper' });
      default: return select({ kind });
    }
  }
  return <div className="dc-factors">
    <div className="dc-toolbar" role="group" aria-label="诊断角度">
      {viewKeys.map(kind => <button type="button" key={kind} aria-pressed={kind === view.kind}
        disabled={!change && kind !== 'entries' && kind !== 'parts'} onClick={() => open(kind)}>{views[kind]}</button>)}
    </div>
    {view.kind === 'parts' && view.axis ? <StockDetails key={view.axis} {...props} view={view} />
      : view.kind === 'parts' ? <Impact {...props} part={view.part} />
      : view.kind === 'entries' ? <Entries {...props} />
        : view.kind === 'stress' ? change && ('reason' in change.sensitivity ?
          <div className="dc-notes">{change.sensitivity.reason}，暂不检查连续五日影响。</div> :
          <Blocks {...props} stress={change.sensitivity} />)
          : change && <Environment {...props} view={view} market={change.regimes[view.kind]} />}
  </div>;
}
