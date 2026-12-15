import { byName, change, num, signed, valid } from './model';
import type { Digest, Finding, Plot, Sector, Topic } from './model';

// Closed dates only. Compound all intervening sector moves, including dates without a physical reading.
export function industryComparison(topic: Topic, sectors: Sector[]): Plot | undefined {
  if (!topic.sector || topic.name === '铜库存') {
    return;
  }
  const names = topic.name === '电池级碳酸锂' ? [topic.sector, '电池'] : [topic.sector];
  const calendar = Array.from(new Set(sectors.map(r => r.day))).sort();
  const groups = byName(sectors, s => s.name);
  const rows = topic.readings.filter(r => r.value > 0 && calendar.includes(r.story.published.slice(0, 10))).reverse();
  if (rows.length < 2) {
    return;
  }
  const labels = rows.map(r => r.story.published.slice(0, 10));
  const series = [{ name: topic.name, values: rows.map(r => change(rows[0].value, r.value)) }];
  for (const name of names) {
    const returns = new Map(groups.get(name)?.map(r => [r.day, r.move]));
    const values = [0];
    let total = 1;
    for (const day of calendar.filter(d => d > labels[0] && d <= labels[labels.length - 1])) {
      const move = returns.get(day);
      if (!valid(move) || move <= -100) {
        return;
      }
      total *= 1 + move / 100;
      if (labels.includes(day)) {
        values.push((total - 1) * 100);
      }
    }
    series.push({ name, values });
  }
  return { labels, series, unit: '%' };
}

const release = /^(.{1,22}?(?:CPI|PPI|GDP|物价指数)(?:初步|终值|初值|同比|环比|年率|月率|季率|修正值)*)[为报 ]*(增长|上涨|上升|下降|下跌|降低)?([+-]?\d+(?:\.\d+)?)%[，, ]*(?:市场)?预期[为 ]*(增长|上涨|上升|下降|下跌|降低)?([+-]?\d+(?:\.\d+)?)%/;
const percent = (verb: string, number: string) => ['下降', '下跌', '降低'].includes(verb) ? -Math.abs(Number(number)) : Number(number);

export function releaseGaps(digest: Digest): Finding[] {
  const items = new Map<string, Finding>();
  for (const topic of digest.topics.filter(t => t.macro)) {
    for (const story of topic.stories) {
      const match = story.title.match(release);
      if (!match || /预计|预期|预测|展望/.test(match[1])) {
        continue;
      }
      const [, label, verb, actual, expectedVerb, expected] = match;
      const value = percent(verb, actual);
      const forecast = percent(expectedVerb, expected);
      const day = story.published.slice(0, 10);
      const key = [day, label, value, forecast].join('-');
      const previous = story.title.match(/前值[为 ]*(增长|上涨|上升|下降|下跌|降低)?([+-]?\d+(?:\.\d+)?)%/);
      const gap = value - forecast;
      const existing = items.get(key);
      if (existing) {
        existing.stories?.push(story);
        if (previous) {
          existing.metrics[3] = ['前值', signed(percent(previous[1], previous[2]))];
        }
        continue;
      }
      items.set(key, {
        id: 'macro-' + key, group: '宏观数据', name: label, day, rank: 500 + Math.abs(gap),
        title: label + ' ' + signed(value) + (Math.abs(gap) < .0001 ? '，符合预期' :
          '，' + (gap > 0 ? '高于' : '低于') + '预期 ' + num(Math.abs(gap)) + ' 个百分点'),
        note: '快讯发布于 ' + story.published.replace('T', ' ') + '。下方可核对实际值、报道中的预期及其统计口径。',
        metrics: [['实际值', signed(value)], ['报道预期', signed(forecast)], ['预期差', signed(gap, ' pp')],
          ['前值', previous ? signed(percent(previous[1], previous[2])) : '未列出']],
        stories: [story], source: '仅采用同一标题中明确披露的两项百分数，不从“符合预期”等措辞推算。pp 表示百分点。'
      });
    }
  }
  return [...items.values()];
}
