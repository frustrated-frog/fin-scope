package com.finscope.rpc.quant;

import com.finscope.common.enums.overnight.OvernightMode;
import com.finscope.common.enums.overnight.OvernightStatus;
import com.finscope.domain.marketpulse.IndustryFlowSnapshot;
import com.finscope.domain.quant.overnight.OvernightResearchInput;
import com.finscope.domain.quant.overnight.OvernightAutomationContext;
import com.finscope.domain.quant.overnight.OvernightLedgerPosition;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.net.URI;
import java.time.Instant;
import java.time.LocalDate;
import java.util.Map;
import java.math.BigDecimal;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class PythonOvernightClientTest {
    @Test
    void sendsDatedIndustrySnapshotsAndRequiresAnAcknowledgementForEveryDate() throws Exception {
        var snapshot = new IndustryFlowSnapshot();
        snapshot.setBusinessDate(LocalDate.of(2026, 9, 18));
        snapshot.setCalculatedAt(snapshot.getBusinessDate().atTime(16, 21));
        snapshot.getNetInflow().put("881123", -300D);
        var http = mock(FinanceHttpClient.class);
        var client = new PythonOvernightClient();
        ReflectionTestUtils.setField(client, "http", http);
        ReflectionTestUtils.setField(client, "baseUrl", "http://localhost:8000");
        when(http.postJson(anyString(), any(), anyString(), anyMap(), eq(10000))).thenAnswer(call -> {
            assertTrue(call.getArgument(1).toString().endsWith("/automation/industry-flows"));
            var body = new ObjectMapper().readTree((String) call.getArgument(2)).get(0);
            assertEquals("2026-09-18", body.get("businessDate").asText());
            assertEquals(-300D, body.get("netInflow").get("881123").asDouble());
            return new FinanceHttpResponse(200, "{\"processed\":1}", Instant.now(), "test");
        }).thenReturn(new FinanceHttpResponse(200, "{}", Instant.now(), "test"));
        client.syncIndustryFlows(List.of(snapshot));
        assertThrows(ProviderContractException.class, () -> client.syncIndustryFlows(List.of(snapshot)));
    }

    @Test
    void readsAndSettlesArchivesLargerThanDefaultHttpLimit() throws Exception {
        var server = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
        String payload = "[" + " ".repeat(3 * 1024 * 1024) + "]";
        byte[] bytes = payload.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        server.createContext("/v1/quant/overnight/", exchange -> {
            exchange.getRequestBody().readAllBytes();
            exchange.sendResponseHeaders(200, bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
        try {
            var http = new com.finscope.rpc.marketintel.JdkFinanceHttpClient();
            var client = new PythonOvernightClient();
            String base = "http://127.0.0.1:" + server.getAddress().getPort();
            ReflectionTestUtils.setField(client, "http", http);
            ReflectionTestUtils.setField(client, "baseUrl", base);
            ReflectionTestUtils.setField(client, "timeoutMs", 30000);
            assertThrows(ProviderContractException.class,
                    () -> http.get("PYTHON_OVERNIGHT", URI.create(base + "/v1/quant/overnight/history"), Map.of()));
            assertTrue(client.history(false).isEmpty());
            assertTrue(client.history(true).isEmpty());
        } finally {
            server.stop(0);
        }
    }

    @Test
    void synchronizesLedgerDatesAndCostsWithoutSendingValuationFields() throws Exception {
        var context = new OvernightAutomationContext();
        context.setEnabled(true);
        context.setCandidateLimit(6);
        var position = new OvernightLedgerPosition();
        position.setInstrumentCode("605058.SH");
        position.setQuantity(new BigDecimal("100"));
        position.setAverageCost(new BigDecimal("20.50"));
        position.setOpenedOn(LocalDate.of(2026, 9, 21));
        context.setPositions(List.of(position));
        var http = mock(FinanceHttpClient.class);
        when(http.postJson(anyString(), any(), anyString(), anyMap(), eq(10000)))
                .thenAnswer(invocation -> {
                    assertTrue(invocation.getArgument(1).toString().endsWith("/v1/quant/overnight/automation/context"));
                    var body = new ObjectMapper().readTree((String) invocation.getArgument(2));
                    assertEquals("2026-09-21", body.path("positions").get(0).path("openedOn").asText());
                    assertEquals(20.5, body.path("positions").get(0).path("averageCost").asDouble());
                    assertFalse(body.path("positions").get(0).has("lastPrice"));
                    return new FinanceHttpResponse(200, "{\"receivedAt\":\"2026-09-21T15:10:00\"}", Instant.now(), "test");
                });
        var client = new PythonOvernightClient();
        ReflectionTestUtils.setField(client, "http", http);
        ReflectionTestUtils.setField(client, "baseUrl", "http://localhost:8000");
        client.syncAutomationContext(context);
        when(http.postJson(anyString(), any(), anyString(), anyMap(), eq(10000)))
                .thenReturn(new FinanceHttpResponse(503, "{}", Instant.now(), "test"));
        assertThrows(ProviderContractException.class, () -> client.syncAutomationContext(context));
    }

    @Test
    void mapsBlockedStateAndRejectsMismatchedMode() {
        var input = new OvernightResearchInput();
        input.setMode(OvernightMode.TAIL_ENTRY);
        input.setInstrumentCode("605058.SH");
        input.setSignalDate(LocalDate.of(2026, 9, 16));
        input.setCutoff("14:30");
        var client = client("TAIL_ENTRY");
        assertEquals(OvernightStatus.DATA_UNAVAILABLE, client.generate(input).getStatus());
        assertThrows(ProviderContractException.class, () -> client("AFTER_CLOSE_HOLDING").generate(input));
    }

    private PythonOvernightClient client(String mode) {
        return client(mode, "overnight-local-v1");
    }

    @Test
    void preservesSharedTrainingAndForwardValidationState() throws Exception {
        var http = mock(FinanceHttpClient.class);
        when(http.get(anyString(), any(), anyMap(), eq(8 * 1024 * 1024), anyInt())).thenReturn(new FinanceHttpResponse(200,
                "{\"enabled\":true,\"jobs\":[],\"joint\":{\"protocol\":\"overnight-joint-v1\","
                    + "\"poolSize\":120,\"readySymbols\":23,\"forward\":{\"requiredDays\":60,\"groups\":[]}}}",
                Instant.now(), "test"));
        var client = new PythonOvernightClient();
        ReflectionTestUtils.setField(client, "http", http);
        ReflectionTestUtils.setField(client, "baseUrl", "http://localhost:8000");
        var state = client.automationState(false, false);
        assertEquals("overnight-joint-v1", state.getJoint().get("protocol"));
        assertEquals(120, state.getJoint().get("poolSize"));
        assertEquals(Map.of("requiredDays", 60, "groups", List.of()), state.getJoint().get("forward"));
    }

    @Test
    void preservesSelectionDenominatorsAndAlignedInputCoverage() throws Exception {
        var http = mock(FinanceHttpClient.class);
        String payload = """
                {"enabled":true,"jobs":[],"joint":{
                  "selectionForward":{"protocol":"overnight-same-day-selection-v1","groups":[{
                    "scheduledCount":9,"pairedCount":5,"sameDaySelection":{
                      "dayCount":0,"matchedCandidates":{"precision":{"INDEX":null}}}}]},
                  "contextSnapshots":[{"relativeStrength":{
                    "capturedIndices":2,"expectedIndices":3,"pairedSymbols":0}}]}}
                """;
        when(http.get(anyString(), any(), anyMap(), eq(8 * 1024 * 1024), anyInt())).thenReturn(
                new FinanceHttpResponse(200, payload, Instant.now(), "test"));
        var client = new PythonOvernightClient();
        ReflectionTestUtils.setField(client, "http", http);
        ReflectionTestUtils.setField(client, "baseUrl", "http://localhost:8000");
        var state = new ObjectMapper().valueToTree(client.automationState(false, false));
        var result = state.path("joint").path("selectionForward").path("groups").get(0);
        assertEquals(9, result.path("scheduledCount").asInt());
        assertEquals(5, result.path("pairedCount").asInt());
        assertTrue(result.path("sameDaySelection").path("matchedCandidates").path("precision").path("INDEX").isNull());
        assertEquals(2, state.path("joint").path("contextSnapshots").get(0)
                .path("relativeStrength").path("capturedIndices").asInt());
    }

    @Test
    void acceptsCalibratedVersionAndPreservesItsEvidenceButRejectsUnknownVersions() {
        var input = new OvernightResearchInput();
        input.setMode(OvernightMode.TAIL_ENTRY);
        input.setInstrumentCode("605058.SH");
        input.setSignalDate(LocalDate.of(2026, 9, 16));
        input.setCutoff("14:30");
        var report = client("TAIL_ENTRY", "overnight-local-v3-calibrated").generate(input);
        assertEquals("overnight-local-v3-calibrated", report.getModelVersion());
        assertEquals("overnight-local-v4-evidence-gated",
                client("TAIL_ENTRY", "overnight-local-v4-evidence-gated").generate(input).getModelVersion());
        assertEquals("overnight-v5-shared-evidence",
                client("TAIL_ENTRY", "overnight-v5-shared-evidence").generate(input).getModelVersion());
        assertEquals("overnight-v6-decision-direction",
                client("TAIL_ENTRY", "overnight-v6-decision-direction").generate(input).getModelVersion());
        assertEquals(20, report.getTargets().get(0).get("calibrationCount"));
        assertEquals(Map.of("status", "BASELINE_NOT_BEATEN"), report.getTargets().get(0).get("reliability"));
        assertEquals("SHADOW", report.getJointResearch().get("status"));
        assertEquals("NEXT_SESSION_CLOSE_VS_SIGNAL_CLOSE", report.getCloseDirection().get("target"));
        assertEquals(0.58, report.getCloseDirection().get("upProbability"));
        assertEquals(Map.of("status", "SHADOW", "upProbability", 0.62), report.getCloseDirection().get("challenger"));
        assertThrows(ProviderContractException.class, () -> client("TAIL_ENTRY", "unknown").generate(input));
    }

    private PythonOvernightClient client(String mode, String version) {
        var client = new PythonOvernightClient();
        FinanceHttpClient http = new FinanceHttpClient() {
            @Override
            public FinanceHttpResponse get(String code, URI uri, Map<String, String> headers) {
                throw new UnsupportedOperationException();
            }
            @Override
            public FinanceHttpResponse postJson(String code, URI uri, String body,
                                                Map<String, String> headers, int timeout) {
                assertTrue(body.contains("\"signalDate\":\"2026-09-16\""));
                assertTrue(uri.toString().endsWith("/v1/quant/overnight/generate"));
                String response = "{\"mode\":\"" + mode + "\",\"status\":\"DATA_UNAVAILABLE\","
                        + "\"instrumentCode\":\"605058.SH\",\"signalDate\":\"2026-09-16\",\"cutoff\":\"14:30\","
                        + "\"modelVersion\":\"" + version + "\",\"dataThrough\":\"2026-09-16T14:30:00\","
                        + "\"inputFingerprint\":\"" + "a".repeat(64) + "\",\"evidenceKind\":\"RETROSPECTIVE\","
                        + "\"targets\":[{\"target\":\"OPEN\",\"calibrationCount\":20,"
                        + "\"reliability\":{\"status\":\"BASELINE_NOT_BEATEN\"}}],\"warnings\":[],"
                        + "\"jointResearch\":{\"status\":\"SHADOW\",\"protocol\":\"overnight-joint-v1\"},"
                        + "\"closeDirection\":{\"status\":\"SHADOW\",\"target\":\"NEXT_SESSION_CLOSE_VS_SIGNAL_CLOSE\","
                        + "\"upProbability\":0.58,\"challenger\":{\"status\":\"SHADOW\",\"upProbability\":0.62}}}";
                return new FinanceHttpResponse(200, response, Instant.now(), "test");
            }
        };
        ReflectionTestUtils.setField(client, "http", http);
        ReflectionTestUtils.setField(client, "baseUrl", "http://localhost:8000");
        ReflectionTestUtils.setField(client, "timeoutMs", 30000);
        return client;
    }
}
