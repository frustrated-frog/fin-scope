package com.finscope.rpc.quant;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.finscope.domain.marketpulse.IndustryFlowSnapshot;
import com.finscope.domain.quant.overnight.OvernightCapturePlan;
import com.finscope.domain.quant.overnight.OvernightAutomationContext;
import com.finscope.domain.quant.overnight.OvernightAutomationState;
import com.finscope.domain.quant.overnight.OvernightCaptureState;
import com.finscope.domain.quant.overnight.OvernightResearchInput;
import com.finscope.domain.quant.overnight.OvernightResearchReport;
import com.finscope.domain.quant.overnight.OvernightValidationSummary;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;

import java.net.URI;
import java.util.Collections;
import java.util.List;
import java.util.Map;

@Component
public class PythonOvernightClient {
    // Both frozen reports and full model diagnostics can exceed the default 2 MiB.
    private static final int RESEARCH_MAX_BYTES = 8 * 1024 * 1024;
    @Resource
    private FinanceHttpClient http;
    @Value("${finscope.python-market-data.base-url:http://127.0.0.1:8000}")
    private String baseUrl;
    @Value("${finscope.python-market-data.evaluation-timeout-ms:30000}")
    private int timeoutMs;
    @Value("${finscope.python-market-data.ledger-sync-timeout-ms:10000}")
    private int ledgerSyncTimeoutMs = 10000;
    private final ObjectMapper json = new ObjectMapper().registerModule(new JavaTimeModule())
            .disable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS);

    public OvernightResearchReport generate(OvernightResearchInput input) {
        try {
            FinanceHttpResponse response = http.postJson("PYTHON_OVERNIGHT", endpoint("generate"),
                    json.writeValueAsString(input), Collections.emptyMap(), timeoutMs);
            OvernightResearchReport report = json.readValue(response.getBody(), OvernightResearchReport.class);
            validate(report);
            if (!input.getInstrumentCode().equals(report.getInstrumentCode())
                    || !input.getSignalDate().toString().equals(report.getSignalDate())
                    || input.getMode() != report.getMode() || !input.getCutoff().equals(report.getCutoff())) {
                throw new IllegalArgumentException("隔夜预测身份不匹配");
            }
            return report;
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "隔夜研究响应不符合契约", false, error);
        }
    }

    public List<OvernightResearchReport> history(boolean settle) {
        try {
            FinanceHttpResponse response = settle
                    ? http.postJson("PYTHON_OVERNIGHT", endpoint("settle"), "{}", Collections.emptyMap(), timeoutMs, RESEARCH_MAX_BYTES)
                    : http.get("PYTHON_OVERNIGHT", endpoint("history"), Collections.emptyMap(), RESEARCH_MAX_BYTES, timeoutMs);
            List<OvernightResearchReport> reports = json.readValue(response.getBody(),
                    new TypeReference<List<OvernightResearchReport>>() { });
            for (OvernightResearchReport report : reports) {
                validate(report);
            }
            return reports;
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "隔夜研究档案暂不可用", false, error);
        }
    }

    public OvernightCaptureState captureState() {
        return readAudit("capture", OvernightCaptureState.class);
    }

    public OvernightAutomationState automationState(boolean summary, boolean performance) {
        return automationState(summary, performance, true);
    }

    public OvernightAutomationState automationState(boolean summary, boolean performance, boolean includePool) {
        try {
            String query = "";
            if (summary) {
                query = "?summary=true";
            } else if (performance) {
                query = includePool ? "?performance=true" : "?performance=true&includePool=false";
            }
            URI uri = endpoint("automation" + query);
            FinanceHttpResponse response = http.get("PYTHON_OVERNIGHT", uri, Collections.emptyMap(), RESEARCH_MAX_BYTES, timeoutMs);
            return json.readValue(response.getBody(), OvernightAutomationState.class);
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "隔夜研究状态暂不可用", false, error);
        }
    }

    public void syncAutomationContext(OvernightAutomationContext context) {
        try {
            FinanceHttpResponse response = http.postJson("PYTHON_OVERNIGHT", endpoint("automation/context"),
                    json.writeValueAsString(context), Collections.emptyMap(), Math.max(1000, Math.min(15000, ledgerSyncTimeoutMs)));
            if (response.getStatus() != 200 || !json.readTree(response.getBody()).hasNonNull("receivedAt")) {
                throw new ProviderContractException("UPSTREAM_UNAVAILABLE", "隔夜账本同步未确认", true);
            }
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "隔夜账本同步响应不符合契约", false, error);
        }
    }

    public void syncIndustryFlows(List<IndustryFlowSnapshot> snapshots) {
        try {
            FinanceHttpResponse response = http.postJson("PYTHON_OVERNIGHT", endpoint("automation/industry-flows"),
                    json.writeValueAsString(snapshots), Collections.emptyMap(), ledgerSyncTimeoutMs);
            if (response.getStatus() != 200
                    || json.readTree(response.getBody()).path("processed").asInt(-1) != snapshots.size()) {
                throw new ProviderContractException("UPSTREAM_UNAVAILABLE", "行业资金快照同步未确认", true);
            }
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "行业资金快照同步响应不符合契约", false, error);
        }
    }

    public OvernightValidationSummary validation() {
        return readAudit("validation", OvernightValidationSummary.class);
    }

    public OvernightCapturePlan configureCapture(OvernightCapturePlan plan) {
        try {
            String body = json.writeValueAsString(Map.of("enabled", plan.isEnabled(),
                    "instrumentCodes", plan.getInstrumentCodes(), "costBps", plan.getCostBps()));
            FinanceHttpResponse response = http.postJson("PYTHON_OVERNIGHT", endpoint("capture"),
                    body, Collections.emptyMap(), timeoutMs);
            return json.readValue(response.getBody(), OvernightCapturePlan.class);
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "尾盘留档计划保存失败", false, error);
        }
    }

    private <T> T readAudit(String action, Class<T> type) {
        try {
            FinanceHttpResponse response = http.get("PYTHON_OVERNIGHT", endpoint(action), Collections.emptyMap());
            return json.readValue(response.getBody(), type);
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            throw new ProviderContractException("SCHEMA_DRIFT", "隔夜验收信息暂不可用", false, error);
        }
    }

    private URI endpoint(String action) {
        return URI.create(baseUrl.replaceAll("/+$", "") + "/v1/quant/overnight/" + action);
    }

    private void validate(OvernightResearchReport report) {
        if (report == null || report.getMode() == null || report.getStatus() == null
                || report.getEvidenceKind() == null || report.getInstrumentCode() == null
                || report.getSignalDate() == null || report.getDataThrough() == null
                || report.getTargets() == null || report.getWarnings() == null
                || !("overnight-local-v1".equals(report.getModelVersion())
                    || "overnight-local-v2".equals(report.getModelVersion())
                    || "overnight-local-v3-calibrated".equals(report.getModelVersion())
                    || "overnight-local-v4-evidence-gated".equals(report.getModelVersion())
                    || "overnight-v5-shared-evidence".equals(report.getModelVersion())
                    || "overnight-v6-decision-direction".equals(report.getModelVersion()))
                || report.getInputFingerprint() == null
                || !report.getInputFingerprint().matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("隔夜研究缺少日期、版本或审计证据");
        }
    }
}
