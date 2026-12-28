import { useMemo, useState } from 'react';
import { EarningsLimitChecks } from './EarningsLimitChecks';
import { EarningsLimitYears } from './EarningsLimitYears';
import { ParticipationRibbon } from './ParticipationRibbon';
import { earningsDownload } from './earningsCsv';
import {
  comparators, editions, limits, variants, yearlyPairs,
  type Comparator, type Condition, type Edition, type LimitStudy, type Selection,
} from './earningsLimitReport';
import { validLimits } from './earningsLimitsValidation';
import { modeList, modes, type EarningsReport, type Era, type Mode, type Scenario } from './earningsReport';
import { money, pct, ratio, signed, tone } from './longHorizonReport';

function Matrix({ board, scenario, condition, choose }: Selection & { choose: (row: Condition) => void }) {
  const prior = board.full.BALANCED[scenario];
  const main = board.full[condition.main][scenario];
  const base = board.full[condition.base][scenario];
  const seats = board.seats[condition.main];
  return <section className="lh-panel lh-q-table">
    <header><h4>同一条件下的扣费后收益</h4><span>差值单位为百分点</span></header>
    <table aria-label="限制条件收益对照"><thead><tr>
      <th>条件</th><th>主组</th><th>同条件原组</th><th>两组差</th><th>较未限制原组</th><th>主组回撤</th>
    </tr></thead><tbody>{limits.map(item => {
      const row = board.full[item.main][scenario];
      const peer = board.full[item.base][scenario];
      return <tr key={item.main} data-active={item === condition}>
        <th><button type="button" aria-pressed={item === condition} onClick={() => choose(item)}>{item.name}</button></th>
        <td className={tone(row.net)}>{pct(row.net)}</td><td className={tone(peer.net)}>{pct(peer.net)}</td>
        <td className={tone(row.net - peer.net)}>{signed(row.net - peer.net)}</td>
        <td className={tone(row.net - prior.net)}>{signed(row.net - prior.net)}</td>
        <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td>
      </tr>;
    })}</tbody></table>
    <h5>{condition.name} · 全期交易</h5>
    <table aria-label="所选限制交易成本"><thead><tr>
      <th>组合</th><th>最大回撤</th><th>成本率</th><th>平均仓位</th><th>成交 / 笔</th>
    </tr></thead><tbody>{[main, base].map((m, i) => <tr key={i}>
      <th>{i ? '同条件原组' : '主组'}</th><td className={tone(m.drawdown)}>{pct(m.drawdown)}</td>
      <td>{ratio(m.costRate)}</td><td>{ratio(m.exposure)}</td><td>{money(m.fills)}</td>
    </tr>)}</tbody></table>
    <p>主组每月最大行业平均占 {(seats.largest / seats.months).toFixed(2)} 席，最多 {seats.peak} 席。
      盈利改善 {money(seats.rising)} / {money(seats.size)} 席次，行业未知 {seats.missing} 席次。</p>
    <small>主组加入盈利加速与同行改善。原组使用分红、防御与残差动量。成本率含费用与滑点，分母为初始本金。</small>
  </section>;
}

