import { useState } from 'react';
import type { MarketBreadth } from './marketPulseTypes';
import { amount, finite, pct } from './panoramaModel';
import { deltaText, difference, directionalParticipation, indexDivergence, numberText, participationGap, shareText, validRatio } from './breadthAnalysis';

type Props = { breadth?: MarketBreadth; previous?: MarketBreadth; businessDate: string };

function MiniRingGauge({ label, value, prior, tone }: { label: string; value?: number; prior?: number; tone: 'cyan' | 'violet' }) {
  const valid = validRatio(value);
  const pctVal = valid ? Math.max(0, Math.min(100, value * 100)) : 0;
  return (
    <div className={`mbw-ring-card is-${tone}`}>
      <div className="mbw-ring-svg" aria-hidden="true">
        <svg viewBox="0 0 64 64">
          <circle className="mbw-ring-track" cx="32" cy="32" r="25" />
          {valid && <circle className="mbw-ring-fill" cx="32" cy="32" r="25" pathLength="100" strokeDasharray={`${pctVal} 100`} />}
        </svg>
      </div>
      <div className="mbw-ring-body">
        <div className="mbw-ring-top"><span>{label}</span><strong>{shareText(value)}</strong></div>
        <div className="mbw-share-track">
          <i className="mbw-midpoint" />
          {valid && <b style={{ width: `${pctVal}%` }} />}
          {validRatio(prior) && <i className="mbw-prior-tick" style={{ left: `${prior * 100}%` }} title={`对照 ${shareText(prior)}`} />}
        </div>
      </div>
    </div>
  );
}

export function BreadthParticipation({ breadth, previous, businessDate }: Props) {
  const indices = (breadth?.indices ?? []).filter(index => !index.businessDate || index.businessDate === businessDate);
  const [choice, setChoice] = useState('000300.SH');
  const index = indices.find(item => item.code === choice) ?? indices[0];
  const indexReturn = index?.return1d;
  const median = breadth?.medianChangePct;
  const gap = difference(indexReturn, median);
  const extent = Math.max(1, Math.abs(finite(indexReturn) ? indexReturn : 0), Math.abs(finite(median) ? median : 0));
  const peopleShare = directionalParticipation(breadth);
  const pressure = breadth?.volumePressure;
  const amountGap = participationGap(breadth);

  const upCount = breadth?.advanceCount ?? 0;
  const flatCount = breadth?.flatCount ?? 0;
  const downCount = breadth?.declineCount ?? 0;
  const totalCount = upCount + flatCount + downCount;
  const upPct = totalCount > 0 ? (upCount / totalCount) * 100 : 0;
  const flatPct = totalCount > 0 ? (flatCount / totalCount) * 100 : 0;
  const downPct = totalCount > 0 ? (downCount / totalCount) * 100 : 0;

  return <div className="mbw-pair">
    <section className="mbw-panel mbw-divergence" aria-label="指数与个股温差">
      <header><div><span>价格与体感</span><h3>指数与个股温差</h3></div><select aria-label="宽度对照指数" value={index?.code ?? ''} onChange={event => setChoice(event.target.value)} disabled={!indices.length}>
        {!indices.length && <option value="">暂无指数</option>}{indices.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}
      </select></header>
      <div className="mbw-diagnosis"><strong>{indexDivergence(indexReturn, median)}</strong><span>指数 − 个股中位数 <b>{deltaText(gap, '个百分点', 1)}</b></span></div>
      <div className="mbw-price-bars">{[{ name: index?.name ?? '指数', value: indexReturn }, { name: '个股涨跌中位数', value: median }].map(row => <div key={row.name}>
        <span>{row.name}</span><div className="mbw-zero-track"><i />{finite(row.value) && <b data-tone={row.value >= 0 ? 'up' : 'down'} style={{ left: row.value >= 0 ? '50%' : `${50 + row.value / extent * 47}%`, width: `${Math.abs(row.value) / extent * 47}%` }} />}</div><strong data-sign={finite(row.value) ? Math.sign(row.value) || undefined : undefined}>{pct(row.value)}</strong>
      </div>)}</div>
      {totalCount > 0 && (
        <div className="mbw-tug-bar" aria-hidden="true">
          <span className="is-up" style={{ width: `${upPct}%` }} />
          <span className="is-flat" style={{ width: `${flatPct}%` }} />
          <span className="is-down" style={{ width: `${downPct}%` }} />
        </div>
      )}
      <div className="mbw-participation-counts"><span><i data-tone="up" />{numberText(breadth?.advanceCount, 0)} 上涨</span><span><i />{numberText(breadth?.flatCount, 0)} 平盘</span><span><i data-tone="down" />{numberText(breadth?.declineCount, 0)} 下跌</span></div>
      <footer>上涨股票占全部有效行情 {shareText(breadth?.advanceRatio)} · 全市场成交 {amount(breadth?.totalAmount)}</footer>
    </section>
    <section className="mbw-panel" aria-label="参与与成交配合">
      <header><div><span>家数 × 成交</span><h3>参与与成交配合</h3></div><span className="mbw-unit">剔除平盘</span></header>
      <div className="mbw-diagnosis"><strong>{finite(amountGap) ? Math.abs(amountGap) < .005 ? '成交与家数占比接近' : amountGap > 0 ? '上涨成交占比高于家数占比' : '上涨成交占比低于家数占比' : '等待参与和成交数据'}</strong><span>成交参与差 <b>{deltaText(amountGap)}</b></span></div>
      <div className="mbw-ring-pair">
        <MiniRingGauge label="上涨家数占比" value={peopleShare} prior={directionalParticipation(previous)} tone="cyan" />
        <MiniRingGauge label="上涨成交额占比" value={pressure?.advanceAmountRatio} prior={previous?.volumePressure?.advanceAmountRatio} tone="violet" />
      </div>
      <div className="mbw-inline-stats"><span>上涨成交 <b>{amount(pressure?.advanceAmount)}</b></span><span>下跌成交 <b>{amount(pressure?.declineAmount)}</b></span><span>平盘成交 <b>{amount(pressure?.flatAmount)}</b></span></div>
      <footer>两项占比均排除平盘。{previous ? '竖线为对照日位置。' : '以相同方向口径观察成交配合。'}</footer>
    </section>
  </div>;
}
