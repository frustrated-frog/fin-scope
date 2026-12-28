import { cases, eras, modeList, modes, names, rules, scenarios, type EarningsReport } from './earningsReport';
import { editions, limits, variants, type LimitStudy } from './earningsLimitReport';

const percent = (v: number) => (v * 100).toFixed(10);

export function earningsCsv(report: EarningsReport) {
  const rows = [
    ['区间起点', '区间终点', '年度开始', '年度结束', '账户方式', '交易情景', '规则', '规则代码',
      '净收益（%）', '最大回撤（%）', '原组收益（%）', '相对原组（百分点）', '沪深300价格指数（%）',
      '相对沪深300（百分点）', '达到50点', '510300（%）', '512890（%）', '本组原账待核', '原组原账待核', '研究摘要'].join(','),
  ];
  for (const era of eras) {
    const part = report.parts[era];
    for (const mode of modeList) {
      for (const scenario of scenarios) {
        const group = part.paths[scenario][mode];
        for (const rule of rules) {
          const item = group[rule];
          part.windows.forEach((w, i) => {
            const base = group.BALANCED;
            const net = item.net[i];
            const ref = w.references;
            const excess = net - ref['000300'];
            rows.push([part.start, part.end, w.start, w.end, modes[mode], cases[scenario], names[rule], rule,
              percent(net), percent(item.drawdown[i]), percent(base.net[i]), percent(net - base.net[i]),
              percent(ref['000300']), percent(excess), excess >= .5 ? '是' : '否', percent(ref['510300']),
              percent(ref['512890']), item.flagged[i] ? '是' : '否', base.flagged[i] ? '是' : '否',
              report.digest.slice(0, 12)].join(','));
          });
        }
      }
    }
  }
  return '\ufeff' + rows.join('\r\n') + '\r\n';
}

export function limitsCsv(data: EarningsReport, study: LimitStudy) {
  const rows = [['区间起点', '区间终点', '年度开始', '年度结束', '核算口径', '账户方式', '交易情景', '限制',
    '主组代码', '同条件原组代码', '主组净收益（%）', '主组最大回撤（%）', '同条件原组收益（%）',
    '同条件原组最大回撤（%）', '未限制原组收益（%）', '未限制原组最大回撤（%）', '沪深300价格指数（%）',
    '主组较同条件原组（百分点）', '主组较未限制原组（百分点）', '主组较沪深300（百分点）', '达到50点',
    '主组待核', '同条件原组待核', '未限制原组待核', '研究摘要'].join(',')];
  for (const era of eras) {
    const p = data.parts[era];
    for (const edition of variants(era)) {
      const board = study.parts[era].boards[edition]!;
      for (const mode of modeList) {
        for (const scenario of scenarios) {
          const group = board.paths[scenario][mode];
          for (const { name, base, main } of limits) {
            const d = group[main];
            const b = group[base];
            const prior = group.BALANCED;
            p.windows.forEach((w, i) => {
              const net = d.net[i];
              const index = w.references['000300'];
              rows.push([p.start, p.end, w.start, w.end, editions[edition], modes[mode], cases[scenario], name,
                main, base, percent(net), percent(d.drawdown[i]), percent(b.net[i]), percent(b.drawdown[i]),
                percent(prior.net[i]), percent(prior.drawdown[i]), percent(index), percent(net - b.net[i]),
                percent(net - prior.net[i]), percent(net - index), net - index >= .5 ? '是' : '否',
                ...[d, b, prior].map(s => s.flagged[i] ? '是' : '否'), study.digest.slice(0, 12)].join(','));
            });
          }
        }
      }
    }
  }
  return '\ufeff' + rows.join('\r\n') + '\r\n';
}

export function earningsDownload(data: EarningsReport, study?: LimitStudy) {
  const link = document.createElement('a');
  link.download = (study ? '限制对照年度明细-' : '盈利扩散年度明细-') + data.parts.latest.end + '.csv';
  const content = study ? limitsCsv(data, study) : earningsCsv(data);
  link.href = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
  try {
    link.click();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
}
