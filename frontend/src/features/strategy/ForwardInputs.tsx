import type { ForwardStatus } from './longHorizonReport';
import { states, validPreflight } from './forwardPreflightReport';

const local = (value: string) => value.slice(0, 16).replace('T', ' ');
const sources = { archive: '研究库', cache: '共享库' };

export function ForwardInputs({ data }: { data: ForwardStatus }) {
  const { preflight: p, preflightError } = data;
  if (preflightError || (p && !validPreflight(data, p))) {
    return <p role="alert">输入检查暂不可用，前向登记与留样记录保留。</p>;
  }
  if (!p) {
    return null;
  }
  const { quotes, valuation, recent } = p;
  const ready = recent.filter(v => v.state === 'ON_TIME').length;
  const issues = [
    ['待归档', quotes.cached], ['缺少日包', quotes.missing], ['文件异常', quotes.invalid],
  ] as const;
  return <section className="lh-panel lh-input-check" aria-label="下次留样输入检查">
    <header><h4>留样前的资料 · 只读快照</h4><span>{local(p.checkedAt)} 上海时间</span></header>
    <dl className="lh-kpis">
      <div><dt>已归档 / 日</dt><dd>{quotes.archived} / 61</dd></div>
      <div><dt>待收盘 / 日</dt><dd>{quotes.waiting.length}</dd></div>
      <div><dt>仅缓存 / 日</dt><dd>{quotes.cached.length}</dd></div>
      <div><dt>缺失或异常 / 日</dt><dd className={quotes.invalid.length + quotes.missing.length ? 'lh-warn' : ''}>
        {quotes.invalid.length + quotes.missing.length}</dd></div>
    </dl>
    <p>预热期 {p.first} 至 {p.day}。月末估值 <strong>{states[valuation.state]}</strong>
      {valuation.source && <>，{sources[valuation.source]} {valuation.rows.toLocaleString('zh-CN')} 行</>}
      {valuation.fetched && <>，入库于 {local(valuation.fetched)}</>}。</p>
    {issues.map(([label, days]) => days.length > 0 &&
      <p key={label} className="lh-warn">{label}　{days.join('，')}</p>)}
    <details>
      <summary>共享估值库 · 最近 {recent.length} 个已收盘交易日中 {ready} 个按时入库</summary>
      <div className="lh-scroll">
        <table aria-label="估值分区的本机入库时间与截止时间">
          <thead><tr><th>交易日</th><th>入库 / 上海时间</th><th>期限 / 月日 时分</th><th>行数</th><th>记录</th></tr></thead>
          <tbody>{recent.slice().reverse().map(v => <tr key={v.day}>
            <th scope="row">{v.day}</th>
            <td>{v.fetched ? local(v.fetched) : '无可核时间'}</td><td>{local(v.cutoff).slice(5)}</td>
            <td>{v.rows.toLocaleString('zh-CN')}</td>
            <td className={v.state === 'ON_TIME' ? '' : 'lh-warn'}>{states[v.state]}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p>以当日 15:00 起至下一交易日 09:15 前为准。按时须清单与实际行数一致且达到 3,500 行。入库时间只反映本机记录，历史补采也会晚到。</p>
    </details>
    <p>这里只检查文件和估值清单。日包内容需另行解码，检查结果不计作留样。</p>
  </section>;
}
