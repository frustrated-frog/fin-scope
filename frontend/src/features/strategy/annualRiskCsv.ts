import { riskGap, riskModes, type AnnualRisk } from './annualRiskReport';
import { targetExcess, type StartingMode } from './annualWindowReturns';
import { eras, periods, type Era, type IncomeReport } from './incomeReport';
import { rules, scenarios, type Participation } from './participationReport';

const columns = [
  '区间', '窗口开始', '窗口结束', '起步方式', '交易情景', '账户初始本金（元）', '规则', '规则代码',
  '净收益（%）', '最大回撤（%）', '原组净收益（%）', '原组最大回撤（%）', '相对原组收益差（百分点）',
  '回撤改善（百分点）', '沪深300价格指数（%）', '相对沪深300（百分点）', '510300（%）', '红利基金',
  '红利基金收益（%）', '相对红利基金（百分点）', '本组待核', '原组待核', '同时改善', '同时改善仍亏损',
  '超额达50点', '回放摘要', '年度核对摘要',
];
const ruleLabels = {
  ADAPT: '换股加减仓', BALANCED: rules.BALANCED, UP_BETA: rules.UP_BETA, CUT: rules.CUT,
  BETA: '始终按β选股', STATIC: '固定目标仓位71.25%',
};
const caseLabels: Record<string, string> = {
  ...scenarios, friction: '双倍佣金与滑点', delay: '延后一个开盘', smaller: '10万元', larger: '100万元',
};
const percent = (v: number) => (v * 100).toFixed(10);
const yesNo = (v: boolean) => v ? '是' : '否';

type Source = { data: Participation; risk: AnnualRisk; report: IncomeReport };

function scenarioRows({ data, risk, report }: Source, era: Era, mode: StartingMode, scenario: string) {
  const { label, fund } = periods[era];
  const group = risk.parts[era][scenario][mode];
  const base = group.BALANCED;
  const capital = report.cases[scenario].capital;
  return data.parts[era].windows.flatMap((window, i) => {
    const refs = window[mode].nets;
    return Object.entries(ruleLabels).map(([key, title]) => {
      const path = group[key];
      const net = path.net[i];
      const excess = net - refs['000300'];
      const gap = riskGap(group, key, i);
      const improvement = (value: boolean) => key === 'BALANCED' ? '原组' : yesNo(value);
      return [
        label, window.start, window.end, riskModes[mode], caseLabels[scenario], capital, title, key,
        ...[net, path.drawdown[i], base.net[i], base.drawdown[i], gap.profit, gap.protection,
          refs['000300'], excess, refs['510300']].map(percent),
        fund, percent(refs[fund]), percent(net - refs[fund]), yesNo(!!path.flagged[i]), yesNo(!!base.flagged[i]),
        improvement(gap.improved), improvement(gap.improved && gap.losing), yesNo(excess >= targetExcess),
        risk.replay.slice(0, 12), risk.digest.slice(0, 12),
      ].join(',');
    });
  });
}

// Only fixed labels, numeric cells and dates/digests checked by validAnnualRisk are written.
export function annualRiskCsv(source: Source) {
  const lines = [columns.join(',')];
  for (const era of eras) {
    for (const mode of Object.keys(riskModes) as StartingMode[]) {
      for (const scenario of Object.keys(caseLabels)) {
        lines.push(...scenarioRows(source, era, mode, scenario));
      }
    }
  }
  return '\ufeff' + lines.join('\r\n') + '\r\n';
}

export function downloadAnnualRisk(source: Source) {
  const blob = new Blob([annualRiskCsv(source)], { type: 'text/csv;charset=utf-8' });
  const link = document.createElement('a');
  link.download = '沪深年度回撤与收益-' + periods.latest.end + '.csv';
  link.href = URL.createObjectURL(blob);
  try {
    link.click();
  } finally {
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
}
