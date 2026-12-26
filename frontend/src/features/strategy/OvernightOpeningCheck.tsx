import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { OvernightOpeningExtremes } from './OvernightOpeningExtremes';
import { OvernightOpeningFlatHistory } from './OvernightOpeningFlatHistory';
import { OvernightOpeningLocation } from './OvernightOpeningLocation';
import { OvernightOpeningPrices } from './OvernightOpeningPrices';
import { OvernightOpeningRotation } from './OvernightOpeningRotation';
import type { OpeningDirection, OpeningGroup, OpeningRow, OpeningShapeRanking } from './overnightTailSelectionTypes';
import type { OvernightQuantEvaluation } from './overnightTypes';
import './OvernightSelection.css';
import './OvernightOpeningCheck.css';

const points = (n?: number) => n == null ? '—' : (100 * n).toFixed(3);
const ratio = (n?: number) => n == null ? '—' : `${(100 * n).toFixed(1)}%`;
function move(n?: number) {
  if (n != null && Math.abs(n) >= .00995 && Math.abs(n) < .01) {
    return n > 0 ? '<+1.00%' : '>-1.00%';
  }
  if (n == null || n === 0 || Math.abs(n) >= .00005) {
    return percent(n);
  }
  return Math.abs(n) < .000005 ? (n > 0 ? '微涨' : '微跌') : `${n > 0 ? '+' : ''}${(100 * n).toFixed(3)}%`;
}
const missing = { NO_TAIL: '前一交易日无准时原榜', SHORT: '训练或校准样本不足', UNVERIFIED: '冻结记录核验失败', NOT_FROZEN: '无前向冻结' };
const statuses = { NO_QUOTE: '无有效首根线', PENDING: '等待十点', MISSING_EXIT: '缺有效结算', EX_DATE: '除权日剔除', SETTLED: '已结算' };
const families = { JOINT: '联合分时', DAILY_MINUTE: '日线＋分钟', LOCAL: '个股分时' };
const directionNames = {
  baseProbability: '基础版', cohortProbability: '原榜方向', activityProbability: '开盘量价', typicalProbability: '十日走势与量能',
  balancedProbability: '开盘与十点预期差',
  confirmedProbability: '尾盘三时点确认',
  fusedProbability: '双模型三时点确认',
  reboundProbability: '开盘低位反弹',
  persistenceProbability: '个股早盘双周期确认',
  gapProbability: '低开缺口反弹',
  flatAdjustedProbability: '窄幅平盘校正',
  moveBlendProbability: '方向与涨跌幅融合',
  ceilingBlendProbability: '融合预测与价格上限校正',
};

function ShapeRanking({ stats }: { stats: OpeningShapeRanking }) {
  const entries = [['原榜方向', stats.cohort], ['量价试排', stats.shape], ['十日走势与量能', stats.typical]] as const;
  return <>
    <table aria-label="同股同量试排"><thead><tr>
      <th>方法</th><th>入选</th><th>已结算</th><th>上涨</th><th>上涨占比</th><th>已核上涨</th>
    </tr></thead><tbody>{entries.map(([name, r]) => <tr key={name}>
      <th scope="row">{name}</th><td>{r.selected}</td><td>{r.settled}</td><td>{r.settled ? r.up : '—'}</td>
      <td>{r.settled ? ratio(r.up / r.settled) : '—'}</td>
      <td>{r.verified ? `${r.verifiedUp} / ${r.verified}` : '—'}</td>
    </tr>)}</tbody></table>
    <p>09:40 后从三组都有数据的股票中各取前 25%，至少 6 只，名额向下取整。边界并列则当日不比较。
      上涨占比按已结算数计算，缺结算不补位。已核仅含除权已核验样本。</p>
  </>;
}

