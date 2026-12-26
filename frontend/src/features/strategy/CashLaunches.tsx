import { useState } from 'react';
import { money, pct, ratio, signed, tone, type CashStarts, type Launch } from './longHorizonReport';

const rules: Record<string, string> = {
  L4: 'L4 盈价与盈利能力', EP_ONLY: 'L1 加盈价比', L1: 'L1 低下行与少跳涨', DOWNSIDE: '仅低下行',
};
const refs: Record<string, string> = {
  '000300': '沪深 300 价格指数', '510300': '510300 沪深 300', '510880': '510880 红利', '512890': '512890 红利低波',
};
const cases: Record<string, string> = {
  base: '基准条件', friction: '双倍摩擦', delay: '延后一日', smaller: '10 万元', larger: '100 万元',
};
const months = Array.from({ length: 12 }, (_, i) => i + 1);

function reference(row: Launch, code: string, scenario: string) {
  return row.accounts[code]?.[scenario]?.net ?? row.references[code];
}

function Scenarios({ launch, rule, code, scenario, choose }: {
  launch: Launch; rule: string; code: string; scenario: string; choose: (next: string) => void;
}) {
  return <section className="lh-panel">
    <header><h4>同一起点 · 不同条件</h4><span>{launch.start} 至 {launch.end}</span></header>
    <table aria-label="同一起点的压力对照">
      <thead><tr><th>情景</th><th>收益</th><th>差 / 百分点</th><th>回撤</th><th>成本占比</th><th>成交 / 笔</th></tr></thead>
      <tbody>{Object.entries(cases).map(([id, name]) => {
        const row = launch.accounts[rule][id];
        const vs = row.net - reference(launch, code, id);
        return <tr key={id}>
          <th scope="row"><button type="button" onClick={() => choose(id)} aria-pressed={id === scenario}>{name}</button></th>
          <td className={tone(row.net)}>{pct(row.net)}</td><td className={tone(vs)}>{signed(vs)}</td>
          <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td><td>{ratio(row.costRate)}</td><td>{row.fills}</td>
        </tr>;
      })}</tbody>
    </table>
    <p>成本为费用与滑点占起始本金的比例。压力组沿用同起点的排名名单，按本组资产、整手和现金决定数量。</p>
    {launch.accounts[rule][scenario].pending > 0 && <p className="lh-warn">所选账本有待核公司行为或长期缺价。</p>}
  </section>;
}

