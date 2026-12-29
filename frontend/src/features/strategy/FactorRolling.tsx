import { useState, type KeyboardEvent } from 'react';
import { modes, names, type Mode, type Part } from './factorReport';
import { pct, signed, tone } from './longHorizonReport';

type Props = { part: Part; rule: string; mode: Mode; onMode: (mode: Mode) => void };

function navigate(e: KeyboardEvent<HTMLButtonElement>, i: number, last: number, choose: (index: number) => void) {
  const movement: Record<string, number> = { ArrowLeft: Math.max(0, i - 1), ArrowRight: Math.min(last, i + 1), Home: 0, End: last };
  const next = movement[e.key];
  if (next !== undefined) {
    e.preventDefault();
    choose(next);
    (e.currentTarget.parentElement?.children[next] as HTMLButtonElement)?.focus();
  }
}

export function FactorRolling({ part, rule, mode, onMode }: Props) {
  const rows = part.windows;
  const last = rows.length - 1;
  const [index, choose] = useState(last);
  const annual = part.annual[rule][mode];
  const values = rows.map(r => r[mode][rule].net - r.refs['000300']);
  const upper = Math.max(1, Math.ceil(Math.max(...values) * 10)) / 10;
  const lower = Math.min(-1, Math.floor(Math.min(...values) * 10)) / 10;
  const scale = 100 / (upper - lower);
  const zero = upper * scale;
  const row = rows[index];
  const metric = row[mode][rule];

  return <section className="lh-panel factor-roll">
    <header>
      <h4>滚动 12 个月超额 <small>相对沪深 300 · 百分点</small></h4>
      <nav aria-label="年度起算方式">{(Object.keys(modes) as Mode[]).map(k =>
        <button key={k} type="button" aria-pressed={mode === k} onClick={() => onMode(k)}>{modes[k]}</button>)}</nav>
    </header>
    <div className="lh-line">
      <span>正收益 <b>{annual.positive}/{annual.count}</b></span>
      <span>胜指数 <b>{annual.winIndex}/{annual.count}</b></span>
      <span>胜原组 <b>{rule === 'BALANCED' ? '自身' : annual.winBase + '/' + annual.count}</b></span>
      <span>超额 ≥ 50 点 <b>{annual.goals}/{annual.count}</b></span>
    </div>
    <div className="factor-plot">
      {[upper, 0, lower].map(v =>
        <div key={v} className="factor-grid" data-zero={v === 0} style={{ top: (upper - v) * scale + '%' }}>
          <span>{signed(v, 0)}</span>
        </div>)}
      <div className="factor-bars" role="group" aria-label={names[rule] + '滚动超额，可用左右方向键选择'}>
        {values.map((v, i) => {
          const r = rows[i];
          const flagged = r[mode][rule].flagged > 0;
          const label = r.start + ' 至 ' + r.end + '，超额 ' + signed(v) + ' 个百分点' + (flagged ? '，估值待核' : '');
          return <button type="button" key={r.start} aria-label={label} title={label} tabIndex={i === index ? 0 : -1}
            aria-pressed={i === index} data-flag={flagged} onClick={() => choose(i)}
            onKeyDown={e => navigate(e, i, last, choose)}>
            <i className={tone(v)} style={{ top: (zero - Math.max(0, v) * scale) + '%',
              height: Math.abs(v) * scale + '%' }} />
          </button>;
        })}
      </div>
    </div>
    <div className="factor-axis">
      {[0, Math.floor(last / 2), last].map(i => <span key={i}>{rows[i].start.slice(0, 7)}</span>)}
    </div>
    <div className="factor-readout" aria-live="polite">
      <div>{row.start} 至 {row.end}
        <strong className={tone(values[index])}>超额 {signed(values[index])} 点</strong>
      </div>
      <div className="lh-line">
        <span>净收益 <b className={tone(metric.net)}>{pct(metric.net)}</b></span>
        <span>回撤 <b className={tone(metric.drawdown)}>{pct(metric.drawdown)}</b></span>
        <span>沪深 300 <b>{pct(row.refs['000300'])}</b></span>
        <span>原组 <b>{pct(row[mode].BALANCED.net)}</b></span>
      </div>
      {metric.flagged > 0 && <p className="lh-warn">该窗口有长期停牌、边界估值或权益标记。</p>}
    </div>
    <p>横轴为起始月，窗口相互重叠。最差收益 <b className={tone(annual.low)}>{pct(annual.low)}</b>，
      中位收益 {pct(annual.median)}，最高超额 {signed(annual.best)} 点。
      {annual.flagged > 0 && <span className="lh-warn"> 有 {annual.flagged} 个窗口带核对标记。</span>}</p>
  </section>;
}
