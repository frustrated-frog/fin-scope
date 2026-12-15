import { industryComparison, releaseGaps } from './links';
import { byName, groups, median, num, signed, valid } from './model';
import type { Digest, Finding, Industries, Metric, Sector, Tape, Topic, Value } from './model';
import { study } from './comparisons';

const amount = (v: Value) => valid(v) ? signed(v / 1e8, ' 亿') : '—';
const ratio = (v: Value) => valid(v) ? num(v * 100, '%', 1) : '—';
const sum = (a: number[]) => a.reduce((s, v) => s + v, 0);

function matchSector(sectors: Sector[], name: string) {
  return sectors.find(s => s.name === name && s.day === sectors[0]?.day);
}

export function industryFindings(data: Industries, sectors: Sector[]) {
  const results: Finding[] = [];
  for (const [sector, companies] of byName(data.companies, c => c.sector)) {
    const quote = matchSector(sectors, sector);
    const comparable = companies.filter(c => valid(c.profit) && valid(c.priorProfit));
    const profit = median(comparable.map(c => c.profit));
    const prior = median(comparable.map(c => c.priorProfit));
    const caption = '东方财富 · ' + data.day + ' 估值，行业成分截至 ' + data.membership + '。行业归属缺失或重复的公司已排除。';
    const metrics: Metric[] = [['营业收入同比', signed(median(comparable.map(c => c.revenue)))],
      ['归母净利润同比', signed(profit)], ['前期利润同比', signed(prior)], ['加权 ROE', num(median(comparable.map(c => c.roe)), '%')]];
    if (valid(profit) && valid(prior) && comparable.length >= 5 && data.quarter && data.prior) {
      const diff = profit - prior;
      const improved = comparable.filter(c => c.profit! > c.priorProfit!).length;
      const counter = valid(quote?.month) && quote.month * diff < 0;
      results.push({
        group: '行业财报', id: 'earn-' + sector, name: sector, sector, companies: comparable,
        day: data.quarter, title: sector + '利润增速中位数' + (diff >= 0 ? '提高 ' : '回落 ') + num(Math.abs(diff)) + ' 个百分点',
        rank: Math.min(Math.abs(diff), 50) + 20 * Number(counter) + Math.min(comparable.length, 50) / 2, metrics,
        note: '从 ' + data.prior + ' 到 ' + data.quarter + '，' + comparable.length + ' 家可比公司中有 ' + improved + ' 家利润增速提高。' +
          (valid(quote?.month) ? '板块截至 ' + quote.day + ' 近 20 日 ' + signed(quote.month) + '。' : ''),
        source: caption + ' 年初至报告期累计同比，同组公司中位数，至少 5 家。财报和行情区间不同。'
      });
    }
    const paired = companies.filter(c => valid(c.capChange) && valid(c.peChange) && valid(c.earningsChange));
    if (paired.length < 5 || !data.base) {
      continue;
    }
    const earnings = median(paired.map(c => c.earningsChange))!;
    const pe = median(paired.map(c => c.peChange))!;
    const cap = median(paired.map(c => c.capChange))!;
    const divergent = paired.filter(c => c.earningsChange! * c.peChange! < 0 && Math.abs(c.earningsChange!) >= .1).length;
    results.push({
      group: '定价变化', id: 'pricing-' + sector, name: sector, sector, day: data.day, companies: paired,
      title: sector + '市值变化中位数 ' + signed(cap) + '，市盈率变化 ' + signed(pe),
      metrics: [['总市值变化', signed(cap)], ['PE 变化', signed(pe)], ['隐含盈利变化', signed(earnings)], ['方向相反', divergent + ' / ' + paired.length]],
      rank: Math.abs(pe - earnings) + divergent / paired.length * 30,
      note: data.base + ' 至 ' + data.day + '，' + paired.length + ' 家公司两端市盈率均为正。' + divergent +
        ' 家估值与隐含盈利反向变动（盈利变化至少 0.1%）。',
      source: caption + ' 相隔 ' + data.interval + ' 个估值观察期。隐含滚动盈利按总市值 ÷ PE TTM 反推，未使用分析师预测。分项中位数不可相加，市值也受股本变化影响。'
    });
  }
  return results;
}

