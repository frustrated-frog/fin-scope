import { useState } from 'react';
import { percent } from './OvernightHorizons';
import { MORNING_POOL_VERSION, MorningPoolChanges, MorningPoolCheck } from './OvernightMorningPool';
import { MorningPriceDay } from './OvernightMorningPrices';
import { MorningRankDay } from './OvernightMorningRank';
import { MorningMarketDay, MorningMarketSummary } from './OvernightMorningMarket';
import { OvernightRankBenchmark } from './OvernightRankBenchmark';
import type { MorningPoolReview, SelectionDay, SelectionGroup } from './overnightTailSelectionTypes';
import type { OvernightQuantEvaluation } from './overnightTypes';
import './OvernightSelection.css';

type Segment = SelectionGroup['segment'];
type Average = SelectionGroup['top']['includingTies'];
const periods: Array<[Segment, string]> = [
  ['FORWARD', '前向冻结'], ['HOLDOUT', '留出周'], ['DEVELOPMENT', '开发段'], ['LATER_REPLAY', '后续回放'],
];
const reasonNames: Record<string, string> = {
  ENTRY_NOT_EXECUTABLE: '入场不可执行', EXIT_UNVERIFIED: '退出无法核验', ENTRY_DATA_MISSING: '缺入场行情',
  EXIT_DATA_MISSING: '缺退出行情', NOT_OBSERVED: '未收到结算', NOT_DUE: '未到期', EX_DATE: '除权日',
  NO_CALENDAR: '交易日历缺失',
};
function missingLabel(day: SelectionDay) {
  const reasons = (day.missing ?? []).map(code => day.issues?.[code]).filter(r => r != null);
  const distinct = new Set(reasons);
  if (distinct.size === 1) {
    return reasonNames[reasons[0]] ?? '结算不可用';
  }
  return distinct.size ? '结算不完整' : '等待完整结算';
}
const familyNames = { JOINT: '联合分时', DAILY_MINUTE: '日线＋分钟', LOCAL: '个股分时' };
const ratio = (value?: number) => value == null ? '—' : `${(value * 100).toFixed(1)}%`;
const points = (value?: number | null) => value == null ? '—' : `${value > 0 ? '+' : ''}${(100 * value).toFixed(2)}`;
const dateTime = (stamp: string) => stamp.slice(0, 16).replace('T', ' ');

function PickRates({ group, verified = false }: { group: SelectionGroup; verified?: boolean }) {
  const top = verified ? group.actionReview?.top : group.top;
  if (!top) {
    return null;
  }
  const { original, selected } = top;
  return <section className="on-check-block">
    <h5>同股前三 <span>{verified ? `通过核验 ${top.paired} / ${group.top.paired} 日`
      : `完整配对 ${top.paired} / ${group.top.windows} 日`}</span></h5>
    {original && selected ? <>
      <table aria-label={verified ? '除权核验后的前三表现' : '前三表现'}><thead><tr><th>扣费后</th><th>分时</th><th>联合</th><th>差值 / 百分点</th></tr></thead>
        <tbody>{([['profit', '盈利比例'], ['net', '日均净收益'], ['loss', '亏损 ≥ 2% 占比']] as const).map(([key, label]) => {
          const change = selected[key] - original[key];
          const format = key === 'net' ? percent : ratio;
          return <tr key={key}><th scope="row">{label}</th><td>{format(original[key])}</td><td>{format(selected[key])}</td>
            <td data-change={Math.sign(change)}>{points(change)}</td></tr>;
        })}</tbody></table>
      <p>联合净收益领先 {top.net?.wins} 日，持平 {top.net?.ties} 日。
        {top.net?.withoutBest == null ? '至少 2 个配对日才能剔除最佳日。'
          : `去掉改善最大的一天，收益差为 ${points(top.net.withoutBest)} 个百分点。`}</p>
    </> : <p>{verified ? '尚无两榜前三都通过除权核验的配对日。'
      : '尚无完整配对。两榜前三都结算且入选边界没有并列时，才计入当日结果。'}</p>}
    {verified ? !!top.paired && <p>核验通过的信号日 · {group.actionReview?.dates.join('、')}</p>
      : <p>缺结算 {group.top.pending} 日 · 边界并列 {group.top.tied} 日 · 候选不足 {group.top.short} 日（最低 6 只）
          {!!group.top.unverified && ` · 分时榜无法核验 ${group.top.unverified} 日`}</p>}
  </section>;
}

