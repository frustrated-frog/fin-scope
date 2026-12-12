import { percent } from './OvernightHorizons';
import type { PairedGroup } from './overnightShadowTypes';

const difference = (value?: number | null) => value == null ? '样本不足'
  : `${value > 0 ? '+' : ''}${(value * 100).toFixed(3)}`;

export function PairedRankings({ groups, label, control, full }: {
  groups: PairedGroup[]; label: string; control: string; full: string;
}) {
  return (
    <table aria-label={label}><thead><tr>
      <th>次日 10:00 退出</th><th>配对 / 窗口</th><th>原榜</th><th>{control}</th><th>{full}</th><th>胜原榜天数</th><th>去最佳日差额 / 百分点</th>
    </tr></thead><tbody>{groups.map(g => <tr key={g.k}>
      <th>前 {g.k} 名</th><td>{g.paired} / {g.windows}</td>
      {[g.original, g.single, g.shadow].map((value, i) => <td key={i} data-change={Math.sign(value ?? 0)}>{value == null ? '待结算' : percent(value)}</td>)}
      <td>{g.beatOriginal ?? '—'} / {g.paired}</td>
      <td data-change={Math.sign(g.withoutBestOriginal ?? 0)}>{difference(g.withoutBestOriginal)}</td>
    </tr>)}</tbody></table>
  );
}
