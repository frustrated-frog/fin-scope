import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { MORNING_POOL_VERSION, poolProbability } from './OvernightMorningPool';
import type { OvernightAutomationJob } from './overnightTypes';
import type { SelectionBoard, SelectionRow } from './overnightTailSelectionTypes';
import './OvernightSelection.css';

const probability = (value: number) => `${(value * 100).toFixed(1)}%`;
const morningDecision = (value: number) => value > .5 ? '判涨' : '判未涨';
const names = { JOINT: '联合分时', DAILY_MINUTE: '日线＋分钟', LOCAL: '个股分时' };
const clock = (stamp: string) => stamp.slice(0, 16).replace('T', ' ');

function legEstimate(board: SelectionBoard, row: SelectionRow) {
  return board.calibration?.rows.find(r => r.reportId === row.reportId && r.code === row.code);
}

function morningEstimate(board: SelectionBoard, row: SelectionRow) {
  return board.morning?.rows.find(r => r.reportId === row.reportId && r.code === row.code);
}

function RangeBar({ row }: { row: SelectionRow }) {
  const middle = Math.max(0, 1 - row.profit - row.loss);
  return <span className="on-range" role="img"
    aria-label={`盈利 ${probability(row.profit)}，持平或亏损不足 2% ${probability(middle)}，亏损至少 2% ${probability(row.loss)}`}>
    <i style={{ width: probability(row.profit) }} /><i style={{ width: probability(middle) }} />
    <i style={{ width: probability(row.loss) }} />
  </span>;
}

function RankPair({ original, joint, observing }: { original?: number; joint: number; observing: boolean }) {
  return <span className="on-rank-pair" aria-label={`分时${original ?? '未覆盖'}，联合第 ${joint} 名`}>
    <b data-current={!observing}>{original ?? '—'}</b><span aria-hidden="true">→</span>
    <b data-current={observing}>{joint}</b>
  </span>;
}

