import { useState } from 'react';
import { ParticipationRibbon } from './ParticipationRibbon';
import { money, pct, ratio, signed, tone } from './longHorizonReport';
import { earningsDownload } from './earningsCsv';
import {
  cases, comparisons, formulas, modeList, modes, names, peers, references, refs, rules, scenarios, yearly,
  type EarningsReport, type Mode, type Part, type Peer, type Rule, type Scenario,
} from './earningsReport';

type Selection = { p: Part; rule: Rule; scenario: Scenario };

function Matrix({ p, rule, scenario, choose }: Selection & { choose: (r: Rule) => void }) {
  const original = p.full.BALANCED[scenario];
  return <section className="lh-panel lh-q-table eb-matrix">
    <header><h4>同起点扣费后表现</h4><span>点选规则联动年度分布</span></header>
    <table aria-label="十组规则全期收益"><thead><tr>
      <th>组合</th><th>累计收益</th><th>较原组 / 点</th><th>最大回撤</th><th>成本率</th><th>成交 / 笔</th>
    </tr></thead><tbody>{rules.map(k => {
      const row = p.full[k][scenario];
      const gap = row.net - original.net;
      return <tr key={k} data-active={k === rule}>
        <th><button type="button" aria-pressed={k === rule} onClick={() => choose(k)}>{names[k]}</button></th>
        <td className={tone(row.net)}>{pct(row.net)}</td>
        <td className={tone(gap)}>{k === 'BALANCED' ? '原组' : signed(gap)}</td>
        <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td>
        <td>{ratio(row.costRate)}</td><td>{money(row.fills)}</td>
      </tr>;
    })}</tbody></table>
    <p><strong>{names[rule]}</strong>　{formulas[rule]}平均仓位 {ratio(p.full[rule][scenario].exposure)}。</p>
    <small>差值单位为百分点。成本率为全期费用与滑点之和除以初始本金。</small>
  </section>;
}

function Windows({ p, rule, scenario, mode, setMode, peer, setPeer }: Selection & {
  mode: Mode; setMode: (m: Mode) => void; peer: Peer; setPeer: (k: Peer) => void;
}) {
  const [i, choose] = useState(p.windows.length - 1);
  const { summary, row, spreads } = yearly(p, rule, scenario, mode);
  const window = p.windows[i];
  const original = p.paths[scenario][mode].BALANCED;
  const values = spreads(peer);
  const bars = values.map((v, j) => ({
    date: p.windows[j].end, value: v,
    label: p.windows[j].end + ' 比' + comparisons[peer] + ' ' + signed(v) + ' 个百分点',
  }));
  const label = (key: Peer) => key === 'BALANCED' ? original.net[i] : window.references[key];
  const same = rule === 'BALANCED' && peer === 'BALANCED';
  return <section className="lh-panel lh-month-detail eb-windows">
    <header><h4>滚动十二个月</h4>
      <nav aria-label="年度起步方式">{modeList.map(k =>
        <button type="button" key={k} aria-pressed={k === mode} onClick={() => setMode(k)}>{modes[k]}</button>)}</nav>
    </header>
    <div className="eb-caption">
      <label>收益差 / 点
        <select aria-label="年度比较基准" value={peer} onChange={e => setPeer(e.target.value as Peer)}>
          {peers.map(k => <option key={k} value={k}>{comparisons[k]}</option>)}
        </select>
      </label>
      <span>{same ? '与自身相同' : '胜出 ' + summary.wins[peer] + ' / ' + summary.count}
       　亏损 {summary.losses}　待核 {summary.flagged}</span>
    </div>
    <ParticipationRibbon label="按结束月选择年度收益差" bars={bars} selected={i} choose={choose} />
    <div className="eb-caption">
      <select aria-label="完整年度窗口" value={i} onChange={e => choose(Number(e.target.value))}>
        {p.windows.map((w, n) => <option key={w.end} value={n}>{w.start} 至 {w.end}</option>)}
      </select>
      <b className={tone(values[i])}>{signed(values[i])} 个百分点</b>
    </div>
    <table aria-label="所选年度明细"><thead><tr><th>区间账户</th><th>净收益</th><th>最大回撤</th><th>原账</th></tr></thead>
      <tbody>{(rule === 'BALANCED' ? [rule] : [rule, 'BALANCED'] as Rule[]).map(k => {
        const series = p.paths[scenario][mode][k];
        return <tr key={k}><th>{names[k]}</th><td className={tone(series.net[i])}>{pct(series.net[i])}</td>
          <td className={tone(series.drawdown[i])}>{pct(series.drawdown[i])}</td>
          <td className={series.flagged[i] ? 'lh-warn' : ''}>{series.flagged[i] ? '有待核项' : '无标记'}</td></tr>;
      })}</tbody></table>
    <div className="lh-line">{refs.map(k =>
      <span key={k}>{references[k]} <b className={tone(label(k))}>{pct(label(k))}</b></span>)}</div>
    <p>相对沪深 300 最好 <strong className={tone(summary.best)}>{signed(summary.best)} 点</strong>，
      达到 50 点 {summary.goals} / {summary.count} 次。最差年度收益 <span className={tone(summary.low)}>{pct(summary.low)}</span>。</p>
    <small>{mode === 'cash' ? '每个起点单独从现金建仓。' : '沿用原持仓与应收，在窗口起点重置回撤高点。'}
      窗口重叠，待核含配股价差和端点无成交。可用左右键切换。</small>
  </section>;
}