function ErrorTable({ scores, verified = false }: { scores: SelectionGroup['scores']; verified?: boolean }) {
  const available = scores.distribution && scores.selected;
  return <section className="on-check-block">
    <h5>个股预测误差 <span>{verified ? `通过核验 ${scores.samples} 只次`
      : `已结算 ${scores.samples} / ${scores.predictions} 只次`}</span></h5>
    {available ? <>
      <table aria-label={verified ? '除权核验后的逐股预测误差' : '逐股预测误差'}><thead><tr><th>方法</th><th>盈利 Brier</th><th>亏损 Brier</th><th>收益绝对误差</th></tr></thead>
        <tbody>{([['control', '历史频率'], ['distribution', '原分布'], ['selected', '联合估计']] as const).map(([key, label]) => {
          const entry = scores[key];
          if (!entry) {
            return null;
          }
          return <tr key={key}><th scope="row">{label}</th><td>{entry.profitBrier.toFixed(4)}</td>
            <td>{entry.lossBrier.toFixed(4)}</td><td>{(entry.mae * 100).toFixed(3)} 个百分点</td></tr>;
        })}</tbody></table>
      <p>误差越小越好。Brier 衡量概率与实际结果的偏差，亏损按至少 2% 统计。</p>
      <p>{scores.days} 日等权 · 联合预测盈利 {ratio(scores.selected?.predicted)}，实际盈利 {ratio(scores.actual)}</p>
    </> : <p>{verified ? '尚无通过除权核验的结算。' : '当前窗口尚无次日 10:00 的有效结算。个股误差按每个交易日等权统计。'}</p>}
    {scores.missing && !!Object.keys(scores.missing).length &&
      <p>{Object.entries(scores.missing).map(([reason, count]) => `${reasonNames[reason] ?? '结算不可用'} ${count} 只次`).join(' · ')}</p>}
  </section>;
}

const errorPoints = (value?: number) => value == null ? '—' : (value * 100).toFixed(3);

function MorningCheck({ group, pool }: { group: SelectionGroup; pool?: MorningPoolReview }) {
  const view = group.calibration?.morning;
  if (!view) {
    return null;
  }
  return <details className="on-check-more on-check-actions">
    <summary>开盘至 10:00 · 半小时走势
      {view.samples ? <span>方向命中 {view.correct} / {view.samples} · 区间覆盖 {ratio(view.coverage)}</span>
        : <span>暂无有效配对</span>}</summary>
    <p>{group.segment === 'FORWARD' ? '尾盘冻结' : '历史试算，仅供诊断'} · 覆盖 {view.covered} / {view.windows} 个校准窗口，
      取得预测 {view.forecasts} / {view.candidates} 只次，缺同价两段结算 {view.missing} 只次，除权未核验 {view.unchecked} 只次。
      {!!view.errors && `另有 ${view.errors} 个窗口未通过预测核验。`}</p>
    {pool && <MorningPoolCheck pool={pool} cutoff={group.cutoff} />}
    <MorningMarketSummary market={pool?.marketShift} />
    {view.samples > 0 && <>
      <p>上涨指十点价高于开盘价，预测概率超过 50% 计为看涨。半小时增量以尾盘入场价为分母。
        {view.days} 个交易日等权计算误差与区间指标，方向命中逐股计数。独立对照不影响排序。</p>
      <div className="on-check-grid">
        <section className="on-check-block">
          <h5>方向与幅度<span>看涨 {view.called} · 实际上涨 {view.up} 只次</span></h5>
          <table aria-label="半小时方向与幅度"><thead><tr>
            <th>同股对照</th><th>分段校准</th><th>半小时模型</th>
          </tr></thead><tbody>
            <tr><th scope="row">方向命中 / 只次</th><td>{view.oldCorrect}</td><td>{view.correct}</td></tr>
            <tr><th scope="row">增量误差 / 百分点</th><td>{errorPoints(view.oldMae)}</td><td>{errorPoints(view.mae)}</td></tr>
            <tr><th scope="row">含开盘段误差 / 百分点</th><td>{errorPoints(view.oldTotalMae)}</td><td>{errorPoints(view.totalMae)}</td></tr>
          </tbody></table>
          <p>按开盘后价格不变估算，增量平均绝对误差为 {errorPoints(view.flatMae)} 个百分点。
            {view.gainWithoutBest != null && `去掉改善最大的一天后，原增量误差减新误差为 ${points(view.gainWithoutBest)} 个百分点。`}</p>
        </section>
        <section className="on-check-block">
          <h5>概率与区间<span>目标覆盖 80% · 实际 {ratio(view.coverage)}</span></h5>
          <table aria-label="半小时概率与区间"><thead><tr>
            <th>越低越好</th><th>历史基准</th><th>半小时模型</th>
          </tr></thead><tbody>
            <tr><th scope="row">概率误差 Brier</th><td>{view.baseBrier?.toFixed(4)}</td><td>{view.brier?.toFixed(4)}</td></tr>
            <tr><th scope="row">区间评分 / 百分点</th><td>{errorPoints(view.controlScore)}</td><td>{errorPoints(view.intervalScore)}</td></tr>
          </tbody></table>
          <p>概率基准取训练期上涨比例，固定猜 50% 的误差为 0.2500。区间基准对全部股票使用校准期统一范围。</p>
          <p>模型区间平均宽度 {errorPoints(view.width)} 个百分点。区间评分为宽度加 10 倍超出区间的距离。</p>
        </section>
      </div>
    </>}
  </details>;
}

