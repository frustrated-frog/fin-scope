import { useMemo } from 'react';
import { modes, type EarningsReport, type Mode } from './earningsReport';
import { comparators, type Comparator, type LimitStudy, type Selection } from './earningsLimitReport';
import { validCalendar, yearRows } from './earningsLimitCalendar';
import { pct, signed, tone } from './longHorizonReport';

const amount = (yuan: number) => (yuan > 0 ? '+' : '') +
  yuan.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

type Props = {
  data: EarningsReport; study: LimitStudy; selection: Selection; mode: Mode; peer: Comparator; year: string;
  select: (year: string, indices: number[]) => void; choosePeer: (peer: Comparator) => void;
};

export function EarningsLimitYears({ data, study, selection, mode, peer, year, select, choosePeer }: Props) {
  const calendar = study.calendar;
  const valid = useMemo(() => calendar && validCalendar(data, study, calendar), [calendar, data, study]);
  if (study.calendarError || (calendar && !valid)) {
    return <p role="alert">自然年持仓、逐股差额或区间核对未通过，其他限制对照仍可查看。</p>;
  }
  if (!calendar) {
    return null;
  }
  const matched = peer === 'matched';
  const label = comparators[matched ? 'matched' : 'original'];
  const rows = yearRows(selection, calendar, matched, mode === 'carry');
  const row = rows.find(r => r.year === year)!;
  const pair = row.pair;
  const total = rows.reduce((n, r) => n + r.difference, 0);
  const stocks = [...pair.gains, ...pair.losses];
  return <>
    <section className="lh-panel lh-q-table">
      <header><h4>按自然年拆分 · {selection.condition.name}</h4>
        <nav aria-label="逐股损益参照">{(['original', 'matched'] as const).map(k =>
          <button type="button" key={k} aria-pressed={label === comparators[k]} onClick={() => choosePeer(k)}>
            {comparators[k]}
          </button>)}</nav>
      </header>
      <table aria-label="自然年实际区间与损益"><thead><tr>
        <th>年份</th><th>主组</th><th>原组</th><th>差额 / 元</th><th>全期贡献 / 点</th><th>窗口胜出</th>
      </tr></thead><tbody>{rows.map(r => <tr key={r.year} data-active={r.year === year}>
        <th><button type="button" aria-pressed={r.year === year} onClick={() => select(r.year, r.windows)}>
          {r.year}{r.start.slice(5, 7) !== '01' || r.end === '2026-12-25' ? '*' : ''}
        </button></th>
        <td className={tone(r.main)}>{pct(r.main)}</td><td className={tone(r.peer)}>{pct(r.peer)}</td>
        <td className={tone(r.difference)}>{amount(r.difference)}</td>
        <td className={tone(r.points)}>{signed(r.points)}</td>
        <td>{r.windows.length ? r.wins + ' / ' + r.windows.length : '未满一年'}</td>
      </tr>)}</tbody></table>
      <p>主组全期较{label} <b className={tone(total)}>{amount(total)} 元</b>。
        年收益率按各自年初权益计算，贡献按两组当年损益差除以初始本金。</p>
      <small>金额来自连续账户。末列按结束年份统计{modes[mode]}窗口，重叠样本不独立。
        带 * 为非完整年份。{peer === 'index' && '指数无逐股交易账，归因暂用未限制原组。'}</small>
    </section>
    <section className="lh-panel">
      <header><h4>{row.year} 年 · 逐股损益差</h4><span>{row.start} 至 {row.end} · {row.days} 个交易日</span></header>
      {stocks.length ? <table aria-label="自然年逐股贡献明细"><thead><tr>
        <th>证券代码</th><th>主组 / 元</th><th>{label} / 元</th><th>贡献 / 元</th>
      </tr></thead><tbody>{stocks.map(([code, a, b]) =>
        <tr key={code}><th>{code}</th><td className={tone(a)}>{amount(a / 100)}</td>
          <td className={tone(b)}>{amount(b / 100)}</td>
          <td className={tone(a - b)}>{amount((a - b) / 100)}</td></tr>)}</tbody></table>
        : <p>当年逐股损益没有差异。</p>}
      <p>{pair.count} 只证券存在差额。正贡献 <b className={tone(pair.positive)}>{amount(pair.positive / 100)}</b> 元，
        负贡献 <b className={tone(pair.negative)}>{amount(pair.negative / 100)}</b> 元。</p>
      <small>正负贡献各列前 3 只，包含持仓市值变化、交易成本和应收。原组亏损也能带来正贡献。</small>
    </section>
  </>;
}
