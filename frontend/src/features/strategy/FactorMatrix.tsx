import './FactorMatrix.css';

type Props = {
  label: string;
  columns: string[];
  rows: string[];
  values: (number | null)[][];
  format: (value: number) => string;
  counts?: number[][];
};

export function FactorMatrix({ label, columns, rows, values, format, counts }: Props) {
  const peak = Math.max(1e-12, ...values.flat().map((v) => Math.abs(v ?? 0)));
  return (
    <div className="factor-matrix">
      <table aria-label={label}>
        <thead><tr><th scope="col">{label}</th>{columns.map((col, i) => <th scope="col" key={i}>{col}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => (
          <tr key={i}>
            <th scope="row">{row}</th>
            {values[i].map((v, j) => (
              <td key={j} style={v == null ? undefined : {
                backgroundColor: `rgb(${v < 0 ? '146 100 156' : '60 154 182'} / ${.08 + .48 * Math.sqrt(Math.abs(v) / peak)})`,
              }}>
                {v == null ? '—' : format(v)}
                {counts && <small>{counts[i][j]} 日</small>}
              </td>
            ))}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