function CalibrationCheck({ group }: { group: SelectionGroup }) {
  const view = group.calibration;
  if (!view) {
    return null;
  }
  const { top } = view;
  return <details className="on-check-more">
    <summary>分段校准对照 · {view.samples} 只次
      {view.samples > 0 && <span> · 同股绝对误差 {errorPoints(view.original)} → {errorPoints(view.expected)} 个百分点</span>}
      {!!view.errors && <span> · {view.errors} 个窗口无法核验</span>}</summary>
    {view.samples ? <>
      <table aria-label="同股分段校准误差"><thead><tr>
        <th>平均绝对误差 / 百分点</th><th>历史均值</th><th>联合估计</th><th>原分时</th><th>分段校准</th>
      </tr></thead><tbody><tr>
        <th scope="row">次日 10:00 · {view.days} 日等权</th>
        <td>{errorPoints(view.control)}</td><td>{errorPoints(view.joint)}</td><td>{errorPoints(view.original)}</td><td>{errorPoints(view.expected)}</td>
      </tr></tbody></table>
      <p>{view.legSamples > 0
        ? `两段入场价一致 ${view.legSamples} 只次，开盘误差 ${errorPoints(view.opening)}、开盘至十点增量误差 ${errorPoints(view.increment)} 个百分点。`
        : '没有可核对同一入场价的两段结算。'} 两段都以入场价为分母，往返成本只扣一次。</p>
    </> : <p>暂无同时具备原分时估计、校准预测与有效结算的个股。</p>}
    {top.original && top.selected && <p>同池前三配对 {top.paired} 日 · 原分时 → 校准试排，盈利比例 {ratio(top.original.profit)} → {ratio(top.selected.profit)}，
      平均净收益 {percent(top.original.net)} → {percent(top.selected.net)}，亏损至少 2% 的占比 {ratio(top.original.loss)} → {ratio(top.selected.loss)}。
      {top.net?.withoutBest != null && `去掉改善最大的一天后，净收益差 ${points(top.net.withoutBest)} 个百分点。`}</p>}
    <p>未改动原榜。缺结算 {top.pending} 日，边界并列 {top.tied} 日，候选不足 {top.short} 日，不补位。
      {group.segment !== 'FORWARD' && '事后回放仅用于诊断。'}</p>
  </details>;
}