export function CashLaunches({ data, initial, initialKind = 'holdout', quality }: {
  data: Pick<CashStarts, 'launches' | 'summary' | 'cases'>; initial: string; initialKind?: 'full' | 'holdout';
  quality?: { names: Record<string, string>; choose: (key: string) => void; earlyFund?: string };
}) {
  const options = quality?.names ?? rules;
  const [rule, select] = useState(Object.keys(options).includes(initial) ? initial : quality ? 'REPORT' : 'L4');
  const early = quality?.earlyFund;
  const comparisons = Object.fromEntries(Object.entries(refs).filter(([k]) => k in data.launches[0].references));
  const peer = 'BALANCED' in options ? 'BALANCED' : 'EP_ONLY';
  const references = quality && rule !== peer && peer in data.launches[0].accounts ?
    { [peer]: peer === 'BALANCED' ? '三项等权 · 同一情景' : '原组合 · 同一情景', ...comparisons } : comparisons;
  const [scenario, change] = useState('base');
  const [comparison, compare] = useState(early ?? (quality ? 'EP_ONLY' : '512890'));
  const code = comparison in references ? comparison : early ?? '512890';
  const [relative, toggle] = useState(false);
  const launches = data.launches.filter(row => row.kind === 'year');
  const years = Array.from(new Set(launches.map(row => row.start.slice(0, 4))));
  const calendar = launches.filter(row => row.start.slice(5, 7) === '01');
  const [choice, pick] = useState<Pick<Launch, 'kind' | 'start'>>(
    () => data.launches.find(row => row.kind === initialKind) ?? data.launches[1]);
  const selected = data.launches.find(r => r.kind === choice.kind && r.start === choice.start) ?? data.launches[0];
  const totals = data.summary[rule][scenario];
  const choices = early ? [data.launches[0], ...calendar] : [data.launches[0], data.launches[1], ...calendar];
  return <>
    <section className="lh-level">
      <div className="lh-picker">
        <select aria-label="多起点规则" value={rule} onChange={e => {
          select(e.target.value);
          quality?.choose(e.target.value);
        }}>
          {Object.entries(options).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
        </select>
        <select aria-label="多起点参照" value={code} onChange={e => compare(e.target.value)}>
          {Object.entries(references).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
        </select>
        <nav aria-label="多起点情景">{Object.entries(cases).map(([id, name]) => <button type="button" key={id}
          aria-pressed={id === scenario} onClick={() => change(id)}>{name}</button>)}</nav>
      </div>
      <div className="lh-line">
        <span>信号 {selected.signal} 收盘 · 空仓启动 {selected.start} 至 {selected.end} 收盘</span>
        <span>现金 {money(data.cases[scenario].capital)} 元 · {selected.days} 个交易日</span>
        <span>组合 <b className={tone(selected.accounts[rule][scenario].net)}>{pct(selected.accounts[rule][scenario].net)}</b>
          {' '}· 参照 <b className={tone(reference(selected, code, scenario))}>{pct(reference(selected, code, scenario))}</b></span>
      </div>
    </section>
    <section className="lh-panel lh-matrix lh-launches">
      <header>
        <h4>按入场月份持有 12 个月 · {totals.count} 个重叠窗口</h4>
        <div className="lh-mode">
          <button type="button" aria-pressed={!relative} onClick={() => toggle(false)}>净收益</button>
          <button type="button" aria-pressed={relative} onClick={() => toggle(true)}>较参照 / 百分点</button>
        </div>
      </header>
      <dl className="lh-kpis">
        <div><dt>收益中位数</dt><dd className={tone(totals.median)}>{pct(totals.median)}</dd></div>
        <div><dt>最低收益</dt><dd className={tone(totals.minimum)}>{pct(totals.minimum)}</dd></div>
        <div><dt>亏损窗口</dt><dd>{totals.losses} / {totals.count}</dd></div>
        <div><dt>领先参照</dt><dd>{totals.wins[code]} / {totals.count}</dd></div>
      </dl>
      <div className="lh-scroll">
        <table aria-label="各月从现金启动的十二个月回报">
          <thead><tr><th>起点</th>{months.map(m => <th key={m}>{m} 月</th>)}</tr></thead>
          <tbody>{years.map(year => <tr key={year}><th scope="row">{year}</th>
            {months.map(m => {
              const prefix = year + '-' + String(m).padStart(2, '0');
              const row = launches.find(r => r.start.startsWith(prefix));
              if (!row) {
                return <td key={m}>{prefix < launches[0].start.slice(0, 7) ? '未开始' : '未满期'}</td>;
              }
              const n = row.accounts[rule][scenario].net - (relative ? reference(row, code, scenario) : 0);
              const value = relative ? signed(n, 1) : pct(n, 1);
              return <td key={m}><button type="button" aria-pressed={selected === row}
                className={tone(n)} onClick={() => pick(row)} aria-label={prefix + ' 起步 ' + value}
                title={row.start + ' 至 ' + row.end}>{value}</button></td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>
      <p>每格从现金开始，互不继承持仓。上方统计只含满 12 个月的账户，窗口重叠，不能视为独立检验。
        {totals.pending > 0 && <span className="lh-warn">{totals.pending} 个窗口有待核事项。</span>}</p>
    </section>
    <div className="lh-pair lh-launch-pair">
      <section className="lh-panel">
        <header><h4>{early ? '全期与独立自然年' : quality ? '全期、近期与独立自然年' : '全期、留出与独立自然年'}</h4><span>公告校准 · 事后复验</span></header>
        <table aria-label="现金启动区间">
          <thead><tr><th>区间</th><th>账户收益</th><th>参照收益</th><th>差 / 百分点</th><th>最大回撤</th></tr></thead>
          <tbody>{choices.map(r => {
            const row = r.accounts[rule][scenario];
            const ref = reference(r, code, scenario);
            const label = r.kind === 'year' ? r.start.slice(0, 4) : r.kind === 'full' ? '全期' :
              quality ? '近期起步' : '留出起步';
            return <tr key={r.kind + r.start}>
              <th scope="row"><button type="button" aria-pressed={r === selected} onClick={() => pick(r)}>{label}</button></th>
              <td className={tone(row.net)}>{pct(row.net)}</td><td className={tone(ref)}>{pct(ref)}</td>
              <td className={tone(row.net - ref)}>{signed(row.net - ref)}</td>
              <td className={tone(row.drawdown)}>{pct(row.drawdown)}</td>
            </tr>;
          })}</tbody>
        </table>
        <p>完整自然年互不重叠。{early ? '按年从现金开始。全期账户跨年保持仓位，首尾按实际交易日期计算。' :
          quality ? '近期从 ' + data.launches[1].start + ' 重新投入现金。原组合与质量成长按同一成本、本金和延迟对照。' :
          '全期和留出均算至 ' + data.launches[0].end + '。L1 加盈价比为事后拆分，两部分各占一半。'}</p>
      </section>
      <Scenarios launch={selected} rule={rule} code={code} scenario={scenario} choose={change} />
    </div>
  </>;
}