function headline(t: Topic, digest: Digest, sectors: Sector[]): Finding {
  const days = Object.keys(digest.totals).sort();
  const counts = days.map(d => t.counts[d] ?? 0);
  const totals = days.map(d => digest.totals[d]);
  const share = (i: number, j: number) => 100 * sum(counts.slice(i, j)) / sum(totals.slice(i, j));
  const now = share(-3, days.length);
  const previous = days.length >= 6 ? share(-6, -3) : null;
  const delta = valid(previous) ? now - previous : null;
  const quote = t.sector && matchSector(sectors, t.sector);
  const text = quote && valid(quote.week) ? quote.name + '截至 ' + quote.day + ' 近 5 日 ' + signed(quote.week) + '。' : '';
  return {
    id: 'topic-' + t.name, group: t.macro ? '宏观数据' : '主题演化', name: t.name,
    day: t.stories[0].published.slice(0, 10), rank: Math.abs(delta || 0) * 100 + Math.log1p(sum(counts)),
    title: t.name + '近三期新闻占比 ' + num(now, '%') + (valid(delta) ? '，变化 ' + signed(delta, ' 个百分点') : ''),
    note: '最近三个有报道的日期中，' + sum(totals.slice(-3)) + ' 条去重标题里有 ' + sum(counts.slice(-3)) + ' 条匹配。' + text,
    sector: t.sector || undefined, stories: t.stories,
    metrics: [['近期占比', num(now, '%')], ['此前三期', num(previous, '%')], ['占比变化', signed(delta, ' pp')], ['窗口报道', sum(counts) + ' 条']],
    chart: { labels: days, unit: '%', series: [{ name: '当日新闻占比', values: counts.map((n, i) => n * 100 / totals[i]) }] },
    source: '新闻原文 · 近 14 个自然日按标题关键词归类，同日同标题去重。不同主题可重叠，采集覆盖变化会影响占比。' +
      (digest.truncated ? '仅最近 5 万条，最早一天可能不完整。' : '') + ' 当天尚未结束。'
  };
}

export function topics(digest: Digest, sectors: Sector[]) {
  const results: Finding[] = [];
  results.push(...releaseGaps(digest));
  for (const t of digest.topics) {
    if (!t.stories.length || !Object.keys(digest.totals).length) {
      continue;
    }
    if (t.name !== '数据公布') {
      results.push(headline(t, digest, sectors));
    }
    if (!t.unit || !t.sector || !t.readings.length) {
      continue;
    }
    const rows = t.readings;
    const [current, prev] = rows;
    const unit = t.unit;
    const day = current.story.published.slice(0, 10);
    const quote = matchSector(sectors, t.sector);
    const copper = t.name === '铜库存';
    const reading = (v: number) => copper ? signed(v, ' 吨', 0) : num(v, ' ' + unit, 0);
    const label = copper ? '伦铜库存单次增减' : t.name === '干散货运价' ? '波罗的海干散货运价指数' : 'MMLC 电池级碳酸锂早盘中间价';
    const price = quote?.day === day && valid(quote.week) ? '，' + t.sector + '近 5 日 ' + signed(quote.week) : '';
    const links: Record<string, string> = {
      '铜库存': '库存变化可以和金属板块对照。交仓与需求都可能影响库存，单次增减无法区分原因。',
      '电池级碳酸锂': '上游能源金属和下游电池对原料价格的敏感性不同，观察成本能否传导到下游。',
      '干散货运价': '该指数反映干散货运价。港口航运还包括集运和港口，业务结构会影响板块表现。'
    };
    const comparison = industryComparison(t, sectors);
    const other = t.name === '电池级碳酸锂' ? matchSector(sectors, '电池') : undefined;
    results.push({
      id: 'reading-' + t.name, name: t.name + ' · ' + t.sector, sector: t.sector, day, group: '产业跟踪',
      rank: rows.length + (quote?.day === day ? 10 : 0), title: label + ' ' + reading(current.value) + price,
      note: links[t.name] + (valid(other?.week) ? '同期电池板块 ' + signed(other.week) + '。' : ''),
      metrics: [[copper ? '库存增减' : '本次读数', reading(current.value)], [prev ? prev.story.published.slice(5, 10) + ' 读数' : '上次读数', prev ? reading(prev.value) : '—'],
        [t.sector + ' 5 日', signed(quote?.week)], ['板块上涨占比', ratio(quote?.participation)]],
      chart: comparison ?? { labels: rows.map(r => r.story.published.slice(0, 10)).reverse(), unit,
        series: [{ name: label, values: rows.map(r => r.value).reverse() }], bars: true },
      stories: rows.map(r => ({ ...r.story, title: reading(r.value) + '　' + r.story.title })),
      source: '原文数值提取 · 每个发布日期取最近一条匹配快讯。' +
        (comparison ? '图中以首个共同日期归零，板块逐日复合，横轴只列共同观测日。' : '仅展示有数据的日期。') +
        (quote ? '板块收盘截至 ' + quote.day + '，与快讯并列观察，未推定因果。' : '缺少对应板块快照。')
    });
  }
  return results;
}