export function SelectionTable({ job, board, onSelect }: {
  job: OvernightAutomationJob; board: SelectionBoard; onSelect: (code: string) => void;
}) {
  const [observing, setObserving] = useState(false);
  const [leaders, setLeaders] = useState(false);
  const [all, setAll] = useState(false);
  const { rows, target, costBps, days } = board.forecast;
  const base = job.sourceStudy?.targets[target];
  const byReport = new Map((job.results ?? []).map(r => [r.reportId, r]));
  const stocks = new Map((job.candidates ?? []).map(r => [r.instrumentCode, r.instrumentName]));
  const reference = base?.base ?? [];
  const original = new Map(reference.map((r, index) => [r.reportId, {
    ...r, index, rank: reference.findIndex(other => other.expected === r.expected) + 1,
  }]));
  const items = rows.map(row => {
    const ref = original.get(row.reportId);
    const previous = ref?.code === row.code ? ref : undefined;
    const result = byReport.get(row.reportId);
    const direction = result?.instrumentCode === row.code ? result.direction : undefined;
    return { row, previous, direction, estimate: legEstimate(board, row), morning: morningEstimate(board, row) };
  });
  const covered = items.filter(item => item.previous).length;
  const jointFirst = observing || !covered;
  const ordered = jointFirst ? items : [...items].sort((a, b) =>
    (a.previous?.index ?? items.length) - (b.previous?.index ?? items.length));
  const inTop = ordered.filter(({ previous, row }) => (previous?.rank ?? Infinity) <= 3 || row.rank <= 3);
  const overlap = inTop.filter(({ previous, row }) => (previous?.rank ?? Infinity) <= 3 && row.rank <= 3).length;
  const tied = (rows.length > 3 && rows[2].rank === rows[3].rank)
    || (reference.length > 3 && reference[2].expected === reference[3].expected);
  const visible = leaders ? inTop : all ? ordered : ordered.slice(0, 6);
  const excluded = (job.results ?? []).filter(result => !rows.some(r => r.reportId === result.reportId && r.code === result.instrumentCode));
  const positive = rows.filter(r => r.expected > 0).length;
  const priors = rows.filter(r => r.priorOnly).length;
  const replay = board.origin === 'REPLAY';
  const showDirection = priors < rows.length;
  return <section className="on-selection" aria-label="次日十点候选主榜">
    <header>
      <h4>次日 {target} <span>扣费预测</span></h4>
      <div className="on-order" role="group" aria-label="主榜显示顺序">
        <button type="button" disabled={!covered} aria-pressed={!jointFirst}
          onClick={() => setObserving(false)}>分时顺序 · {covered}</button>
        <button type="button" aria-pressed={jointFirst}
          onClick={() => setObserving(true)}>联合顺序 · {rows.length}</button>
      </div>
      <button type="button" className="on-difference" aria-pressed={leaders}
        onClick={() => setLeaders(value => !value)}>只看两榜前三{tied ? '（含并列）' : covered >= 3 ? ` · 重合 ${overlap} 只` : ''}</button>
      <span className="on-origin" data-preview={replay}>{replay ? '联合估计为历史试算' : '两组预测当时冻结'} · {clock(board.computedAt)}</span>
    </header>
    <div className="on-selection-summary">
      <strong data-warning={!positive}>联合扣费期望为正 {positive} / {rows.length} 只</strong>
      <span>往返成本 {costBps} 基点</span>
      <span>{base?.family ? names[base.family] : '分时模型'}覆盖 {covered} 只</span>
      {priors > 0 && <span>{priors} 只仅有收盘历史比例</span>}
      <span>联合训练 {days} 日</span>
      {board.calibration && <span>分段校准仅供对照 · 训练 {board.calibration.days} 日</span>}
      {board.morning && <span>早盘半小时 · 80% 预测区间
        {board.morning.calibrationThrough && ` · 有效校准至 ${board.morning.calibrationThrough}`} · 仅供对照</span>}
    </div>
    <div className="on-selection-scroll">
      <table aria-label="分时与联合候选对照"><thead><tr>
        <th scope="col">股票</th><th scope="col">分时 → 联合</th>
        <th scope="col">分时净收益</th><th scope="col">联合净收益</th>
        {board.calibration && <th scope="col">分段校准</th>}
        {board.morning && <th scope="col">开盘至 10:00 · 上涨概率</th>}
        <th scope="col">盈利概率</th><th scope="col" className="on-range-cell">联合收益分布</th>
        <th scope="col">亏损 ≥ 2% 概率</th>{showDirection && <th scope="col">收盘上涨概率</th>}
      </tr></thead>
      <tbody>{visible.map(({ row, previous, direction, estimate, morning }) => {
        const current = jointFirst ? row.rank : previous?.rank;
        return <tr key={row.reportId} data-leader={current != null && current <= 3}>
          <th scope="row"><button type="button" onClick={() => onSelect(row.code)}>{stocks.get(row.code) || row.code}</button>
            <small>{row.code}</small></th>
          <td title={`回归收益第 ${row.returnRank} 名，条件盈利概率第 ${row.profitRank} 名`}><RankPair original={previous?.rank} joint={row.rank} observing={jointFirst} /></td>
          <td data-change={Math.sign(previous?.expected ?? 0)}>{previous ? percent(previous.expected) : <small>未覆盖</small>}</td>
          <td data-change={Math.sign(row.expected)}>{percent(row.expected)}</td>
          {board.calibration && <td data-change={Math.sign(estimate?.expected ?? 0)}
            title={estimate && `开盘扣费 ${percent(estimate.opening)}，至十点增量 ${percent(estimate.increment)}`}>
            {estimate ? percent(estimate.expected) : <small>未匹配</small>}</td>}
          {board.morning && <td className="on-morning-cell" title={morning && `半小时增量中位数 ${percent(morning.median)}`}>
            {morning ? <>{morningDecision(morning.probability)} · {poolProbability(morning.probability)}
              <small>{percent(morning.p10)} 至 {percent(morning.p90)}</small></> : <small>无匹配预测</small>}
          </td>}
          <td>{probability(row.profit)}</td><td className="on-range-cell"><RangeBar row={row} /></td><td>{probability(row.loss)}</td>
          {showDirection && <td>{row.priorOnly ? <small>仅历史比例</small> : direction?.upProbability != null
            ? probability(direction.upProbability) : <small>无方向预测</small>}</td>}
        </tr>;
      })}</tbody></table>
    </div>
    <footer>
      {!leaders && items.length > 6 && <button type="button" aria-expanded={all}
        onClick={() => setAll(value => !value)}>{all ? '收起' : `查看全部 ${rows.length} 只`}</button>}
      <span className="on-distribution-key"><i />盈利<i />持平或亏损不足 2%<i />亏损至少 2%</span>
      <details><summary>排序依据{excluded.length ? ` · ${excluded.length} 只未入榜` : ''}</summary>
        <p>{covered ? '分时净收益相同保留并列和原显示顺序。' : '分时估计暂不可用，本窗只显示联合顺序。'}联合顺序以回归净收益名次计两份、条件盈利概率名次计一份，同分优先盈利概率，两项相同保留并列。缺少分时估计的股票列在分时榜末尾。</p>
        <p>表中的联合估计综合条件分布和历史收益分布。收盘上涨相对决策价判断，和次日 10:00 的扣费盈利分开。历史比例不参与个股方向排名。</p>
        {board.calibration && <p>分段校准将开盘扣费收益与开盘到 10:00 的增量相加，两段都以入场价为分母。联合分时有 {board.calibration.sourceDays.JOINT} 日可用，日线＋分钟有 {board.calibration.sourceDays.DAILY_MINUTE} 日可用。校准值不影响当前顺序。</p>}
        {board.morning && <p>早盘半小时单独训练 {board.morning.trainingDays} 日，校准 {board.morning.calibrationDays} 日。
          {board.morning.trainingThrough && `训练样本截至 ${board.morning.trainingThrough}。`}
          {board.morning.labelsThrough && `训练包标签截至 ${board.morning.labelsThrough.slice(0, 10)}。`}
          {board.morning.calibrationThrough && `实际用于校准的最后一个结果日为 ${board.morning.calibrationThrough}。`}
          原始上涨概率超过 50% 才判涨。次日十点价高于开盘价算上涨，平盘算未涨。
          区间估计两者之差占尾盘入场价的比例，实际覆盖率见预测表现。区间上下界不代表盘中高低点。</p>}
        <p>每窗至少 6 只，训练至少 8 日。此次共 {board.forecast.samples} 条记录，最新结算于 {clock(board.forecast.through)}。
          {replay && '联合结果事后计算，不计入前向成绩。'}</p>
        {excluded.map(r => <p key={r.instrumentCode}>{stocks.get(r.instrumentCode) ?? r.instrumentCode} · {r.reason ?? '没有完整的按时预测'}</p>)}
      </details>
    </footer>
  </section>;
}

