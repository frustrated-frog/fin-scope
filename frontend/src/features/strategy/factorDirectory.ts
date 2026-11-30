import type { PaperVersion } from './PaperLab';
import type { Asset } from './PaperArchive';
import type { FactorDiagnosticReport, ResearchFactorDefinition } from './quantTypes';

export interface FactorRow {
  key: string;
  name: string;
  period: string;
  context: string;
  status: string;
  date?: string;
  versionIds: number[];
  priority: number;
  definition?: ResearchFactorDefinition;
  report?: FactorDiagnosticReport;
  asset?: Asset;
  experiment?: PaperVersion;
  formula?: string;
  description?: string;
}

export function definitionKey(d: ResearchFactorDefinition) {
  return ['daily', d.identity.namespace, d.identity.code, d.identity.version].join('/');
}

const featureNames: Record<string,string> = {momentum:'区间涨跌幅',volatility:'收益波动率',volumeSurprise:'相对放量',closeLocation:'收盘区间位置'};
const periodNames: Record<string,string> = {'5m':'5 分钟','15m':'15 分钟','1d':'日线'};

function signals(v: PaperVersion): FactorRow[] {
  const rule = v.spec.rule;
  function signal(key:string, name:string, period:string, formula:string, description:string):FactorRow {
    return {key:'signal/'+v.id+'/'+key,name,period,formula,description,experiment:v,versionIds:[v.id],
      context:'#'+v.id+' '+rule.name,priority:v.lifecycle==='RUNNING' ? 2 : 3,date:v.created,status:'尚无独立检验'};
  }
  if (rule.kind !== 'python') {
    return rule.terms.map((term,i) => signal('term-'+i,featureNames[term.feature] ?? term.feature,'5 分钟',
      (featureNames[term.feature] ?? term.feature)+'（'+term.window+' 根）× '+term.weight, rule.hypothesis));
  }
  if (v.modelFeatures?.length) {
    return v.modelFeatures.map((name,i) => {
      const weight = v.modelWeights?.[i];
      const formula = v.modelFormulas?.[name]?.formula ?? name;
      return signal('model-'+i,name,'尾盘模型',formula, [v.modelFormulas?.[name]?.reason,
        weight != null ? '标准化模型系数 '+weight.toPrecision(4) : ''].filter(Boolean).join(' · '));
    });
  }
  const r = rule.recipe;
  if (r) {
    const period = periodNames[r.period] ?? r.period;
    const n = r.window;
    const components = {
      AI_TREND:[['scaled-momentum','风险调整动量','窗口涨幅 / 日收益标准差']],
      AI_DEFENSIVE:[['low-risk','低波动','1 / 日收益标准差']],
      TREND:[['trend','双均线距离','短均线 / 长均线 − 1']],
      MOMENTUM:[['momentum','截面动量','窗口收盘价涨幅']],
      REVERSION:[['reversal','均值偏离','−Z-Score（窗口收盘价）']],
      MULTI:[['momentum','动量排名','窗口涨幅的截面排名'],['stability','低波排名','低波动率的截面排名']]
    }[r.family];
    return components.map(([key,name,formula]) => signal(key,name,period,formula+' · 窗口 '+n+' 根',rule.factor));
  }
  return [signal('formula','策略内选股信号','盘中策略',rule.factor,rule.hypothesis)];
}

export function factorDirectory(definitions:ResearchFactorDefinition[], versions:PaperVersion[], assets:Asset[], reports:FactorDiagnosticReport[]) {
  const rows:FactorRow[] = definitions.map(definition => {
    const {namespace,code,version} = definition.identity;
    const report = reports.find(r => r.namespace===namespace && r.version===version && r.analysis.factorCode===code);
    const analysis = report?.analysis;
    let status = '当前样本尚未检验';
    if (analysis) {
      if (analysis.robustness && analysis.robustness.outOfSampleCount >= 20 && !analysis.robustness.outOfSampleDirectionAligned) {
        status = '样本外方向冲突';
      } else {
        status = ({SUPPORTED:'样本支持假设',REFUTED:'样本反驳假设',INCONCLUSIVE:'证据不足'} as const)[analysis.conclusion ?? 'INCONCLUSIVE'];
      }
    }
    return {key:definitionKey(definition),name:definition.name,period:'日频',context:definition.category+' · v'+version,
      definition,report,date:report?.recordedAt,priority:status==='样本反驳假设' || status==='样本外方向冲突' ? -1 : report ? 0 : 4,status,versionIds:[]};
  });
  for (const asset of assets) {
    rows.push({key:'asset/'+asset.id,name:asset.name,period:'五分钟行情',asset,versionIds:asset.versions ?? [],
      context:'冻结因子 · v'+asset.version, status:asset.rankIC != null ? '1 日 Rank IC '+asset.rankIC.toFixed(3) : asset.studies+' 次开发评价',
      date:asset.lastKnowledge,priority:1});
  }
  for (const version of versions) {
    rows.push(...signals(version));
  }
  return rows.sort((a,b)=>a.priority-b.priority || (b.date ?? '').localeCompare(a.date ?? ''));
}
