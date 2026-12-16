import { useState } from 'react';
import { share, useAnalysis, type Context } from './analysis';
import { cash, clock, pct, sign, spans, typeOf } from './live';

type Market = {
  minute: number; benchmark: number | null; median: number | null; count: number; up: number; down: number;
  leading: number | null; rest: number | null; leaders: number; split: boolean;
};
type Contrast = { code: string; kind: string; move: number; evidence: number[] };
type Migration = { ends: number[]; totals: number[]; shares: { code: string; percent: number[] }[] };
type Structure = {
  current: Market; splits: Market[]; contrasts: Contrast[]; windows: Migration | null; sessions: Migration | null;
};
type Props = Context & { migration: boolean; replay: (at: number) => void };

function evidence({ kind, evidence: e }: Contrast) {
  if (kind === '缩量新高') {
    return e.map(cash).join(' → ');
  }
  if (kind === '少数股上涨') {
    return '日涨 ' + pct(e[0]) + ' · 上涨占比 ' + share(e[1]);
  }
  return '行业中位 ' + pct(e[0]);
}

function Breadth({ m }: { m: Market }) {
  if (m.median == null) {
    return <small>可比行业不足</small>;
  }
  return <div className="ml-breadth" title={'上涨 ' + m.up + ' · 平盘 ' + (m.count - m.up - m.down) + ' · 下跌 ' + m.down}>
    <b className="ml-up">{m.up}</b><span>
      <i style={{ width: share(100 * m.up / m.count) }} />
      <i style={{ width: share(100 * m.down / m.count) }} />
    </span><b className="ml-down">{m.down}</b>
  </div>;
}

export function StructureView(props: Props) {
  const { value, pending } = useAnalysis<Structure>(props, 'structure');
  if (!value) {
    return pending;
  }
  const { panel, open, replay } = props;
  const { current: m, contrasts, splits } = value;
  const rows = new Map(panel.rows.map(r => [r.code, r]));
  const name = (code: string) => rows.get(code)?.name || code;
  if (props.migration) {
    return <Attention data={value} name={name} open={open} span={panel.span} />;
  }
  const covered = panel.rows.filter(r => r.upNow != null).length;
  const column = spans.indexOf(panel.span);
  const peers = panel.rows.filter(r => typeOf(r.code) === '行业' && r.moves[column] != null)
    .sort((a, b) => Math.abs(b.moves[column]! - m.median!) - Math.abs(a.moves[column]! - m.median!));
  return <div className="ml-desk ml-structure">
    <section className="ml-table">
      <header><h3>沪深 300 与行业</h3><small>{panel.span} 分钟 · {m.count} 个可比行业</small>
        {m.split && <strong className="ml-warn">指数背离</strong>}</header>
      <div className="ml-stats">
        <div>沪深 300<b className={sign(m.benchmark)}>{pct(m.benchmark)}</b></div>
        <div>行业中位<b className={sign(m.median)}>{pct(m.median)}</b></div>
        <div>上涨 / 下跌<Breadth m={m} /></div>
      </div>
      <div className="ml-compare">
        <span>期初领涨组 {m.leaders} 个　<b className={sign(m.leading)}>{pct(m.leading)}</b></span>
        <span>其余行业　<b className={sign(m.rest)}>{pct(m.rest)}</b></span>
        {m.leading != null && m.rest != null && m.leading > 0 && m.rest < 0 && m.leading - m.rest >= .1 * Math.sqrt(panel.span) && <strong className="ml-warn">跟随减弱</strong>}
      </div>
      <header><h3>当日背离时点</h3><small>{splits.length} 分钟 · 选中回看行业分布</small></header>
      <div className="ml-scroll">
        <table aria-label="当日指数背离"><thead><tr>
          <th>时刻</th><th>沪深 300</th><th>行业中位</th><th>差值 pp</th><th>上涨 / 下跌</th>
        </tr></thead>
          <tbody>{splits.map(s => <tr key={s.minute} aria-selected={s.minute === m.minute} onClick={() => replay(s.minute)}>
            <th><button>{clock(s.minute)}</button></th>
            <td className={sign(s.benchmark)}>{pct(s.benchmark)}</td><td className={sign(s.median)}>{pct(s.median)}</td>
            <td>{pct(s.benchmark! - s.median!, '')}</td><td><Breadth m={s} /></td>
          </tr>)}</tbody>
        </table>
        {!splits.length && <p className="ml-empty">截至 {panel.asOf} 暂无符合口径的指数背离。</p>}
      </div>
      <footer>至少 65% 的行业与指数反向，且指数与行业中位差 ≥ {(.1 * Math.sqrt(panel.span)).toFixed(3)} pp。领涨组按窗口起点日涨幅前 25% 划分，两组均取区间涨跌中位数。</footer>
    </section>
    <section className="ml-table">
      <header><h3>行业背离</h3><small>{panel.asOf} · {contrasts.length} 项　涨跌家数覆盖 {covered} 个行业</small></header>
      <div className="ml-scroll">
        {contrasts.length > 0 ? <table aria-label="行业背离证据">
          <thead><tr><th>行业</th><th>现象</th><th>区间涨跌</th><th>对照</th></tr></thead>
          <tbody>{contrasts.map(c => <tr key={c.code + c.kind} onClick={() => open(c.code)}>
            <th><button>{name(c.code)}</button></th><td>{c.kind}</td>
            <td className={sign(c.move)}>{pct(c.move)}</td><td className="ml-evidence">{evidence(c)}</td>
          </tr>)}</tbody>
        </table> : <>
          <p className="ml-quiet">当前有效样本未触发行业背离。{m.median != null && '以下为偏离行业中位数最大的标的。'}</p>
          {m.median != null && <table aria-label="行业中位偏差"><thead><tr>
            <th>行业</th><th>区间涨跌</th><th>偏离中位 pp</th><th>区间成交</th>
          </tr></thead><tbody>{peers.slice(0, 10).map(r => <tr key={r.code} onClick={() => open(r.code)}>
            <th><button>{r.name}</button></th><td className={sign(r.moves[column])}>{pct(r.moves[column])}</td>
            <td>{pct(r.moves[column]! - m.median!, '')}</td><td>{cash(r.amount)}</td>
          </tr>)}</tbody></table>}
        </>}
      </div>
      <footer>对照逆势涨跌、日内新高时连续三段缩量、行业上涨但上涨家数占比低。缺少同步家数时跳过最后一项。</footer>
    </section>
  </div>;
}