export function SelectionReading({ board, code, reportId }: { board: SelectionBoard; code: string; reportId?: string }) {
  const row = board.forecast.rows.find(r => r.code === code && r.reportId === reportId);
  if (!row) {
    return null;
  }
  const estimate = legEstimate(board, row);
  const morning = morningEstimate(board, row);
  const pool = board.morningPool;
  const trial = board.origin === 'FORWARD' && morning && pool?.version === MORNING_POOL_VERSION
    && pool.asOf === board.forecast.asOf && pool.morningId && pool.morningId === board.morning?.fingerprint
    ? pool.rows.find(r => r.code === code && r.reportId === reportId) : undefined;
  return <div className="on-selection-reading">
    <b>次日 10:00 · 联合第 {row.rank} 名 · {board.origin === 'REPLAY' ? '历史试算' : '当时冻结'}</b>
    <p>排序用回归净收益 {percent(row.returnSignal)}（第 {row.returnRank} 名，计两份）和条件盈利概率 {probability(row.profitSignal)}（第 {row.profitRank} 名，计一份）。</p>
    <p>合并两组收益分布后，扣费期望 {percent(row.expected)}，盈利概率 {probability(row.profit)}，亏损至少 2% 的概率 {probability(row.loss)}。</p>
    {estimate && <p>分段校准对照 · 开盘扣费 {percent(estimate.opening)}，至 10:00 增量 {percent(estimate.increment)}，合计 {percent(estimate.expected)}。</p>}
    {morning && <p>早盘半小时对照 · 次日 10:00 高于开盘价的概率 {poolProbability(morning.probability)}，{morningDecision(morning.probability)}。
      增量中位数 {percent(morning.median)}，80% 预测区间 {percent(morning.p10)} 至 {percent(morning.p90)}。增量以尾盘入场价为分母，不参与排序。</p>}
    {trial && <p>尾盘冻结的同档收缩试验 · 上涨概率 {poolProbability(trial.probability)}，
      {morningDecision(trial.probability)}。只跟踪方向，原预测区间与顺序不变。</p>}
  </div>;
}