function ActionCheck({ group }: { group: SelectionGroup }) {
  const review = group.actionReview;
  if (!review || !group.scores.samples) {
    return null;
  }
  const coverage = `除权核验 · 个股 ${review.scores.samples} / ${group.scores.samples} 只次`;
  if (review.scores.samples === group.scores.samples) {
    return <p className="on-check-complete">{coverage}，已结算样本全部通过。</p>;
  }
  return <details className="on-check-more on-check-actions">
    <summary>{coverage}{!!group.top.paired && ` · 两榜前三 ${review.top.paired} / ${group.top.paired} 日`}
      <span>上表含未核验的价格收益</span></summary>
    <p>下表仅保留已核验退出日无除权的个股。两榜前三有一只未通过就剔除该日配对，不补位。核验覆盖可能集中在部分日期。</p>
    <div className="on-check-grid"><PickRates group={group} verified /><ErrorTable scores={review.scores} verified /></div>
  </details>;
}

function RevisedReturns({ day }: { day: SelectionDay }) {
  const revisions = Object.entries(day.revisions ?? {});
  if (!revisions.length) {
    return null;
  }
  const net = (value: number) => `${value > 0 ? '+' : ''}${(value * 100).toFixed(3)}%`;
  return <details className="on-check-revisions">
    <summary>当日结算变化 · {revisions.length} 只</summary>
    <table aria-label="当日首次与末次结算"><thead><tr><th>股票</th><th>首次净收益</th><th>末次净收益</th></tr></thead>
      <tbody>{revisions.map(([code, entry]) =>
        <tr key={code}><th scope="row" title={code}>{day.picks?.find(p => p.code === code)?.name || code}</th>
          <td data-change={Math.sign(entry.first)}>{net(entry.first)}<small>{dateTime(entry.firstAt).slice(5)}</small></td>
          <td data-change={Math.sign(entry.latest ?? 0)}>{entry.latest == null ? '缺结算' : net(entry.latest)}
            <small>{dateTime(entry.latestAt).slice(5)}</small></td></tr>)}</tbody>
    </table>
    <p>列出当日全部候选中结算发生变化的股票。主表和贡献仍用首次有效结算。</p>
  </details>;
}

