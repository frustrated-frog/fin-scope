import { pct, signed, tone } from './longHorizonReport';
import { legs, rules, type Sample } from './participationReport';

type Props = {
  sample: Sample;
  title: string;
  fund: string;
  controls?: React.ReactNode;
};

export function ParticipationEffects({ sample, title, fund, controls }: Props) {
  const { effects, nets } = sample;
  const scale = Math.max(.00001, ...Object.values(effects).flatMap(v => Object.values(v).map(Math.abs)));
  const index = nets['000300'];
  return <section className="lh-panel lh-attribution">
    <header><h4>{title}</h4><span>沪深 300 <b className={tone(index)}>{pct(index)}</b>
      {'　'}510300 <b className={tone(nets['510300'])}>{pct(nets['510300'])}</b>
      {'　'}{fund} <b className={tone(nets[fund])}>{pct(nets[fund])}</b></span>{controls}</header>
    <div className="lh-attribution-scroll">
      <table aria-label="相对沪深 300 的收益差归因">
        <thead><tr><th>规则</th><th>净收益</th>{Object.values(legs).map(name => <th key={name}>{name}</th>)}
          <th>合计差 / 点</th></tr></thead>
        <tbody>{['BALANCED', 'ADAPT'].map(key => <tr key={key}>
          <th scope="row">{rules[key]}</th><td className={tone(nets[key])}>{pct(nets[key])}</td>
          {Object.keys(legs).map(leg => {
            const value = effects[key][leg];
            const width = 46 * Math.abs(value) / scale;
            return <td key={leg} className={tone(value)} title={legs[leg] + ' ' + signed(value, 4) + ' 个百分点'}>
              {signed(value)}
              <i aria-hidden="true" style={{ left: (value < 0 ? 50 - width : 50) + '%', width: width + '%' }} />
            </td>;
          })}
          <td className={tone(nets[key] - index)}>{signed(nets[key] - index)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p>七项贡献按日复利衔接，单位为百分点。红利参照为 {fund}，宽基为 510300。持股项含调仓时点影响，现金和应收按前收余额计算。显示值四舍五入。</p>
  </section>;
}
