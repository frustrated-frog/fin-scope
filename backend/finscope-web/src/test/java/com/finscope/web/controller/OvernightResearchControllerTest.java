package com.finscope.web.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.quant.PythonOvernightClient;
import com.finscope.service.quant.overnight.OvernightResearchService;
import com.finscope.service.strategy.holding.StockAccountService;
import com.finscope.web.config.CorsConfig;
import com.finscope.web.config.FinScopeProperties;
import com.finscope.web.handler.ApiExceptionHandler;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;

import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.when;
import static org.mockito.Mockito.doThrow;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(OvernightResearchController.class)
@Import({ApiExceptionHandler.class, FinScopeProperties.class, CorsConfig.class,
        OvernightResearchService.class, PythonOvernightClient.class})
class OvernightResearchControllerTest {
    @Autowired private MockMvc mvc;
    @MockBean private FinanceHttpClient http;
    @MockBean private StockAccountService accounts;
    private final ObjectMapper json = new ObjectMapper();

    @Test
    void forwardsPerformanceOnlyAndKeepsSummaryLightWhenBothFlagsAreSet() throws Exception {
        when(http.get(anyString(), argThat(uri -> uri != null && "performance=true".equals(uri.getQuery())),
                anyMap(), anyInt(), anyInt())).thenReturn(response("""
                {"jobs":[],"history":{"quantFactorComparison":{"poolAudit":{"groups":[
                    {"risk":{"fusion":{"groups":[{"scope":"UPDATED","paired":2}]}}}
                ]}}}}
                """));
        when(http.get(anyString(), argThat(uri -> uri != null && "summary=true".equals(uri.getQuery())),
                anyMap(), anyInt(), anyInt())).thenReturn(response("{\"jobs\":[],\"enabled\":true}"));
        mvc.perform(get("/api/quant/overnight/automation").param("performance", "true"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.history.quantFactorComparison.poolAudit.groups[0].risk.fusion.groups[0].paired").value(2))
                .andExpect(jsonPath("$.data.history.coverage").doesNotExist());
        mvc.perform(get("/api/quant/overnight/automation").param("summary", "true").param("performance", "true"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.enabled").value(true))
                .andExpect(jsonPath("$.data.history").doesNotExist());
    }

    @Test
    void requestsRankingsWithoutTheOptionalPoolAudit() throws Exception {
        when(http.get(anyString(), argThat(uri -> uri != null
                        && "performance=true&includePool=false".equals(uri.getQuery())),
                anyMap(), anyInt(), anyInt())).thenReturn(response("""
                {"jobs":[],"history":{"quantFactorComparison":{"poolAuditDeferred":true,
                    "shadow":{"forward":{"selection":{"groups":[{"cutoff":"14:45"}]}}}}}}
                """));
        mvc.perform(get("/api/quant/overnight/automation").param("performance", "true").param("includePool", "false"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.history.quantFactorComparison.poolAuditDeferred").value(true))
                .andExpect(jsonPath("$.data.history.quantFactorComparison.shadow.forward.selection.groups[0].cutoff")
                        .value("14:45"))
                .andExpect(jsonPath("$.data.history.quantFactorComparison.poolAudit").doesNotExist());
    }

    @Test
    void readsAndSettlesMixedPythonArchivesThroughTheRealClientAndService() throws Exception {
        ArrayNode reports = fixture();
        ObjectNode legacy = ((ObjectNode) reports.get(1)).deepCopy();
        legacy.put("modelVersion", "overnight-v5-shared-evidence");
        legacy.remove("acquisition");
        reports.add(legacy);
        FinanceHttpResponse response = response(reports.toString());
        when(http.get(anyString(), any(), anyMap(), anyInt(), anyInt())).thenReturn(response);
        when(http.postJson(anyString(), any(), anyString(), anyMap(), anyInt(), anyInt())).thenReturn(response);

        for (var request : new org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder[] {
                get("/api/quant/overnight/history"), post("/api/quant/overnight/settle")}) {
            mvc.perform(request)
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data.length()").value(3))
                    .andExpect(jsonPath("$.data[0].mode").value("AFTER_CLOSE_HOLDING"))
                    .andExpect(jsonPath("$.data[1].mode").value("TAIL_ENTRY"))
                    .andExpect(jsonPath("$.data[1].modelVersion").value("overnight-v6-decision-direction"))
                    .andExpect(jsonPath("$.data[1].acquisition.source").value("SYNTHETIC_FALLBACK"))
                    .andExpect(jsonPath("$.data[1].acquisition.fallbackReasons[0].code").value("TIMEOUT"))
                    .andExpect(jsonPath("$.data[2].modelVersion").value("overnight-v5-shared-evidence"));
        }
    }

    @Test
    void preservesShadowRankingScoresWithoutConvertingThemToProbabilities() throws Exception {
        ArrayNode reports = fixture();
        ObjectNode direction = ((ObjectNode) reports.get(1)).putObject("closeDirection");
        direction.put("upProbability", 0.61);
        ObjectNode ranking = direction.putObject("tailRanking");
        ranking.put("protocol", "overnight-binary-up-ranking-v1");
        ranking.put("status", "SHADOW");
        ranking.put("rankScore", -1.25);
        ranking.put("classifierProbability", 0.55);
        ranking.put("validated", false);
        when(http.get(anyString(), any(), anyMap(), anyInt(), anyInt()))
                .thenReturn(response(reports.toString()));

        mvc.perform(get("/api/quant/overnight/history"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[1].closeDirection.upProbability").value(0.61))
                .andExpect(jsonPath("$.data[1].closeDirection.tailRanking.rankScore").value(-1.25))
                .andExpect(jsonPath("$.data[1].closeDirection.tailRanking.classifierProbability").value(0.55))
                .andExpect(jsonPath("$.data[1].closeDirection.tailRanking.validated").value(false))
                .andExpect(jsonPath("$.data[1].closeDirection.tailRanking.upProbability").doesNotExist());
    }

    @Test
    void preservesIndependentFreshnessForecastsAndTheirTrainingEvidence() throws Exception {
        ArrayNode reports = fixture();
        ObjectNode direction = ((ObjectNode) reports.get(1)).putObject("closeDirection");
        direction.put("upProbability", 0.61);
        ObjectNode fresh = direction.putArray("freshModels").addObject();
        fresh.put("protocol", "overnight-fresh-direction-v1");
        fresh.put("group", "FRESH");
        fresh.put("status", "SHADOW");
        fresh.put("upProbability", 0.49);
        fresh.put("trainingThrough", "2026-11-05T15:00:00");
        fresh.put("legacyTrainingThrough", "2026-09-29T15:00:00");
        fresh.put("validated", false);
        when(http.get(anyString(), any(), anyMap(), anyInt(), anyInt()))
                .thenReturn(response(reports.toString()));

        mvc.perform(get("/api/quant/overnight/history"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[1].closeDirection.upProbability").value(0.61))
                .andExpect(jsonPath("$.data[1].closeDirection.freshModels[0].upProbability").value(0.49))
                .andExpect(jsonPath("$.data[1].closeDirection.freshModels[0].trainingThrough").value("2026-11-05T15:00:00"))
                .andExpect(jsonPath("$.data[1].closeDirection.freshModels[0].legacyTrainingThrough").value("2026-09-29T15:00:00"))
                .andExpect(jsonPath("$.data[1].closeDirection.freshModels[0].validated").value(false));
    }

    @Test
    void generatesThePythonReportWithoutLosingItsDecisionPriceOrProvenance() throws Exception {
        var report = fixture().get(1);
        when(http.postJson(anyString(), any(), anyString(), anyMap(), anyInt()))
                .thenReturn(response(report.toString()));
        mvc.perform(post("/api/quant/overnight/generate").contentType(MediaType.APPLICATION_JSON)
                        .content(report.get("request").toString()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.referencePrice").value(report.get("referencePrice").doubleValue()))
                .andExpect(jsonPath("$.data.inputFingerprint").value(report.get("inputFingerprint").asText()))
                .andExpect(jsonPath("$.data.acquisition.status").value("AVAILABLE"));
    }

    @Test
    void rejectsUnknownVersionsAndMissingAuditEvidenceAsContractErrors() throws Exception {
        for (String field : new String[] {"modelVersion", "inputFingerprint", "status"}) {
            ArrayNode reports = fixture();
            ((ObjectNode) reports.get(0)).put(field, "invalid");
            when(http.get(anyString(), any(), anyMap(), anyInt(), anyInt()))
                    .thenReturn(response(reports.toString()));
            mvc.perform(get("/api/quant/overnight/history"))
                    .andExpect(status().isBadGateway())
                    .andExpect(jsonPath("$.code").value("FS-3003"))
                    .andExpect(jsonPath("$.message").value("外部服务返回数据异常"))
                    .andExpect(jsonPath("$.data").doesNotExist());
        }
    }

    @Test
    void distinguishesTimeoutFromAnUnavailableProviderWithoutLeakingInternalErrors() throws Exception {
        when(http.get(anyString(), any(), anyMap(), anyInt(), anyInt()))
                .thenThrow(new ProviderContractException("TIMEOUT", "private upstream details", true));
        mvc.perform(get("/api/quant/overnight/history"))
                .andExpect(status().isGatewayTimeout())
                .andExpect(jsonPath("$.code").value("FS-3002"))
                .andExpect(jsonPath("$.message").value("外部服务响应超时，请稍后重试"));
        doThrow(new ProviderContractException("CONNECTION_ERROR", "private upstream details", true))
                .when(http).get(anyString(), any(), anyMap(), anyInt(), anyInt());
        mvc.perform(get("/api/quant/overnight/history"))
                .andExpect(status().isBadGateway())
                .andExpect(jsonPath("$.code").value("FS-3001"))
                .andExpect(jsonPath("$.message").value("外部服务暂不可用，请稍后重试"));
    }

    private FinanceHttpResponse response(String body) {
        return new FinanceHttpResponse(200, body, Instant.parse("2026-01-08T07:01:00Z"), "synthetic");
    }

    private ArrayNode fixture() throws Exception {
        Path directory = Path.of("").toAbsolutePath();
        while (directory != null) {
            Path fixture = directory.resolve("test-fixtures/overnight/history-v6.json");
            if (Files.exists(fixture)) {
                return (ArrayNode) json.readTree(Files.readString(fixture));
            }
            directory = directory.getParent();
        }
        throw new IllegalStateException("Missing shared synthetic overnight contract fixture");
    }
}
