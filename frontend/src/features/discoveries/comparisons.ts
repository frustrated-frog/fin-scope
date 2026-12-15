import { change, last, median, num, signed, valid } from './model';
import type { Day, Finding, Series, Tape } from './model';

const names: Record<string, string> = { SPX: '标普500', IXIC: '纳斯达克', DJI: '道琼斯', HSCEI: '恒生国企',
  HSI: '恒生指数', HSTECH: '恒生科技', BTC: '比特币', ETH: '以太坊', XAU: '伦敦金', 'US-NVDA': '英伟达', 'US-AAPL': '苹果' };
const pairs = [
  ['HSTECH', '创业板指'], ['HSI', '沪深300'], ['IXIC', '创业板指'], ['IXIC', 'HSTECH'],
  ['IXIC', 'SPX'], ['SPX', '沪深300'], ['XAU', 'SPX'], ['XAU', '沪深300'], ['BTC', 'IXIC'],
  ['ETH', 'BTC'], ['US-NVDA', 'IXIC'], ['中证1000', '沪深300'], ['HSTECH', 'HSI'], ['DJI', 'SPX']
];

function correlation(a: number[], b: number[]) {
  const center = (v: number[]) => {
    const mean = v.reduce((s, x) => s + x, 0) / v.length;
    return v.map(x => x - mean);
  };
  const x = center(a);
  const y = center(b);
  const divisor = Math.hypot(...x) * Math.hypot(...y);
  return divisor ? x.reduce((s, v, i) => s + v * y[i], 0) / divisor : null;
}

export function compare(a: Series, b: Series, span: number): Finding | undefined {
  const dates = Object.keys(a.closes).filter(d => a.closes[d] > 0 && b.closes[d] > 0).sort().slice(-126);
  const end = dates.length - 1;
  if (end - span < 20) {
    return;
  }
  const moves = (s: Series, n: number) => dates.slice(n).map((d, i) => change(s.closes[dates[i]], s.closes[d]));
  const left = moves(a, span);
  const right = moves(b, span);
  const spreads = left.map((v, i) => v - right[i]);
  const gap = last(spreads);
  const prior = spreads.slice(0, -1);
  const unusual = prior.filter(x => Math.abs(x) >= Math.abs(gap)).length;
  const corr = correlation(moves(a, 1), moves(b, 1));
  const observations = dates.slice(-Math.max(31, span + 1));
  const label = (s: Series) => names[s.key] || s.key;
  const n = label(a);
  const m = label(b);
  const opposite = last(left) * last(right) < 0;
  const rows = prior.map((x, i) => ({ i, x })).sort((x, y) => Math.abs(x.x - gap) - Math.abs(y.x - gap));
  return {
    id: a.key + '/' + b.key, group: '跨市联动', name: n + ' / ' + m, day: last(dates),
    rank: (1 - unusual / prior.length) * 100 + (opposite ? 10 : 0),
    title: n + (opposite ? '与' + m + '反向，' : '与' + m + '，') + span + ' 期相差 ' + num(Math.abs(gap)) + ' 个百分点',
    note: '从 ' + dates[end - span] + ' 到 ' + last(dates) + '，' + n + ' ' + signed(last(left)) + '，' + m + ' ' + signed(last(right)) +
      '。此前 ' + prior.length + ' 个滚动窗口里，有 ' + unusual + ' 个窗口的绝对差距至少这么大。',
    metrics: [[n, signed(last(left))], [m, signed(last(right))], ['收益差', signed(gap, ' pp')], ['单期相关系数', num(corr)]],
    chart: { labels: observations, unit: '%', series: [a, b].map(s => ({ name: label(s),
      values: observations.map(d => change(s.closes[observations[0]], s.closes[d])) })) },
    table: { title: '涨幅差最接近的历史窗口', columns: ['区间', n, m, '收益差', '随后 5 期差'],
      rows: rows.slice(0, 8).map(({ i, x }) => {
        const j = i + span;
        const next = (s: Series) => change(s.closes[dates[j]], s.closes[dates[j + 5]]);
        return [dates[i] + ' → ' + dates[j], signed(left[i]), signed(right[i]), signed(x, ' pp'),
          j + 5 <= end ? signed(next(a) - next(b), ' pp') : '待满 5 期'];
      }) },
    source: a.source + ' / ' + b.source + ' · ' + dates.length + ' 个共同收盘日，按交易日期交集计算，时区不同。图从首日归零，窗口可重叠，pp 表示百分点。'
  };
}