function Picks({ day, pool }: { day: SelectionDay; pool?: MorningPoolReview }) {
  const labels = { PAIRED: '计入配对', SHORT: '共同候选不足', OPEN: missingLabel(day),
    TIED: '边界并列，单列观察', UNVERIFIED: '分时榜无法核验' };
  const { lists } = day;
  const miss = day.calibration?.miss;
  const morning = day.calibration?.morning;
  const calibrated = day.calibration?.status === 'PAIRED' ? day.calibration.metrics : undefined;
  return <aside className="on-check-picks">
    <h5>{day.day} <span>{labels[day.status]}</span></h5>
    {day.status === 'UNVERIFIED' ? <p>分时榜与原预测不一致，保留联合预测误差，跳过当日排名对照与模拟。</p>
      : <p>{day.family ? familyNames[day.family] : '无原分时估计'} · 共同候选 {day.shared} / {day.size} 只</p>}
    {lists && day.picks?.length ? <table aria-label="个股对收益差的贡献">
      <thead><tr><th>股票</th><th>入选</th><th>净收益</th><th>贡献 / 百分点</th></tr></thead>
      <tbody>{day.picks.map(stock => {
        const inBoth = lists.selected[stock.code] != null && lists.original[stock.code] != null;
        return <tr key={stock.code}>
          <th title={stock.code}>{stock.name || stock.code}{day.uncheckedActions?.includes(stock.code) && <sup>＊</sup>}</th>
          <td>{inBoth ? '两榜' : lists.selected[stock.code] == null ? '分时' : '联合'}</td>
          <td data-change={Math.sign(stock.net ?? 0)}>{percent(stock.net)}</td>
          <td data-change={Math.sign(stock.difference ?? 0)}>{points(stock.difference)}</td>
        </tr>;
      })}</tbody>
    </table> : lists && (['original', 'selected'] as const).map(arm => {
      const other = lists[arm === 'original' ? 'selected' : 'original'];
      return <div key={arm}><b>{arm === 'original' ? '分时' : '联合'}</b>
        {Object.keys(lists[arm]).map(code => <span data-different={other[code] == null} key={code}>{code}</span>)}</div>;
    })}
    {!!day.uncheckedActions?.length && <p>当日 {day.uncheckedActions.length} 只已结算股票缺少除权核验。
      {day.picks?.some(stock => day.uncheckedActions?.includes(stock.code)) && '表中以＊标出。'}</p>}
    {day.picks && day.status === 'PAIRED' && <p>贡献按联合减分时的权重差乘以个股净收益计算。</p>}
    {calibrated && <p>当日同池前三 · 分时 {percent(calibrated.original.net)}，校准试排 {percent(calibrated.selected.net)}。</p>}
    {morning && <p>当日早盘半小时 · {morning.samples
      ? `方向命中 ${morning.correct} / ${morning.samples}，增量误差 ${errorPoints(morning.mae)} 个百分点，区间覆盖 ${ratio(morning.coverage)}。`
      : '暂无有效配对。'}</p>}
    {miss && <p>分时前三外已结算盈利最高的股票为 {miss.name || miss.code}（第 {miss.originalRank} 名），
      预计 {percent(miss.original)}，校准 {percent(miss.expected)}，实际 <b data-change="1">{percent(miss.actual)}</b>。
      {miss.inCalibrated ? '进入校准试排前三（含并列）。' : '未进校准试排前三。'}</p>}
    <MorningPoolChanges key={day.day} record={pool?.history.find(d => d.day === day.day)} />
    <MorningPriceDay key={`prices-${day.day}`} check={pool?.priceCheck} day={day.day} />
    <MorningRankDay key={`rank-${day.day}`} rank={pool?.pairwise} day={day.day} />
    <MorningMarketDay key={`market-${day.day}`} market={pool?.marketShift} day={day.day} />
    <RevisedReturns day={day} />
    {day.issues && !!Object.keys(day.issues).length
      ? <p>{Object.entries(reasonNames).map(([key, reason]) => {
          const codes = Object.entries(day.issues ?? {}).filter(([, value]) => value === key).map(([code]) => code);
          if (!codes.length) {
            return null;
          }
          return <span key={key}>{reason} · {codes.length <= 3 ? codes.join('、') : `${codes.length} 只`}　</span>;
        })}</p>
      : !!day.missing?.length && <p>缺少可用结算 · {day.missing.join('、')}</p>}
  </aside>;
}

function DayReview({ days, pool }: { days: SelectionDay[]; pool?: MorningPoolReview }) {
  const [date, setDate] = useState('');
  const recent = [...days].reverse();
  const selected = days.find(d => d.day === date) ?? recent.find(d => d.status === 'PAIRED') ?? recent[0];
  const rows = recent.map(day => {
    const metrics = day.status === 'PAIRED' ? day.metrics : undefined;
    return { day, metrics, gap: metrics ? metrics.selected.net - metrics.original.net : null };
  });
  const scale = Math.max(0.00001, ...rows.map(({ gap }) => Math.abs(gap ?? 0)));
  return <section className="on-check-days">
    <div className="on-check-scroll">
      <table aria-label="逐日入选与收益差"><thead><tr>
        <th>信号日</th><th>分时净收益</th><th>联合净收益</th><th>收益差 / 百分点</th><th>盈利只数</th>
      </tr></thead><tbody>{rows.map(({ day, metrics, gap }) =>
        <tr data-current={selected?.day === day.day} key={day.day}>
          <th scope="row"><button type="button" aria-pressed={selected?.day === day.day}
            onClick={() => setDate(day.day)}>{day.day.slice(5)}</button></th>
          {metrics && gap != null ? <>
            <td data-change={Math.sign(metrics.original.net)}>{percent(metrics.original.net)}</td>
            <td data-change={Math.sign(metrics.selected.net)}>{percent(metrics.selected.net)}</td>
            <td><span className="on-gap" data-change={Math.sign(gap)}>
              <i aria-hidden="true"><b style={{ width: `${Math.abs(gap) / scale * 50}%` }} /></i>{points(gap)}</span></td>
            <td>{Math.round(metrics.original.profit * 3)} → {Math.round(metrics.selected.profit * 3)}</td>
          </> : <td colSpan={4}>{day.status === 'TIED' ? '边界并列' : day.status === 'SHORT' ? '共同候选不足'
            : day.status === 'UNVERIFIED' ? '分时榜无法核验' : missingLabel(day)}</td>}
        </tr>)}</tbody></table>
    </div>
    {selected && <Picks day={selected} pool={pool} />}
  </section>;
}

