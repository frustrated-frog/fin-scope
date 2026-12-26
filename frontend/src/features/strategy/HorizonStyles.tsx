import { ExperimentReturnChart } from './ExperimentReturnChart';
import { pct, points, signed, tone, type Ready, type Rule } from './longHorizonReport';

const funds = ['510880', '512890'];

export function HorizonStyles({ report, rule, active, choose }: {
  report: Ready; rule: Rule; active: string; choose: (key: string) => void;
}) {
  const { study, styleFunds: styles } = report;
  if (!styles) {
    return <p role="status">该截点缺少同日风格基准，仍可查看沪深 300 与 510300 对照。</p>;
  }
  const period = study.periods[active];
  const comparison = styles.periods[active];
  const base = rule.windows[active];
  const curve = points({ ...study, index: styles.curves['512890'], passive: styles.curves['510880'] }, rule, period);
  return <>
    <div className="lh-pair">
      <section className="lh-panel lh-matrix">
        <header><h4>策略与同类风格的收益差</h4><span>扣费净收益 · 差值为百分点</span></header>
        <table aria-label="红利与红利低波对照">
          <thead><tr><th>原始规则</th><th>收益</th><th>较 510880</th><th>较 512890</th></tr></thead>
          <tbody>{study.strategies.map(item => {
            const net = item.windows[active].net;
            return <tr key={item.key}>
              <th scope="row"><button type="button" aria-pressed={item.key === rule.key}
                onClick={() => choose(item.key)}>{item.name}</button></th>
              <td className={tone(net)}>{pct(net)}</td>
              {funds.map(code => {
                const gap = comparison.funds[code].comparisons[item.key].gap;
                return <td key={code} className={tone(gap)}>{signed(gap)}</td>;
              })}
            </tr>;
          })}</tbody>
        </table>
        <p>点击策略对照同一时段的红利和红利低波组合。沿用首次封存收益，未叠加分红校准。</p>
      </section>
      <section className="lh-panel lh-chart">
        <ExperimentReturnChart key={active + rule.key} points={curve} capital={base.opening} name={rule.name}
          controlLabel="510880 红利" benchmarkLabel="512890 红利低波" multiYear={period.days > 250} />
      </section>
    </div>
    <section className="lh-panel">
      <header><h4>{rule.name} · 风格对照</h4>
        <span>完整月{comparison.completeThrough ? '截至 ' + comparison.completeThrough : '样本不足'} · 事后诊断</span>
      </header>
      <div className="lh-scroll">
        <table aria-label="风格对照的完整月统计">
          <thead><tr><th>基金对照</th><th>期间收益</th><th>最大回撤</th><th>日收益相关系数</th>
            <th>策略领先月数</th><th>月均差 / 百分点</th></tr></thead>
          <tbody>{funds.map(code => {
            const f = comparison.funds[code];
            const pair = f.comparisons[rule.key];
            return <tr key={code}><th scope="row">{code} {styles.funds[code]}</th>
              <td className={tone(f.net)}>{pct(f.net)}</td><td className={tone(f.drawdown)}>{pct(f.drawdown)}</td>
              <td>{pair.correlation?.toFixed(3) ?? '样本或波动不足'}</td>
              <td>{pair.months ? pair.wins + ' / ' + pair.months : '没有完整月'}</td>
              <td className={pair.average == null ? undefined : tone(pair.average)}>
                {pair.average == null ? '暂缺' : signed(pair.average, 3)}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <p>两只基金均按同日收盘相对除息参考价复合，近似含分配收益，未另计基金买卖费用。日收益相关系数只描述共同波动。
        月均差只含完整月。期间收益与回撤包含最后未满月。</p>
    </section>
  </>;
}
