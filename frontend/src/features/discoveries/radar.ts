import { change, last, num, signed, valid } from './model';
import type { Finding, History, Indicator, Radar } from './model';

export function radarFindings(radar: Radar): Finding[] {
  return radar.signals.map((s, index) => {
    const dates = Object.keys(s.recent).sort();
    const values = dates.map(d => s.recent[d]);
    const value = last(values);
    const share = s.kind === '板块广度';
    const stock = s.kind === '仓单增减';
    const upper = value > (share ? 50 : 0);
    const unit = stock ? '' : s.unit === '个百分点' ? ' pp' : '%';
    const format = (v: number) => share ? num(v, '%') : signed(v, unit, stock ? 0 : 2);
    const [left, right] = s.name.split(' / ');
    const measure = s.kind === '板块分化' ? '上涨占比' : '涨跌幅';
    const title = right ? left + measure + (upper ? '高于' : '低于') + right + ' ' + num(Math.abs(value)) + ' 个百分点'
      : s.name + (share ? '上涨占比' : stock ? '仓单数量' : s.kind) + ' ' + format(value);
    const prior = s.prior + ' 次中' + (s.matches ? '有 ' + s.matches + ' 次' : '没有一次') +
      (upper ? '达到或高于' : '达到或低于') + '这个水平。';
    const prev = values[values.length - 2];
    const direction = right && value * prev < 0 ? '两者的相对强弱发生反转。' : '';
    return {
      id: 'anomaly-' + s.kind + '-' + s.name, group: '市场异象', name: s.name, sector: s.sector,
      badge: s.kind + ' · ' + (s.matches ? '历史 ' + s.matches + '/' + s.prior : '样本新' + (upper ? '高' : '低')),
      rank: 100 - index, day: last(dates), title,
      drill: stock || s.kind === '期货涨跌' || s.kind === '运价涨跌' ? left : undefined,
      note: (share ? '上涨个股占比为 ' + format(value) : s.detail) + '。' + direction + (stock ? '按仓单增量比较，此前 ' : '此前 ') + prior,
      metrics: [[right ? '当前差值' : share ? '上涨占比' : '本期变动', format(value)],
        ['上期 · ' + dates[dates.length - 2].slice(5), format(prev)],
        ['此前' + (upper ? '最高' : '最低') + ' · ' + s.extremeDay.slice(5), format(s.extreme)],
        ['同向达到或超过', s.matches + ' / ' + s.prior]],
      chart: { labels: dates, unit, bars: true,
        series: [{ name: right ? left + ' − ' + right + ' · ' + measure + '差' : s.name + ' · ' + s.kind, values }] },
      table: s.sectors.length ? { title: '同日板块对照', columns: ['板块', '上涨占比', '当日涨跌', '近 5 日', '主力净额'],
        rows: s.sectors.map(row => [row.name, valid(row.participation) ? num(row.participation * 100, '%') : '—',
          signed(row.move), signed(row.week), valid(row.inflow) ? signed(row.inflow / 1e8, ' 亿') : '—']) } : undefined,
      source: s.source + '。样本始于 ' + s.start + '，图示最近 ' + dates.length + ' 期。' +
        (right ? '只对齐共同观测日，差值按左减右计算，pp 表示百分点。' : '只比较有效观测。') +
        '同向排名含本期和并列值，取前 5%。这是历史排序，不能推断后续涨跌。'
    };
  });
}

const captions = {
  FUTURES: '新浪期货 · 连续合约收盘价，换月可能造成跳变。与现货报价分开统计。',
  WARRANT: '东方财富 · 国内期货仓单数量，按来源原值展示，不折算吨数。仓单只覆盖已注册的部分。',
  FREIGHT: '东方财富 · 波罗的海航运指数。运价还受运力供给影响。'
};
const labels = { FUTURES: '连续期货', WARRANT: '仓单数量', FREIGHT: '航运指数' };

function pairedNote(row: Indicator, dates: string[], all: Indicator[]) {
  const pair = all.find(p => p.name === row.name && p.feed !== row.feed);
  if (!pair) {
    return '';
  }
  const joint = dates.filter(d => valid(pair.values[d])).slice(-6);
  if (joint.length < 6 || last(joint) !== last(dates)) {
    return '另一序列缺少同日或历史读数，暂不比较。';
  }
  const start = joint[0];
  const end = last(joint);
  const price = row.feed === 'FUTURES' ? row : pair;
  const stock = row.feed === 'WARRANT' ? row : pair;
  const delta = stock.values[end] - stock.values[start];
  const move = change(price.values[start], price.values[end]);
  return start + ' 至 ' + end + '，期货收盘价 ' + signed(move) + '，仓单数量 ' + signed(delta, '', 0) +
    (move * delta < 0 ? '，两者反向变化。' : '。');
}

export function indicatorFindings(history: History): Finding[] {
  return history.series.filter(s => Object.keys(s.values).length).map(s => {
    const dates = Object.keys(s.values).sort();
    const day = last(dates);
    const values = dates.map(d => s.values[d]);
    const current = last(values);
    const stock = s.feed === 'WARRANT';
    const label = labels[s.feed];
    const format = (n: number) => String(n) + (stock ? '' : ' ' + s.unit);
    const delta = (i: number, span: number) => {
      if (i < span) {
        return '—';
      }
      return stock ? signed(values[i] - values[i - span], '', 0) : signed(change(values[i - span], values[i]));
    };
    const close = history.sectors.find(r => r.day === day && r.name === s.sector);
    const lastIndex = dates.length - 1;
    const window = values.slice(-126);
    const position = window.filter(v => v <= current).length;
    return {
      id: 'indicator-' + s.symbol, name: s.name + ' · ' + label + ' · ' + s.symbol, sector: s.sector,
      badge: label + ' · ' + s.sector, day, group: '产业跟踪',
      title: s.name + (s.feed === 'FREIGHT' ? '' : label) + ' ' + format(current),
      note: pairedNote(s, dates, history.series) + (valid(close?.move)
        ? '同日' + s.sector + '板块 ' + signed(close.move) + '。' : '同日板块涨跌缺失。') +
        '最近 ' + window.length + ' 次读数中有 ' + position + ' 次不高于当前值（含本期）。',
      rank: 25 + Math.abs(position / window.length - .5) * 40,
      metrics: [['最新值', format(current)], ['较上期', delta(lastIndex, 1)], ['近 5 期', delta(lastIndex, 5)], ['近 20 期', delta(lastIndex, 20)]],
      chart: { labels: dates, unit: stock ? '' : s.unit, series: [{ name: s.name + ' · ' + label, values }] },
      table: { title: '逐期读数', columns: ['日期', label, '较上期', '近 5 期', '近 20 期'],
        rows: dates.map((d, i) => [d, format(values[i]), delta(i, 1), delta(i, 5), delta(i, 20)]).reverse() },
      source: captions[s.feed] + ' 自 ' + dates[0] + ' 起 ' + dates.length +
        ' 个观测日，缺失日期不补值。' + (stock ? '变化按绝对增减计算。' : '变化按区间涨跌幅计算。')
    };
  });
}