function Sensitivity({ group }: { group: SelectionGroup }) {
  const tests: Array<[string, Average]> = [
    ['前三含并列', group.top.includingTies], ['完整榜前三', group.displayed],
    ...group.other.map((g): [string, Average] => [`同股前 ${g.k} 名`, g]),
  ];
  const review = group.revisionReview;
  if (review && (review.changed || review.unavailable)) {
    tests.push(['同日前三 · 首次结算', review.first], ['同日前三 · 末次结算', review.latest]);
  }
  return <details className="on-check-more"><summary>覆盖与并列的影响
    {review && !!group.scores.samples && <span> · 结算修订 {review.changed} / {group.scores.samples} 只次
      {!!review.unavailable && ` · 末次缺失 ${review.unavailable} 只次`}</span>}</summary>
    <table aria-label="不同入选范围对照"><thead><tr><th>范围</th><th>完整日</th><th>盈利比例 · 分时 → 联合</th>
      <th>日均净收益 · 分时 → 联合</th><th>去最佳日差 / 百分点</th></tr></thead>
      <tbody>{tests.map(([label, test]) => <tr key={label}><th>{label}</th><td>{test.paired}</td>
        <td>{ratio(test.original?.profit)} → {ratio(test.selected?.profit)}</td>
        <td>{percent(test.original?.net)} → {percent(test.selected?.net)}</td>
        <td>{points(test.net?.withoutBest)}</td></tr>)}</tbody></table>
    {review && !!group.scores.samples && <p>首次有效结算与截止前末次记录相比，前三涉及 {review.changedPicks} 只次修订。
      全部候选中，盈利判断改变 {review.profitFlips} 只次，亏损至少 2% 的判断改变 {review.lossFlips} 只次，
      净收益最大变化 {(review.maxChange * 100).toFixed(3)} 个百分点。
      {!!review.unavailable && '末次缺结算的入选股所在日期不参与首末对照。'}可选中信号日查看修订明细。</p>}
    <p>同股比较只保留两榜都覆盖的候选。完整榜保留各自范围。含并列时，剩余额度由同名次股票均分。缺一只应选股的结算就不替补。</p>
  </details>;
}

function Accounts({ books }: { books: SelectionGroup['accounts'] }) {
  return <details className="on-check-more"><summary>整手模拟 · 1 万与 10 万元</summary>
    {!books.length ? <p>暂无可模拟的完整名单。</p> : <>
      <table aria-label="两档本金整手模拟"><thead><tr><th>顺序 / 本金</th><th>估值日</th><th>累计收益</th><th>最大回撤</th>
        <th>费用 / 元</th><th>成交 / 未成</th><th>剩余持仓</th><th>核验提示</th></tr></thead>
        <tbody>{books.map(b => <tr key={`${b.arm}-${b.capital}`}><th>{b.arm === 'original' ? '分时' : '联合'} · {b.capital / 10000} 万</th>
          <td>{b.end}</td><td data-change={Math.sign(b.return)}>{percent(b.return)}</td><td>{percent(b.drawdown)}</td><td>{b.fees.toFixed(2)}</td>
          <td>{b.fills} / {b.unfilled}</td><td>{b.remaining} 只</td><td>{b.warnings} 项</td></tr>)}</tbody></table>
      <p>各段独立本金，按五分钟行情、整手、模拟佣金与卖出税费撮合。尚未退出的持仓按估值计入，权益或估值有待核验时仅供排查。</p>
    </>}
  </details>;
}

function SourceCounts({ days }: { days: SelectionDay[] }) {
  const sources = [...new Set(days.map(day => day.family).filter(family => family != null))];
  if (!sources.length) {
    return null;
  }
  return <span>原榜配对 {sources.map(family => {
    const observations = days.filter(d => d.family === family);
    return `${familyNames[family]} ${observations.filter(d => d.status === 'PAIRED').length}/${observations.length} 日`;
  }).join(' · ')}</span>;
}