function DirectionCheck({ stats, shape }: { stats: OpeningDirection; shape?: OpeningShapeRanking }) {
  const [view, setView] = useState<'direction' | 'rank' | 'shape'>('direction');
  const trial = view === 'shape' ? shape : undefined;
  const ranked = view === 'rank';
  const scores = [['主预测', stats.base], ['原榜方向', stats.cohort]] as const;
  return <section className="on-check-block on-opening-direction">
    <div className="on-direction-header">
      <div className="on-order" role="group" aria-label="方向对照口径">
        <button type="button" aria-pressed={!ranked && !trial} onClick={() => setView('direction')}>上涨识别</button>
        <button type="button" aria-pressed={ranked} onClick={() => setView('rank')}>概率前 25%</button>
        {shape && <button type="button" aria-pressed={!!trial} onClick={() => setView('shape')}>量价试排</button>}
      </div>
      {trial ? <span>{trial.days} 日配对 {trial.paired} / {trial.quotes} 只次</span>
        : <span>{stats.days} 日配对 {stats.samples} 只次 · 实涨 {stats.up}</span>}
    </div>
    {trial ? <ShapeRanking stats={trial} /> : ranked ? <>
      <table aria-label="上涨概率前四分之一"><thead><tr>
        <th>模型</th><th>入选</th><th>已结算</th><th>上涨</th><th>涨 ≥1%</th><th>跌 ≥1%</th>
      </tr></thead><tbody>{scores.map(([label, s]) => <tr key={label}>
        <th scope="row">{label}</th><td>{s.selected}</td><td>{s.settled}</td>
        <td>{s.settled ? s.winners : '—'}</td><td>{s.settled ? s.strong : '—'}</td><td>{s.settled ? s.drops : '—'}</td>
      </tr>)}</tbody></table>
      <p>09:40 后在同日双份预测中各取前 25%，至少 6 只才排，人数向下取整。不限于看涨股，缺结算不补位。蓝色序号为各自入选名次。</p>
    </> : <>
      <table aria-label="同股上涨识别"><thead><tr>
        <th>模型</th><th>抓对上涨</th><th>误报</th><th>漏报</th><th>方向命中</th><th>已核命中</th><th>Brier</th>
      </tr></thead><tbody>{scores.map(([label, s]) => <tr key={label}>
        <th scope="row">{label}</th><td>{s.hits}</td><td>{s.falseAlarms}</td><td>{s.missed}</td>
        <td>{s.correct} / {stats.samples}</td>
        <td>{stats.verified ? `${s.verifiedCorrect} / ${stats.verified}` : '—'}</td>
        <td>{s.brier?.toFixed(4) ?? '—'}</td>
      </tr>)}</tbody></table>
      <p>超过 50% 算看涨。原榜方向找回主预测的 {stats.recovered} 次漏报，另漏掉主预测命中的 {stats.lost} 次。
        {stats.strong > 0 && `涨幅 ≥1% 共 ${stats.strong} 次，主预测命中 ${stats.base.strongHits} 次，原榜方向命中 ${stats.cohort.strongHits} 次。`}
        已核仅含除权已核验样本。全猜未涨命中 {stats.samples - stats.up} 次。</p>
    </>}
  </section>;
}

function Measures({ group }: { group: OpeningGroup }) {
  if (!group.samples) {
    return <p className="on-check-empty">已取得 {group.quotes} / {group.candidates} 份预测，尚无可配对的十点结算。</p>;
  }
  const direction = group.direction?.samples ? group.direction : undefined;
  return <div className="on-check-grid">
    <section className="on-check-block">
      <h5>平均绝对误差<span>{group.days} 日等权 · 单位为百分点</span></h5>
      <table aria-label="十点预测误差"><thead><tr><th>预测区间</th><th>对照</th><th>对照误差</th><th>修正误差</th></tr></thead>
        <tbody><tr><th scope="row">09:35 至十点</th><td>价格不变</td><td>{points(group.flatMae)}</td><td>{points(group.mae)}</td></tr>
          <tr><th scope="row">尾盘至十点</th><td>原分时榜</td><td>{points(group.tailMae)}</td><td>{points(group.updatedMae)}</td></tr></tbody>
      </table>
      <p>全程误差包含已经看到的前五分钟。
        {group.gainWithoutBest != null && `去掉改善最大的一天后，剩余时段误差比价格不变${group.gainWithoutBest < 0 ? '高' : '低'} ${points(Math.abs(group.gainWithoutBest))} 个百分点。`}
        {direction && `已取价 ${group.quotes} / ${group.candidates}，结算 ${group.samples}，80% 区间覆盖 ${ratio(group.coverage)}。`}</p>
    </section>
    {direction ? <DirectionCheck stats={direction} shape={group.shapeRanking} /> : <section className="on-check-block">
      <h5>剩余 25 分钟方向<span>超过 50% 计为看涨 · 平盘计未涨</span></h5>
      <table aria-label="剩余时段方向与区间"><thead><tr>
        <th>方向命中</th><th>看涨 / 实涨</th><th>全猜未涨命中</th><th>Brier</th><th>区间覆盖</th>
      </tr></thead><tbody><tr>
        <td>{group.correct} / {group.samples}</td><td>{group.called} / {group.up}</td>
        <td>{group.up == null ? '—' : group.samples - group.up} / {group.samples}</td>
        <td>{group.brier?.toFixed(4)}</td><td>{ratio(group.coverage)}</td>
      </tr></tbody></table>
      <p>固定猜 50% 的概率误差为 0.2500，越低越好。区间目标覆盖 80%。
        {group.candidates} 只次中有 {group.quotes} 份预测，已配对 {group.samples} 只次，其中 {group.unchecked} 只次待核除权。</p>
    </section>}
  </div>;
}

