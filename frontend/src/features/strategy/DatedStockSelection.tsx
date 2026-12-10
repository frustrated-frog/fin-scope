import { useState } from 'react';
import { qualityFields } from './FinancialCrossSection';

type Session = {
  universe: number;
  candidates: string[];
  ready: string[];
  weights?: Record<string, number> | null;
  control?: Record<string, number> | null;
};

export type Selection = {
  mode: 'MARKET_DAILY' | 'MARKET_MINUTE';
  rule: {
    rankBy: string;
    descending: boolean;
    count: number;
    filters: { field: string; minimum: number | null; maximum: number | null }[];
  };
  sessions: Record<string, Session>;
  names: Record<string, string>;
};

const labels: Record<string, string> = {
  ...qualityFields, cap: '总市值', pe: '市盈率', pb: '市净率', roe: 'ROE', revenue: '营收同比',
  earnings_yoy: '净利润同比', filing_age: '披露天数', return_1: '日涨跌', momentum_5: '5 日动量',
  relative_momentum_20: '20 日动量', momentum_60: '60 日动量', volatility_20: '20 日波动',
  drawdown_60: '60 日回撤', avg_amount_20: '20 日均成交额', amount_ratio_20: '成交额比',
};

function weight(targets: Session['weights'], code: string) {
  return targets == null ? '沿用' : ((targets[code] ?? 0) * 100).toFixed(1) + '%';
}

export function DatedStockSelection({ selection }: { selection: Selection }) {
  const days = Object.keys(selection.sessions).sort().reverse();
  const [chosen, choose] = useState('');
  const [all, expand] = useState(false);
  const day = selection.sessions[chosen] ? chosen : days[0];
  if (!day) {
    return <p>区间内缺少可用日频截面。</p>;
  }
  const session = selection.sessions[day];
  const confirmed = new Set(session.ready);
  const minute = selection.mode === 'MARKET_MINUTE';
  const rule = selection.rule;
  return <section aria-label="逐日选股名单">
    <header><strong>逐日选股名单</strong>{' '}
      <select aria-label="选股日期" value={day} onChange={e => { choose(e.target.value); expand(false); }}>
        {days.map(d => <option key={d}>{d}</option>)}
      </select></header>
    <p>有效截面 {session.universe.toLocaleString()} 只 · 按{labels[rule.rankBy]}{rule.descending ? '降序' : '升序'}取前 {rule.count} 只 · 初筛入围 {session.candidates.length} 只
      {minute ? ' · 完整五分钟行情 ' + session.ready.length + ' 只' : ' · 日线直接回测'}</p>
    {rule.filters.length > 0 && <p>{rule.filters.map(f => [labels[f.field],
      f.minimum != null && '≥ ' + f.minimum, f.maximum != null && '≤ ' + f.maximum,
      f.minimum == null && f.maximum == null && '有值'].filter(Boolean).join(' ')).join(' · ')}</p>}
    {session.candidates.length > 0 ? <table><thead><tr>
      <th>初筛名次</th><th>股票</th>{minute && <th>分钟数据</th>}<th>策略目标仓位</th><th>对照目标仓位</th>
    </tr></thead><tbody>
      {(all ? session.candidates : session.candidates.slice(0, 10)).map((code, i) => <tr key={code}>
        <td>{i + 1}</td><th>{selection.names[code] ?? code} <small>{selection.names[code] ? code : ''}</small></th>
        {minute && <td>{confirmed.has(code) ? '48 根齐全' : '缺完整窗口'}</td>}
        <td>{weight(session.weights, code)}</td><td>{weight(session.control, code)}</td>
      </tr>)}</tbody></table> : <p>当日没有股票符合初筛条件。</p>}
    {session.candidates.length > 10 && <button onClick={() => expand(!all)}>{all ? '收起名单' : '查看全部 ' + session.candidates.length + ' 只'}</button>}
  </section>;
}
