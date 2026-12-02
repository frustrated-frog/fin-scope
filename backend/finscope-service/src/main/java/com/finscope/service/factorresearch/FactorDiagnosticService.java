package com.finscope.service.factorresearch;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.BizErrorCode;
import com.finscope.common.exception.BusinessException;
import com.finscope.dao.factorresearch.FactorDiagnosticRepository;
import com.finscope.domain.factorresearch.FactorDiagnosticReport;
import com.finscope.domain.factorresearch.FactorIdentity;
import com.finscope.domain.quant.factor.FactorAnalysis;
import com.finscope.rpc.llm.LlmChatClient;
import com.finscope.rpc.quant.PythonPaperClient;
import com.finscope.service.quant.data.QuantDatasetService;
import com.finscope.service.quant.factor.DatasetFactorAnalysisService;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.Instant;
import java.util.List;
import java.util.Map;

@Service
public class FactorDiagnosticService {
    @Resource private FactorDiagnosticRepository reports;
    @Resource private DatasetFactorAnalysisService diagnostics;
    @Resource private QuantDatasetService datasets;
    @Resource private FactorProviderRegistry providers;
    @Resource private PythonPaperClient paper;
    @Resource(name = "quantDecisionClient")
    private LlmChatClient llm;
    private final ObjectMapper mapper = new ObjectMapper();

    public FactorDiagnosticReport evaluate(long datasetId, String code) {
        FactorAnalysis analysis = diagnostics.analyze(datasetId, code);
        FactorIdentity identity = providers.identity(code);
        FactorDiagnosticReport report = new FactorDiagnosticReport(identity.getNamespace(), identity.getVersion(),
                Instant.now().toString(), analysis);
        reports.save(report);
        return report;
    }

    public List<FactorDiagnosticReport> list(long datasetId) {
        return reports.list(datasetId, datasets.get(datasetId).getFingerprint());
    }

    public String dailyLesson(long datasetId, String code, int days) {
        FactorIdentity identity = providers.identity(code);
        var dataset = datasets.get(datasetId);
        var report = reports.list(datasetId, dataset.getFingerprint()).stream()
                .filter(r -> r.namespace().equals(identity.getNamespace()) && r.version().equals(identity.getVersion())
                        && r.analysis().getFactorCode().equals(code)).findFirst()
                .orElseThrow(() -> new BusinessException(BizErrorCode.FACTOR_REPORT_NOT_FOUND));
        var analysis = report.analysis();
        var horizon = analysis.getHorizons().stream().filter(h -> h.getHorizonDays() == days).findFirst()
                .orElseThrow(() -> new BusinessException(BizErrorCode.FACTOR_REPORT_NOT_FOUND));
        return explain(Map.of("factor", code, "dataset", dataset.getName(), "dataKind", dataset.getDataKind(),
                "holdingPeriod", horizon, "overallVerdict", analysis.getConclusion(), "researchDirection", analysis.getResearchDirection()));
    }

    public String frozenLesson(String id, long job, int candidate, String horizon) {
        JsonNode factor = paper.factor(id);
        for (JsonNode study : factor.path("studies")) {
            JsonNode evidence = study.path("report").path("horizons").path(horizon);
            if (study.path("job").asLong() == job && study.path("candidate").asInt() == candidate && evidence.isObject()) {
                return explain(Map.of("factor", factor.path("name"), "period", horizon, "developmentEvidence", evidence,
                        "dataThrough", study.path("knowledgeThrough")));
            }
        }
        throw new BusinessException(BizErrorCode.FACTOR_REPORT_NOT_FOUND);
    }

    private String explain(Object evidence) {
        if (!llm.isConfigured()) {
            throw new BusinessException(BizErrorCode.EXPERIMENT_AGENT_NOT_CONFIGURED);
        }
        try {
            String lesson = llm.complete("你是因子研究助教。只根据提供的检验数字，用三句中文解释从低分到高分的收益变化、样本局限和下一项验证。"
                    + "只讨论给定持有期。区分虚拟样本与市场证据，分组收益与策略扣费收益。无数据时说明缺失，不作交易建议或补造数值。",
                    mapper.writeValueAsString(evidence), 30000, 600);
            if (lesson == null || lesson.isBlank()) {
                throw new IllegalStateException("模型返回空解读");
            }
            return lesson.strip();
        } catch (Exception error) {
            throw new BusinessException(BizErrorCode.FACTOR_LESSON_FAILED, error);
        }
    }
}