function capital(tape: Tape) {
  const findings: Finding[] = [];
  for (const [sector, rows] of byName(tape.sectors, s => s.name)) {
    const s = rows[0];
    if (s.day !== tape.sectors[0].day || !valid(s.move) || !valid(s.inflow) || s.move * s.inflow >= 0) {
      continue;
    }
    const recent = rows.filter(r => valid(r.inflow)).slice(0, 20).reverse();
    const matches = recent.filter(r => valid(r.move) && r.move * r.inflow! < 0).length;
    findings.push({
      group: '资金分歧', sector, name: sector, id: 'flow-' + sector, day: s.day,
      rank: Math.abs(s.inflow / 1e8), title: sector + ' ' + signed(s.move) + '，主力净额 ' + amount(s.inflow),
      note: '最近 ' + recent.length + ' 个有资金数据的观察日里，' + matches + ' 次板块涨跌与主力净额方向相反。',
      metrics: [['当日涨跌', signed(s.move)], ['主力净额', amount(s.inflow)], ['上涨占比', ratio(s.participation)], ['5 日涨跌', signed(s.week)]],
      chart: { labels: recent.map(r => r.day), unit: '亿', bars: true,
        series: [{ name: '主力净额', values: recent.map(r => r.inflow! / 1e8) }] },
      table: { title: '逐日资金与价格', columns: ['交易日', '行业涨跌', '主力净额', '上涨占比'],
        rows: rows.slice(0, 20).map(r => [r.day, signed(r.move), amount(r.inflow), ratio(r.participation)]) },
      source: '行业轮动快照 · 主力净额为行情源分类估算，无法据此识别真实机构持仓。'
    });
  }
  if (tape.seats.length) {
    const rows = tape.seats;
    findings.push({
      group: '资金分歧', name: '龙虎榜 · 机构专用', id: 'seats', day: rows[0].day, rank: -1,
      title: '龙虎榜披露的机构席位与上榜原因', note: '仅含已采集证券。买卖两榜可能出现同一席位，逐条展示，不重复求和。',
      metrics: [['最近上榜日', rows[0].day], ['证券数', String(new Set(rows.map(r => r.code)).size)], ['席位记录', String(rows.length)]],
      table: { title: '机构席位明细', columns: ['上榜日', '公司', '榜单', '席位净额', '上榜原因'], rows: rows.map(s =>
        [s.day, s.name + ' ' + s.code, (s.direction === 'BUY' ? '买' : '卖') + s.rank, s.net ? amount(Number(s.net)) : '—', s.reason]) },
      source: '机构标记席位 · 只展示完整榜单中最近 300 条存档，按上榜日排序，非全市场实时持仓。'
    });
  }
  return findings;
}

export function discover(tape: Tape | undefined, digest: Digest | undefined, industries: Industries | undefined, span: number) {
  const sectors = tape?.sectors ?? [];
  return [...(tape ? [...study(tape, span), ...capital(tape)] : []), ...(digest ? topics(digest, sectors) : []),
    ...(industries ? industryFindings(industries, sectors) : [])].sort((a, b) => b.rank - a.rank);
}

export function selectFindings(findings: Finding[], group: string, search: string) {
  const key = search.trim().toLowerCase();
  if (!key && group === '精选') {
    const sections = byName(findings, item => item.group);
    return [0, 1, 2].flatMap(i => groups.map(g => sections.get(g)?.[i]).filter((x): x is Finding => !!x));
  }
  return findings.filter(f => (group === '精选' || f.group === group) && (!key ||
    [f.name, f.sector, f.title, f.group].join(' ').toLowerCase().includes(key) ||
    f.companies?.some(c => (c.code + c.name).toLowerCase().includes(key)) ||
    f.stories?.some(s => s.title.toLowerCase().includes(key)) || f.table?.rows.some(r => r.join(' ').includes(key))));
}