export function OvernightSelectionCheck({ data, cutoff: chosenCutoff, onCutoffChange }: {
  data: NonNullable<OvernightQuantEvaluation['shadow']>; cutoff?: string; onCutoffChange?: (cutoff: string) => void;
}) {
  const [localCutoff, setLocalCutoff] = useState('14:30');
  const cutoff = chosenCutoff ?? localCutoff;
  const setCutoff = onCutoffChange ?? setLocalCutoff;
  const [period, setPeriod] = useState<Segment>();
  const [cost, setCost] = useState<number>();
  const forward = data.forward.selection;
  const replay = data.replay?.selection;
  const available = [...(forward?.groups ?? []), ...(replay?.groups ?? [])];
  const current = period ?? periods.find(([segment]) => available.some(g =>
    g.segment === segment && g.cutoff === cutoff))?.[0] ?? 'FORWARD';
  const groups = available.filter(g => g.cutoff === cutoff && g.segment === current);
  const group = groups.find(g => g.costBps === cost) ?? groups[0];
  const pool = group?.segment === 'FORWARD' ? forward?.morningPoolByStock?.find(item =>
    item.costBps === group.costBps && item.version === MORNING_POOL_VERSION) : undefined;
  const source = current === 'FORWARD' ? data.forward : data.replay;
  return <section className="on-selection-check" aria-label="次日十点主榜检验">
    <header>
      <h4>次日 10:00 · 主榜检验</h4>
      <div className="on-order" role="group" aria-label="检验决策窗口">
        {['14:30', '14:45'].map(t => <button type="button" key={t} aria-pressed={t === cutoff} onClick={() => setCutoff(t)}>{t}</button>)}
      </div>
      <div className="on-order" role="group" aria-label="检验阶段">
        {periods.filter(([segment]) => segment === 'FORWARD' || available.some(g => g.segment === segment))
          .map(([segment, name]) => <button type="button" key={segment} aria-pressed={current === segment}
            onClick={() => setPeriod(segment)}>{name}</button>)}
      </div>
      {groups.length > 1 && <label className="on-check-controls">成本
        <select value={group.costBps} onChange={event => setCost(Number(event.target.value))}>
          {groups.map(g => <option key={g.costBps} value={g.costBps}>{g.costBps} 基点</option>)}
        </select></label>}
      <span className="on-origin" data-preview={current !== 'FORWARD'}>{current === 'FORWARD' ? '当时冻结' : '历史回放'}
        {source && (group?.settledThrough
          ? ` · 试算 ${dateTime(source.through)} · 结算截至 ${dateTime(group.settledThrough)}`
          : ` · 截至 ${dateTime(source.through)}`)}</span>
    </header>
    {current === 'HOLDOUT' && replay?.refreshError &&
      <p role="alert">留出周结算复核未完成，当前保留原试算时点的结果。</p>}
    {source?.selectionError && <p role="alert">部分窗口未通过核验，当前数据不完整。</p>}
    {!group ? <p className="on-check-empty">{current === 'FORWARD' ? `${cutoff} 暂无按时冻结的联合排序。历史试算不计入前向结果。`
      : `${cutoff} 所选阶段没有可核验的主榜。`}</p> : <>
      <div className="on-check-source">
        <b>{group.start} — {group.end}</b><span>原扫描分时榜对照 · 往返 {group.costBps} 基点</span>
        <span>信号后 5 分钟开盘价代理入场，次日 10:00 退出 · 首次有效结算</span>
        <SourceCounts days={group.history} />
      </div>
      <div className="on-check-grid"><PickRates group={group} /><ErrorTable scores={group.scores} /></div>
      <ActionCheck group={group} />
      <CalibrationCheck group={group} />
      <MorningCheck group={group} pool={pool} />
      <DayReview key={`${group.segment}-${cutoff}-${group.costBps}`} days={group.history} pool={pool} />
      {group.benchmark && <OvernightRankBenchmark data={group.benchmark} />}
      {group.commonSources && <OvernightRankBenchmark data={group.commonSources} fixedSources />}
      <Sensitivity group={group} /><Accounts books={group.accounts} />
    </>}
  </section>;
}