function Attention({ data, name, open, span }: {
  data: Structure; name: (code: string) => string; open: Context['open']; span: number;
}) {
  const [halves, setHalves] = useState(false);
  const [order, setOrder] = useState('占比增加');
  const sample = halves ? data.sessions : data.windows;
  const end = (sample?.ends.length || 0) - 1;
  const items = sample?.shares.map(s => ({ ...s, delta: s.percent[end] - s.percent[end - 1] })) || [];
  const ranked = (i: number) => [...items].sort((a, b) => b.percent[i] - a.percent[i]);
  const top = (i: number) => ranked(i).slice(0, 5).reduce((sum, s) => sum + s.percent[i], 0);
  const first = (i: number) => {
    const leaders = ranked(i);
    const tied = leaders.filter(s => s.percent[i] === leaders[0].percent[i]);
    return tied.length > 1 ? tied.length + ' 个并列' : name(leaders[0].code);
  };
  items.sort((a, b) => order === '当前占比' ? b.percent[end] - a.percent[end] :
    order === '占比增加' ? b.delta - a.delta : a.delta - b.delta);
  const max = Math.max(.0001, ...items.map(s => Math.abs(s.delta)));
  return <section className="ml-table ml-analysis">
    <header><h3>成交额占比</h3>
      <nav aria-label="成交份额区间">
        <button aria-pressed={!halves} onClick={() => setHalves(false)}>相邻 {span} 分钟</button>
        <button aria-pressed={halves} onClick={() => setHalves(true)}>上午与午后</button>
      </nav>
      <nav aria-label="成交份额排序">{['占比增加', '占比减少', '当前占比'].map(o =>
        <button key={o} aria-pressed={order === o} onClick={() => setOrder(o)}>{o}</button>)}</nav>
    </header>
    {!sample ? <p className="ml-empty">{halves ? '午后至少需要 13:01 起的两个连续时点。' :
      '需要同一时段两个完整的 ' + span + ' 分钟窗口。'}两段行业覆盖均须达 80%，且各段总成交额大于零。</p> : <>
      <div className="ml-stats">
        <div>成交占比第一<b>{first(end - 1)} → {first(end)}</b></div>
        <div>前五行业合计<b>{share(top(end - 1))} → {share(top(end))}</b></div>
        <div>{items.length} 个行业成交额<b>{cash(sample.totals[end - 1])} → {cash(sample.totals[end])}</b></div>
      </div>
      <div className="ml-scroll" key={order + halves}>
        <table aria-label="行业成交份额"><thead><tr><th>行业</th>
          {sample.ends.map((t, i) => <th key={t}>{halves ? (i ? '午后至 ' : '上午至 ') : ''}{clock(t)}</th>)}
          <th>占比变化 pp</th><th className="ml-lane">减少　 /　 增加</th><th>本期成交</th>
        </tr></thead><tbody>{items.map(s => <tr key={s.code} onClick={() => open(s.code)}>
          <th><button>{name(s.code)}</button></th>
          {s.percent.map((v, i) => <td key={i}>{share(v)}</td>)}
          <td>{pct(Math.round(s.delta * 10000) / 10000, '')}</td><td><div className="ml-share"><i style={{
            width: share(50 * Math.abs(s.delta) / max), [s.delta < 0 ? 'right' : 'left']: '50%',
            backgroundColor: s.delta < 0 ? 'var(--ml-gold)' : 'var(--ml-blue)' }} /></div></td>
          <td>{cash(Math.round(s.percent[end] * sample.totals[end]) / 100)}</td>
        </tr>)}</tbody></table>
      </div>
      <footer>按相同行业成交额合计计算占比，变化取最后两列的差值。{halves ?
        '上午从 09:30、午后从 13:01 起算，时长可能不同。' : '每列为截至该分钟的独立窗口。'}均不含起点，成交占比变化不代表净流入或净流出。</footer>
    </>}
  </section>;
}