function Years(props: Selection & {
  mode: Mode; chooseMode: (m: Mode) => void; peer: Comparator; choosePeer: (k: Comparator) => void;
  i: number; choose: (n: number) => void;
}) {
  const { p, condition, mode, chooseMode, peer, choosePeer, i, choose } = props;
  const n = p.windows.length;
  const { main, base, original, gaps } = yearlyPairs(props, mode);
  const values = gaps[peer];
  const bars = values.map((v, j) => ({
    date: p.windows[j].end, value: v,
    label: p.windows[j].end + ' 主组较' + comparators[peer] + ' ' + signed(v) + ' 个百分点',
  }));
  const rows = [{ title: '主组', row: main }, { title: '同条件原组', row: base }];
  if (condition !== limits[0]) {
    rows.push({ title: '未限制原组', row: original });
  }
  return <section className="lh-panel lh-month-detail eb-windows">
    <header><h4>{condition.name} · 滚动十二个月</h4>
      <nav aria-label="限制年度起步方式">{modeList.map(k =>
        <button type="button" key={k} aria-pressed={mode === k} onClick={() => chooseMode(k)}>{modes[k]}</button>)}</nav>
    </header>
    <div className="eb-caption">
      <label>主组减
        <select aria-label="限制年度比较基准" value={peer} onChange={e => choosePeer(e.target.value as Comparator)}>
          {(Object.keys(comparators) as Comparator[]).map(k => <option key={k} value={k}>{comparators[k]}</option>)}
        </select>
      </label>
      <span>胜同条件 {gaps.matched.filter(v => v > 0).length} / {n}　胜未限制 {gaps.original.filter(v => v > 0).length} / {n}</span>
    </div>
    <ParticipationRibbon label="按年度查看限制收益差" bars={bars} selected={i} choose={choose} />
    <div className="eb-caption">
      <select aria-label="限制对照年度" value={i} onChange={e => choose(Number(e.target.value))}>
        {p.windows.map((w, index) => <option key={w.end} value={index}>{w.start} 至 {w.end}</option>)}
      </select>
      <b className={tone(values[i])}>{signed(values[i])} 个百分点</b>
    </div>
    <table aria-label="限制年度明细"><thead><tr>
      <th>组合</th><th>净收益</th><th>最大回撤</th><th>权益与估值</th>
    </tr></thead><tbody>{rows.map(({ title, row }) => <tr key={title}><th>{title}</th>
      <td className={tone(row.net[i])}>{pct(row.net[i])}</td>
      <td className={tone(row.drawdown[i])}>{pct(row.drawdown[i])}</td>
      <td className={row.flagged[i] ? 'lh-warn' : ''}>{row.flagged[i] ? '有标记' : '无标记'}</td>
    </tr>)}</tbody></table>
    <p>胜沪深 300 共 {gaps.index.filter(v => v > 0).length} / {n} 次，超额最高
      <b className={tone(Math.max(...gaps.index))}> {signed(Math.max(...gaps.index))} 点</b>，
      达到 50 点 {gaps.index.filter(v => v >= .5).length} 次。</p>
    <small>当窗沪深 300 {pct(p.windows[i].references['000300'])}。窗口相互重叠。左右键切换年度。</small>
  </section>;
}

function Timeline({ data, study, selection }: { data: EarningsReport; study: LimitStudy; selection: Selection }) {
  const [mode, chooseMode] = useState<Mode>('cash');
  const [peer, choosePeer] = useState<Comparator>('original');
  const { windows } = selection.p;
  const [index, setIndex] = useState(windows.length - 1);
  const [year, setYear] = useState(windows[index].end.slice(0, 4));
  function select(value: string, indices: number[]) {
    setYear(value);
    if (indices.length && !indices.includes(index)) {
      setIndex(indices[indices.length - 1]);
    }
  }
  return <>
    <Years {...selection} mode={mode} chooseMode={chooseMode} peer={peer} choosePeer={choosePeer}
      i={index} choose={i => select(windows[i].end.slice(0, 4), [i])} />
    <EarningsLimitYears data={data} study={study} selection={selection} year={year} select={select}
      mode={mode} peer={peer} choosePeer={choosePeer} />
  </>;
}

export function EarningsLimits({ data, era, scenario }: { data: EarningsReport; era: Era; scenario: Scenario }) {
  const [condition, choose] = useState<Condition>(limits[3]);
  const [version, setVersion] = useState<Edition>('whole');
  const study = data.limitsStudy;
  const valid = useMemo(() => study && validLimits(data, study), [data, study]);
  if (data.limitsError || (study && !valid)) {
    return <p role="alert">限制对照的账本、情景或统计核验未通过。首轮研究仍可查看。</p>;
  }
  if (!study) {
    return <p role="status">本地未载入行业与盈利限制对照，首轮研究仍可查看。</p>;
  }
  const edition = era === 'latest' ? version : 'raw';
  const series = study.parts[era];
  const board = series.boards[edition]!;
  const selection = { p: data.parts[era], era, series, condition, scenario, edition, board };
  return <>
    <div className="lh-picker eb-limit-picker">
      <strong>{condition.name}</strong>
      {era === 'latest' ? <nav aria-label="限制对照记账口径">{variants(era).map(v =>
        <button type="button" key={v} aria-pressed={edition === v} onClick={() => setVersion(v)}>{editions[v]}</button>
      )}</nav> : <span>本段无本次特别分红及换股，沿用原账</span>}
      <button type="button" onClick={() => earningsDownload(data, study)}>导出限制年度 CSV</button>
    </div>
    <div className="eb-grid">
      <Matrix {...selection} choose={choose} />
      <Timeline data={data} study={study} selection={selection} key={era} />
      <EarningsLimitChecks {...selection} />
    </div>
  </>;
}