type Observation = { row: Day; ratio: number; move: number };
const rules: [string, (d: Observation) => boolean][] = [
  ['指数收红，过半个股下跌或持平', d => d.move > 0 && d.ratio < 50],
  ['指数收绿，过半个股上涨', d => d.move < 0 && d.ratio > 50],
  ['上涨家数占比不足三成', d => d.ratio < 30],
  ['上涨家数占比超过七成', d => d.ratio > 70],
  ['指数波动不足 0.3%，个股中位数涨跌超过 1%', d => Math.abs(d.move) < .3 && valid(d.row.median) && Math.abs(d.row.median) > 1],
  ['沪深300 单期下跌超过 1%', d => d.move < -1],
  ['沪深300 单期上涨超过 1%', d => d.move > 1]
];

export function history(days: Day[], span: number): Finding[] {
  const close = (day: Day) => day.closes['沪深300'];
  const rows = days.filter(x => close(x) > 0 && x.total > 0 && x.rising >= 0 && x.rising <= x.total)
    .sort((a, b) => a.day.localeCompare(b.day));
  const data = rows.slice(1).map((row, i) => ({ row, ratio: row.rising / row.total * 100,
    move: change(close(rows[i]), close(row)) }));
  const forward = (i: number) => change(close(data[i].row), close(data[i + span].row));
  const all = data.slice(0, -span).map((_, i) => forward(i));
  return rules.flatMap(([rule, match], k) => {
    const cases = data.map((d, i) => ({ ...d, i })).filter(match);
    if (!cases.length) {
      return [];
    }
    const settled = cases.filter(c => c.i + span < data.length);
    const outcomes = settled.map(c => forward(c.i));
    const up = outcomes.filter(v => v > 0).length;
    const recent = last(cases);
    const today = recent.i === data.length - 1;
    const title = '出现 ' + cases.length + ' 次，' + (outcomes.length ? '随后 ' + span + ' 期有 ' + up + ' 次收涨' : '尚无完整后续窗口');
    const result: Finding = {
      id: 'rule-' + k, group: '历史规律', name: rule, day: recent.row.day, title: rule + '，' + title,
      rank: (today ? 100 : 0) + cases.length, note: '最近一次沪深300 ' + signed(recent.move) + '，有效报价中有 ' +
        num(recent.ratio, '%', 1) + ' 上涨。' + (outcomes.length < 10 ? '完整样本不足 10 次，仅展示案例。' : '连续触发可能重叠，不能视作独立试验。'),
      metrics: [['完整样本', outcomes.length + ' / ' + cases.length], ['收涨占比', outcomes.length < 10 ? '样本少' : num(up / outcomes.length * 100, '%', 1)],
        ['后续中位数', signed(median(outcomes))], ['全窗口中位数', signed(median(all))]],
      chart: outcomes.length ? { labels: settled.map(c => c.row.day), series: [{ name: '随后 ' + span + ' 期沪深300', values: outcomes }], unit: '%', bars: true } : undefined,
      table: { title: '逐次验证 · 包含反例', columns: ['出现日期', '沪深300', '上涨占比', '个股中位数', '随后 ' + span + ' 期'],
        rows: cases.reverse().map(c => [c.row.day, signed(c.move), num(c.ratio, '%', 1), signed(c.row.median),
          c.i + span < data.length ? signed(forward(c.i)) : '待验证']) },
      source: '市场宽度主源快照 · ' + rows[0].day + ' 至 ' + last(rows).day + '，' + rows.length + ' 个有效收盘日。按相邻有效观察日计算，基准为全部同长度沪深300窗口。'
    };
    return [result];
  });
}

export function study(tape: Tape, span: number): Finding[] {
  const markets = new Map(tape.markets.map(m => [m.key, m]));
  for (const key of ['沪深300', '中证1000', '创业板指']) {
    markets.set(key, { key, source: 'A 股收盘快照', closes: Object.fromEntries(tape.breadth.map(d => [d.day, d.closes[key]])) });
  }
  const result = history(tape.breadth, span);
  for (const [a, b] of pairs) {
    if (markets.has(a) && markets.has(b)) {
      const finding = compare(markets.get(a)!, markets.get(b)!, span);
      if (finding) {
        result.push(finding);
      }
    }
  }
  return result;
}