function Interval({ row, span }: { row: OpeningRow; span: number }) {
  if (row.p10 == null || row.p90 == null) {
    return <small>未覆盖</small>;
  }
  const left = (n: number) => `${50 + 50 * n / span}%`;
  const text = `${percent(row.p10)} 至 ${percent(row.p90)}`;
  return <span className="on-opening-interval" role="img" aria-label={`80% 区间 ${text}，实际 ${percent(row.actualMove)}`} title={text}>
    <i style={{ left: left(row.p10), width: `${50 * (row.p90 - row.p10) / span}%` }} />
    {row.actualMove != null && <b data-outside={row.actualMove < row.p10 || row.actualMove > row.p90}
      style={{ left: left(row.actualMove) }} />}
  </span>;
}

function Probability({ value, rank }: { value?: number; rank?: number }) {
  // A displayed 50.0% must not hide a positive call just above the decision boundary.
  const text = value != null && value > .5 && ratio(value) === '50.0%' ? '>50.0%' : ratio(value);
  return <td>{rank != null && <><span className="on-opening-rank" aria-label={`入选第 ${rank} 名`}>#{rank}</span>{' '}</>}{text}</td>;
}

function StockRows({ rows, replay, extremes }: { rows: OpeningRow[]; replay: boolean; extremes: boolean }) {
  const paired = rows.some(r => r.cohortProbability != null);
  const ranked = rows.some(r => r.shapeRank != null);
  const trial = rows.some(r => r.resolutionProbability != null);
  const span = Math.max(.01, ...rows.flatMap(r => [Math.abs(r.p10 ?? 0), Math.abs(r.p90 ?? 0), Math.abs(r.actualMove ?? 0)]));
  if (extremes && !rows.some(r => r.strongProbability != null)) {
    return <p className="on-check-empty">所选日没有可核验的强涨预测，保留原修正记录。</p>;
  }
  return <div className="on-check-scroll">
    <table aria-label={extremes ? '逐股强涨检验' : '开盘后逐股修正'}><thead><tr>
      <th>原榜顺序</th><th>{replay ? '09:35 价格 / 元' : '冻结时刻'}</th><th>前五分钟</th>
      {extremes ? <>
        <th>上涨概率</th><th>双向波动</th><th>涨 ≥1% 概率</th><th>跌 ≥1% 概率</th>
        <th>历史强涨率</th><th>严格条件</th><th>实际后 25 分钟</th>
      </> : <>
        <th>{paired ? '上涨概率 · 主' : '上涨概率'}</th>{paired && <th>上涨概率 · 原榜</th>}
        {ranked && <th>量价试排</th>}
        {trial && <th title="按平盘风险和量价校准的上涨概率，不参与主预测">试验上涨概率</th>}
        <th>预计后 25 分钟</th><th className="on-interval-label">80% 区间与实际</th><th>实际后 25 分钟</th>
        <th>原榜预计净收益</th><th>更新后估算</th><th>实际净收益</th>
      </>}
    </tr></thead><tbody>{rows.map((r, i) => <tr key={r.reportId}>
      <th scope="row" title={r.code}><small>{String(i + 1).padStart(2, '0')}</small> {r.name || r.code}</th>
      <td title={r.close == null ? undefined : `09:35 收盘价 ${r.close.toFixed(2)} 元`}>
        {replay ? r.close?.toFixed(2) ?? '—' : r.frozenAt?.slice(11, 19) ?? '—'}</td>
      <td data-change={Math.sign(r.first ?? 0)}>{percent(r.first)}</td>
      {extremes ? <>
        <Probability value={r.cohortProbability} rank={r.directionRank} />
        <Probability value={r.strongProbability != null && r.dropProbability != null ? r.strongProbability + r.dropProbability : undefined}
          rank={r.swingRank} />
        <Probability value={r.strongProbability} rank={r.strongRank} />
        <Probability value={r.dropProbability} />
        <Probability value={r.strongPrior} />
        <td>{r.strongAlert == null ? '—' : r.strongAlert ? '符合' : '未达'}</td>
      </> : <>
        <Probability value={r.probability} rank={r.baseRank} />
        {paired && <Probability value={r.cohortProbability} rank={r.cohortRank} />}
        {ranked && <td>{r.shapeRank != null
          ? <span className="on-opening-rank" aria-label={`量价试排第 ${r.shapeRank} 名`}>#{r.shapeRank}</span>
          : r.shapeScore == null ? '未配对' : '—'}</td>}
        {trial && <Probability value={r.resolutionProbability} />}
        <td data-change={Math.sign(r.expectedMove ?? 0)}>{move(r.expectedMove)}</td>
        <td className="on-interval-label"><Interval row={r} span={span} /></td>
      </>}
      <td data-change={Math.sign(r.actualMove ?? 0)}>
        {r.actualMove != null ? move(r.actualMove) : <small>{statuses[r.status]}</small>}
        {extremes && r.verified === false && <sup title="除权待核">＊</sup>}
      </td>
      {!extremes && <>
        <td data-change={Math.sign(r.expected)}>{percent(r.expected)}</td>
        <td data-change={Math.sign(r.updatedNet ?? 0)}>{percent(r.updatedNet)}</td>
        <td data-change={Math.sign(r.actualNet ?? 0)}>{percent(r.actualNet)}{r.verified === false && <sup title="除权待核">＊</sup>}</td>
      </>}
    </tr>)}</tbody></table>
  </div>;
}

export function OvernightOpeningCheck({ data, cutoff, onCutoffChange }: {
  data: NonNullable<OvernightQuantEvaluation['shadow']>; cutoff: string; onCutoffChange: (value: string) => void;
}) {
  const [source, setSource] = useState<'FORWARD' | 'REPLAY'>();
  const [date, setDate] = useState('');
  const [cost, setCost] = useState<number>();
  const [showExtremes, setShowExtremes] = useState(false);
  const replay = source ? source === 'REPLAY' : !data.openingError && !data.opening?.groups.length && !!data.openingReplay;
  const report = replay ? data.openingReplay : data.opening;
  const groups = report?.groups.filter(g => g.cutoff === cutoff) ?? [];
  const group = groups.find(g => g.costBps === cost) ?? groups[0];
  const day = group?.windows.find(w => w.day === date) ?? group?.windows[0];
  const selection = day?.directionSelection;
  const available = group?.windows.some(w => w.rows.some(r => r.strongProbability != null)) ?? false;
  const extremes = available && showExtremes;
  const error = replay ? data.openingReplayError : data.openingError;
  return <section className="on-selection-check on-opening" aria-label="开盘后预测修正">
    <header>
      <h4>09:35 → 10:00 <span>剩余走势</span></h4>
      <div className="on-order" role="group" aria-label="原尾盘档位">
        {['14:30', '14:45'].map(time => <button type="button" key={time}
          aria-pressed={time === cutoff} onClick={() => onCutoffChange(time)}>{time}</button>)}
      </div>
      <div className="on-order" role="group" aria-label="修正记录来源">
        <button type="button" aria-pressed={!replay} onClick={() => setSource('FORWARD')}>前向冻结</button>
        <button type="button" aria-pressed={replay} onClick={() => setSource('REPLAY')}>历史回放</button>
      </div>
      {groups.length > 1 && <select aria-label="往返成本" value={group.costBps} onChange={e => setCost(Number(e.target.value))}>
        {groups.map(g => <option key={g.costBps} value={g.costBps}>{g.costBps} 基点</option>)}
      </select>}
      <span className="on-origin" data-preview={replay}>{replay ? '事后回放 · 不计前向成绩' : '当时冻结'}
        {report && ` · 截至 ${report.through.slice(0, 16).replace('T', ' ')}`}</span>
    </header>
    {error && <p role="alert">当前来源读取失败，未替换为其他记录。</p>}
    {replay && !data.openingError && data.opening?.skipped[0] && !data.opening.groups.length &&
      <p className="on-check-empty">最近兑现日 {data.opening.skipped[0].day} · {missing[data.opening.skipped[0].reason]}。下方仅展示历史试算。</p>}
    {group && day ? <>
      <div className="on-check-source">
        {available && <div className="on-order" role="group" aria-label="开盘检验目标">
          <button type="button" aria-pressed={!extremes} onClick={() => setShowExtremes(false)}>走势修正</button>
          <button type="button" aria-pressed={extremes} onClick={() => setShowExtremes(true)}>强涨检验</button>
        </div>}
        <b>{group.windows[group.windows.length - 1].day} — {group.windows[0].day}</b>
        <span>兑现日 · 往返 {group.costBps} 基点 · 同股首次十点结算</span>
        <span>{replay ? '使用存档分钟线，无法确认当时到达时间' : '首根五分钟线结束后取价，09:40 前逐股冻结'}</span>
      </div>
      {extremes ? <OvernightOpeningExtremes stats={group.extremes} /> : <Measures group={group} />}
      <div className="on-opening-days">
        <div className="on-order" role="group" aria-label="兑现日">
          {group.windows.map(w => <button type="button" key={w.day} aria-pressed={w.day === day.day}
            onClick={() => setDate(w.day)}>{w.day.slice(5)}</button>)}
        </div>
        <span>{day.signalDate} {cutoff} · {families[day.family]} → {day.day} 十点</span>
        {extremes ? <b>当日双向概率覆盖 {day.rows.filter(r => r.strongProbability != null).length} / {day.candidates}</b>
          : <b title={selection ? `择模依据为此前 ${selection.days} 个有效前向日，共 ${selection.samples} 只次` : undefined}>
            主预测 · {directionNames[selection?.field ?? 'baseProbability']} · {day.samples
              ? `按交易结算命中 ${day.correct} / ${day.samples}`
              : `首根取价 ${day.quotes} / ${day.candidates}`}
          </b>}
      </div>
      {!extremes && !replay && report?.origin === 'FORWARD' && day.priceCheck &&
        <OvernightOpeningPrices rows={day.rows} check={day.priceCheck} />}
      {!extremes && !replay && report?.origin === 'FORWARD' && day.rankingClosed &&
        <OvernightOpeningRotation key={`${group.costBps}-${day.day}`} date={day.day} formatMove={move}
          rotation={report.activityQuotaByStock?.find(item => item.costBps === group.costBps)} />}
      {!extremes && !replay && report?.origin === 'FORWARD' && day.rankingClosed &&
        <OvernightOpeningLocation key={`location-${group.costBps}-${day.day}`} date={day.day} formatMove={move}
          study={report.openingLocationByStock?.find(item => item.costBps === group.costBps)} />}
      {!extremes && <OvernightOpeningFlatHistory key={`${report?.origin}-${cutoff}-${group.costBps}-${day.day}`}
        rows={day.rows} quota={day.flatHistoryQuota} formatMove={move} />}
      {!extremes && day.levelOnly && <p className="on-check-empty">当天主预测校准后，所有股票的上涨概率相同，主预测不排前 25%。</p>}
      <StockRows rows={day.rows} replay={replay} extremes={extremes} />
      {extremes ? <p className="on-check-empty">蓝色序号为各列前 25% 名次。上涨概率来自原榜方向试验，历史强涨率取此前 20 个有效原榜日。训练与校准截至 {day.trainingThrough}。＊除权待核。</p>
        : <p className="on-check-empty">蓝带为剩余涨跌幅区间，中央线为零，圆点为实际值，越界标橙。更新后净收益仅在结算后用同一入场价折算。
        ＊除权待核。训练与校准截至 {day.trainingThrough}，原榜顺序保持不变。
        {day.rows.some(r => r.shapeRank != null) && '量价试排按首根上下影线、相对昨日成交额和近十日同段走势排序，仅供验证，不改变主预测。'}
        {day.rows.some(r => r.resolutionProbability != null) && '试验上涨概率结合基础版、平盘风险与此前量价表现，单独核验。'}
        {group.direction && '蓝色序号标出各自概率前 25%。主预测在取价前选定，选中原榜方向时两列相同。'}</p>}
    </> : !error && <p className="on-check-empty">{cutoff} 暂无{replay ? '回放' : '按时冻结的修正'}记录。缺行情不补位，未到期不评分。</p>}
    {!!report?.skipped.length && <p className="on-check-empty">
      {report.skipped.map(s => `${s.day.slice(5)} ${missing[s.reason]}`).join(' · ')}</p>}
  </section>;
}
