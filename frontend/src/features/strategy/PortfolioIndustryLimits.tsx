import { useState } from 'react';
import { NumberField } from './PortfolioNumberField';

export type IndustryCaps = Record<string, number>;

export function PortfolioIndustryLimits({
  industries,
  caps,
  limit,
  change,
}: {
  industries: string[];
  caps: IndustryCaps;
  limit: number;
  change: (next: IndustryCaps) => void;
}) {
  const [selected, select] = useState('');
  const names = [...new Set([...industries, ...Object.keys(caps)])].sort();
  if (!names.length) {
    return null;
  }
  const sector = names.includes(selected) ? selected : names[0];
  const hasLimit = Object.prototype.hasOwnProperty.call(caps, sector);
  function remove() {
    const next = { ...caps };
    delete next[sector];
    change(next);
  }
  return (
    <div className="pf-industry-limits">
      <label>
        指定行业
        <select value={sector} onChange={(e) => select(e.target.value)}>
          {names.map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </label>
      <NumberField
        key={sector}
        label="专项上限（%）"
        value={hasLimit ? caps[sector] : limit}
        range={[0, 1]}
        multiplier={100}
        onChange={(v) => change({ ...caps, [sector]: v })}
      />
      {hasLimit && (
        <button onClick={remove} type="button">
          使用通用上限
        </button>
      )}
      <small>
        两项上限取较低值
        {Object.keys(caps).length > 0 &&
          ' · ' +
            Object.entries(caps)
              .map(([name, v]) => name + ' ' + Number((100 * v).toFixed(2)) + '%')
              .join('、')}
      </small>
    </div>
  );
}
