import { useMemo, useState } from 'react';
import { KPIs, Panel } from './DeskStudy';

const fundamental = new Set(['cap', 'pe', 'pb', 'roe', 'revenue']);
type Metric = string;
interface Stock {
  code: string;
  name: string | null;
  industry: string | null;
  values: Record<Metric, number | null>;
  momentum: number | null;
  technicalDay: string | null;
  period: string | null;
  notice: string | null;
  revision: string | null;
}
export interface CrossSection {
  day: string | null;
  sourceDay: string | null;
  fields: { key: Metric; label: string; count: number }[];
  rows: Stock[];
}
type SortKey = Metric;
function value(row: Stock, key: SortKey) {
  return row.values[key] ?? null;
}
function display(key: SortKey, n: number | null) {
  if (n == null) {
    return '—';
  }
  if (key === 'cap' || key === 'avg_amount_20') {
    return (n / 1e8).toLocaleString('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
  }
  if (!['pe', 'pb', 'amount_ratio_20'].includes(key)) {
    return (100 * n).toFixed(2) + '%';
  }
  return n.toFixed(2);
}
export function FinancialCrossSection({ data }: { data: CrossSection }) {
  const [search, setSearch] = useState('');
  const [technical, showTechnical] = useState(false);
  const [key, sort] = useState<SortKey>('cap');
  const [desc, descending] = useState(true);
  const [page, turn] = useState(0);
  const [selected, choose] = useState<Stock>();
  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return data.rows
      .filter((r) => [r.name, r.industry, r.code].some((s) => s?.toLowerCase().includes(needle)))
      .sort((a, b) => {
        const left = value(a, key),
          right = value(b, key);
        if (left == null || right == null) {
          return Number(left == null) - Number(right == null);
        }
        return (desc ? right - left : left - right) || a.code.localeCompare(b.code);
      });
  }, [data, search, key, desc]);
  const activeFields = data.fields.filter((f) => technical !== fundamental.has(f.key));
  const columns = activeFields.map((f) => ({
    key: f.key,
    label: ['cap', 'avg_amount_20'].includes(f.key) ? f.label + '（亿元）' : f.label,
  }));
  const size = 15,
    pages = Math.max(1, Math.ceil(rows.length / size));
  return (
    <>
      <nav className="fr-switch" aria-label="截面字段">
        {(
          [
            ['估值与财报', false],
            ['量价与流动性', true],
          ] as const
        ).map(([label, tech]) => (
          <button
            key={String(label)}
            aria-pressed={technical === tech}
            onClick={() => {
              showTechnical(tech);
              sort(tech ? 'relative_momentum_20' : 'cap');
              descending(true);
              turn(0);
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      <KPIs
        items={activeFields.map((f) => [
          f.label + '覆盖',
          f.count.toLocaleString() + ' / ' + data.rows.length.toLocaleString(),
        ])}
      />
      <Panel
        title="历史股票截面"
        aside={
          <small>
            估值日 {data.day ?? '—'} · 成分日 {data.sourceDay ?? '—'}
          </small>
        }
      >
        <div className="fr-table-tools">
          <input
            aria-label="筛选截面股票"
            placeholder="搜索股票名称或行业"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              turn(0);
              choose(undefined);
            }}
          />
          <small>{rows.length.toLocaleString()} 只股票 · 点击列名排序</small>
        </div>
        <div className="ds-scroll">
          <table>
            <thead>
              <tr>
                <th>股票名称</th>
                <th>历史行业</th>
                {columns.map((c) => (
                  <th key={c.key} aria-sort={key === c.key ? (desc ? 'descending' : 'ascending') : 'none'}>
                    <button
                      onClick={() => {
                        descending(key === c.key ? !desc : true);
                        sort(c.key);
                        turn(0);
                      }}
                    >
                      {c.label}
                      {key === c.key ? (desc ? ' ↓' : ' ↑') : ''}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(page * size, (page + 1) * size).map((r) => (
                <tr key={r.code}>
                  <td>
                    <button aria-pressed={r === selected} onClick={() => choose(r)}>
                      {r.name ?? '名称缺失'} ↗
                    </button>
                  </td>
                  <td>{r.industry ?? '—'}</td>
                  {columns.map((c) => (
                    <td key={c.key}>{display(c.key, value(r, c.key))}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {rows.length === 0 && <p className="ds-note">当前条件没有匹配的股票。</p>}
        {selected && (
          <div className="fr-vintage">
            <strong>{selected.name}</strong>
            <span>财报期 {selected.period ?? '—'}</span>
            <span>公告日 {selected.notice ?? '—'}</span>
            <span>版本可用日 {selected.revision ?? '—'}</span>
            <span>技术指标日期 {selected.technicalDay ?? '—'}</span>
          </div>
        )}
        <footer className="fr-foot">
          <small>估值取当日收盘，财报按公开版本匹配。横线表示该字段缺少历史数据。</small>
          <span>
            <button disabled={!page} onClick={() => turn(page - 1)}>
              上一页
            </button>{' '}
            {page + 1} / {pages}{' '}
            <button disabled={page + 1 >= pages} onClick={() => turn(page + 1)}>
              下一页
            </button>
          </span>
        </footer>
      </Panel>
    </>
  );
}