function Stress({ p, rule, scenario, choose }: Selection & { choose: (c: Scenario) => void }) {
  return <section className="lh-panel lh-q-table">
    <header><h4>更换成交条件</h4><span>{names[rule]} · 全期</span></header>
    <table aria-label="五种交易情景"><thead><tr>
      <th>本金 / 条件</th><th>净收益</th><th>原组</th><th>差值 / 点</th><th>最大回撤</th><th>待核 / 项</th>
    </tr></thead><tbody>{scenarios.map(c => {
      const row = p.full[rule][c];
      const base = p.full.BALANCED[c].net;
      return <tr key={c} data-active={scenario === c}>
        <th><button type="button" aria-pressed={scenario === c} onClick={() => choose(c)}>{cases[c]}</button></th>
        <td className={tone(row.net)}>{pct(row.net)}</td><td className={tone(base)}>{pct(base)}</td>
        <td className={tone(row.net - base)}>{signed(row.net - base)}</td>
        <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td><td>{row.pending}</td>
      </tr>;
    })}</tbody></table>
    <p>月末收盘定目标，下一交易日开盘成交。双倍摩擦将佣金和滑点翻倍。晚一日使用第二个开盘。</p>
  </section>;
}

export function EarningsReturns({ data, p, rule, scenario, choose, setScenario }: Selection & {
  data: EarningsReport; choose: (r: Rule) => void; setScenario: (c: Scenario) => void;
}) {
  const [mode, setMode] = useState<Mode>('cash');
  const [peer, setPeer] = useState<Peer>('BALANCED');
  const current = p.full[rule][scenario];
  return <div className="eb-grid">
    <Matrix p={p} rule={rule} scenario={scenario} choose={choose} />
    <Windows p={p} rule={rule} scenario={scenario} key={p.end} mode={mode} setMode={setMode}
      peer={peer} setPeer={setPeer} />
    <Stress p={p} rule={rule} scenario={scenario} choose={setScenario} />
    <section className="lh-panel">
      <header><h4>同期参照</h4><button type="button" onClick={() => earningsDownload(data)}>导出全部年度 CSV</button></header>
      <table aria-label="所选组合与同期参照"><thead><tr>
        <th>指数或基金</th><th>累计收益</th><th>最大回撤</th><th>组合减参照 / 点</th>
      </tr></thead><tbody>{refs.map(k => {
        const { net, drawdown } = p.references[k];
        const gap = current.net - net;
        return <tr key={k}><th>{references[k]}</th><td className={tone(net)}>{pct(net)}</td>
          <td className={tone(drawdown)}>{pct(drawdown)}</td><td className={tone(gap)}>{signed(gap)}</td></tr>;
      })}</tbody></table>
      <p>沪深 300 为价格指数，510300 跟踪沪深 300，512890 为红利低波基金。基金按含分配口径近似，未套用组合交易费。</p>
      <small>导出含两段、五种情景、十种规则和两种起算方式，共 7,000 行。仅作回放核对。</small>
    </section>
  </div>;
}
