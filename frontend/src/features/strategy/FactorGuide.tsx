import { useState } from 'react';
import { api } from '../../shared/api/client';
import {
  datasetEvidenceNotice,
  explainFactorAnalysis,
  lifecycleLabel,
  researchDirectionLabel
} from './factorPresentation';
import { QuantDataset, QuantFactorAnalysis, ResearchFactorDefinition } from './quantTypes';
import { FactorEvidenceChart, FactorLesson } from './FactorEvidenceChart';
import { FactorResearchAgentPanel } from './FactorResearchAgentPanel';

interface FactorGuideProps {
  factor: ResearchFactorDefinition;
  selectedDataset?: QuantDataset;
  availableFactors?: Set<string>;
  analysis?: QuantFactorAnalysis;
  busy?: boolean;
  onAnalyze: (code: string) => Promise<boolean> | void;
  researchDraftId?: number;
  addToast?: (message: string, type?: 'success' | 'error' | 'info') => void;
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`;
}

export function FactorGuide({
  factor: selected,
  selectedDataset,
  availableFactors,
  analysis,
  busy,
  onAnalyze,
  researchDraftId,
  addToast = () => undefined
}: FactorGuideProps) {
  const [days, setDays] = useState(1);
  const [lessonBusy, setLessonBusy] = useState(false);
  const [firstLesson, setFirstLesson] = useState('');
  async function evaluateAndExplain() {
    if (!selectedDataset) {
      return;
    }
    setLessonBusy(true);
    try {
      if (await onAnalyze(selected.identity.code)) {
        const text = await api<string>('/api/factor-research/diagnostics/'+encodeURIComponent(selected.identity.code)
          +'/lesson?datasetId='+selectedDataset.id+'&days=1',{method:'POST'});
        setFirstLesson(text);
      }
    } catch (err) {
      addToast(err instanceof Error ? err.message : '检验已保存，AI 解读暂未生成','error');
    } finally {
      setLessonBusy(false);
    }
  }
  const horizon = analysis?.horizons?.find(h => h.horizonDays === days);
  const isDatasetReady = selectedDataset?.status === 'READY';
  const isAvailable = Boolean(availableFactors?.has(selected.identity.code));
  const canAnalyze = Boolean(isDatasetReady && isAvailable);
  const explanation = analysis && selectedDataset
    ? explainFactorAnalysis(analysis, selected.expectedDirection, selectedDataset.dataKind)
    : undefined;

  return <article className="factor-definition">
      <p className="factor-meaning">{selected.plainMeaning}</p>
      <section className="quant-factor-diagnostic" aria-labelledby="factor-diagnostic-title">
        <header>
          <h5 id="factor-diagnostic-title">{analysis ? '样本检验结果' : '当前样本尚未检验'}</h5>
          <div className="factor-actions">
          {(!analysis || lessonBusy) && <button type="button" disabled={!canAnalyze || busy || lessonBusy} onClick={evaluateAndExplain}>
            {lessonBusy ? '检验与解读中…' : '让 AI 检验并解读'}</button>}
          <button
            type="button"
            disabled={!canAnalyze || busy || lessonBusy}
            onClick={() => onAnalyze(selected.identity.code)}
          >{busy ? '正在计算…' : '用当前数据集验证'}</button></div>
        </header>
        {!selectedDataset && <p className="quant-factor-blocker">在上方选择研究样本。若尚无数据集，可在日频实验室建立一个。</p>}
        {selectedDataset && !isDatasetReady && <p className="quant-factor-blocker">当前数据集尚未通过质量门禁。</p>}
        {selectedDataset && isDatasetReady && !availableFactors && <p className="quant-factor-dataset-note">正在核对样本可用字段。</p>}
        {selectedDataset && isDatasetReady && availableFactors && !isAvailable && <p className="quant-factor-blocker">当前数据集没有可计算输入；资金因子需要先冻结资金分区并通过质量门禁。</p>}
        {selectedDataset && <p className="quant-factor-dataset-note">{datasetEvidenceNotice(selectedDataset.dataKind)}</p>}
        {explanation && analysis && <div className="quant-factor-evidence" data-level={explanation.evidenceLevel}>
          {analysis.horizons?.length ? <section className="factor-horizon-chart">
            <label>持有期 <select aria-label="持有期" value={days} onChange={event => setDays(Number(event.target.value))}>
              {analysis.horizons.map(h => <option key={h.horizonDays} value={h.horizonDays}>{h.horizonDays} 个交易日</option>)}
            </select></label>
            <FactorEvidenceChart values={horizon?.groupMeanReturns ?? []}/>
            <small>次日开盘至目标日收盘 · 每日组内等权，再对有效日期取平均 · 费用前</small>
            {horizon?.groupMeanReturns?.length ? <FactorLesson key={analysis.datasetFingerprint+selected.identity.code+days}
              path={'/api/factor-research/diagnostics/'+encodeURIComponent(selected.identity.code)+'/lesson?datasetId='+analysis.datasetId+'&days='+days}/> : null}
          </section> : null}
          {firstLesson && days===1 && <p className="factor-first-lesson"><strong>AI 图表解读</strong>　{firstLesson}</p>}
          <details className="factor-fold"><summary>统计指标与样本覆盖 · 持有 1 日</summary>
          <div className="quant-factor-verdict">
            <span>当前样本描述</span>
            <strong>{explanation.headline}</strong>
            <p>{explanation.detail}</p>
          </div>
          {explanation.robustnessHeadline && <div className="quant-robustness-summary" data-aligned={analysis.robustness?.outOfSampleDirectionAligned}>
            <strong>{explanation.robustnessHeadline}</strong>
            <p>{explanation.robustnessDetail}</p>
          </div>}

          <dl>
            <div><dt>方向对齐 IC</dt><dd>{explanation.directionAdjustedIcMean.toFixed(3)}</dd></div>
            <div><dt>方向一致日占比</dt><dd>{percent(explanation.favorableIcRatio)}</dd></div>
            <div><dt>原始 ICIR</dt><dd>{analysis.icIr.toFixed(2)}</dd></div>
            <div><dt>有效交易日</dt><dd>{analysis.sampleCount}</dd></div>
            {analysis.directionAdjustedCiLower !== undefined && analysis.directionAdjustedCiUpper !== undefined
              ? <div><dt>95% HAC 区间</dt><dd>[{analysis.directionAdjustedCiLower.toFixed(3)}, {analysis.directionAdjustedCiUpper.toFixed(3)}]</dd></div> : null}
            {analysis.minCrossSectionSize !== undefined ? <div><dt>最小横截面</dt><dd>{analysis.minCrossSectionSize} 只</dd></div> : null}
            {analysis.coverageRatio !== undefined ? <div><dt>有效日期覆盖</dt><dd>{percent(analysis.coverageRatio)}</dd></div> : null}
            {analysis.directionAdjustedQuantileSpread !== undefined ? <div><dt>首尾分位差</dt><dd>{percent(analysis.directionAdjustedQuantileSpread)}</dd></div> : null}
            {analysis.directionAdjustedMonotonicity !== undefined ? <div><dt>分位单调性</dt><dd>{analysis.directionAdjustedMonotonicity.toFixed(2)}</dd></div> : null}
          </dl>
          {analysis.evaluationPolicyVersion && <p className="quant-factor-conclusion">评价门禁：{analysis.evaluationPolicyVersion} · {analysis.validationEligible ? '具备结论资格' : '未通过准入'}</p>}
          {analysis.conclusion && <p className="quant-factor-conclusion">研究结论：{analysis.conclusion === 'INCONCLUSIVE' ? '证据不足' : analysis.conclusion === 'SUPPORTED' ? '支持假设' : '反驳假设'}。生命周期不会由本次诊断自动升级。</p>}
          {analysis.caveats?.length ? <ul className="quant-factor-caveats">{analysis.caveats.map(item => <li key={item}>{item}</li>)}</ul> : null}
          </details>
          {analysis.horizons?.length ? <details className="quant-horizon-evidence">
            <summary>多持有期证据</summary>
            <div className="quant-table-wrap"><table>
              <caption>预注册持有期；收益口径为下一交易日开盘至目标日收盘</caption>
              <thead><tr><th>持有期</th><th>方向对齐 IC</th><th>95% HAC 区间</th><th>首尾分位差</th><th>有效日</th></tr></thead>
              <tbody>{analysis.horizons.map(item => <tr key={item.horizonDays}>
                <td>{item.horizonDays} 日</td><td>{item.directionAdjustedIcMean.toFixed(3)}</td>
                <td>[{item.directionAdjustedCiLower.toFixed(3)}, {item.directionAdjustedCiUpper.toFixed(3)}]</td>
                <td>{percent(item.directionAdjustedQuantileSpread)}</td><td>{item.sampleCount}</td>
              </tr>)}</tbody>
            </table></div>
          </details> : null}
          <small>数据集指纹 {analysis.datasetFingerprint.slice(0, 16)}</small>
        </div>}
      </section>
      <details className="factor-fold"><summary>公式、字段与版本</summary>
        <dl>{Object.entries({'计算公式':selected.calculationKey,'日频定义':selected.identity.code+' · v'+selected.identity.version,
          '计算状态':lifecycleLabel(selected.status),'必需字段':selected.requiredFields.join(' · '),'可获得时间':selected.availableAtRule,
          '缺失处理':selected.missingPolicy,'数据来源':selected.sourceType+' · '+selected.sourceRef,'计算版本':selected.calculationVersion
        }).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      </details>
      <details className="factor-fold"><summary>金融原理与失效条件</summary>
        <p>{selected.economicRationale}</p><p>{selected.hypothesis}</p><p>{selected.interpretationBoundary}</p>
        <small>{researchDirectionLabel(selected.expectedDirection)}</small>
      </details>
      <details className="factor-fold"><summary>核对数据与历史研究记录</summary>
      <FactorResearchAgentPanel factor={selected} dataset={selectedDataset} researchDraftId={researchDraftId}
        enabled={canAnalyze} addToast={addToast} /></details>
    </article>;
}
