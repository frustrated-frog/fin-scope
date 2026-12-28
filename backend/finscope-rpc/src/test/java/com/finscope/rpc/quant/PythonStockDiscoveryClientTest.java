package com.finscope.rpc.quant;

import com.finscope.common.enums.quant.StockDiscoveryArchiveStatus;
import com.finscope.domain.quant.discovery.StockDiscoveryArchiveSummary;
import com.finscope.domain.quant.discovery.StockDiscoveryReport;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import org.junit.jupiter.api.Test;

import java.net.URI;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class PythonStockDiscoveryClientTest {
    @Test
    void readsOnlyTheDatedArchiveSummaryAndRejectsMismatchedOrIncompleteEvidence() {
        String available = """
                {"status":"AVAILABLE","asOfDate":"2026-12-28","retrievedAt":"2026-12-28T18:23:33.427353",
                 "policyVersion":"v1","budget":6000,"quantifiedCount":316,"deepReviewCount":15,"finalCount":0}
                """;
        AtomicReference<String> body = new AtomicReference<>(available);
        FinanceHttpClient http = (code, uri, headers) -> {
            assertEquals("http://localhost:8000/v1/quant/stock-discoveries/2026-12-28/archive-summary", uri.toString());
            return new FinanceHttpResponse(200, body.get(), Instant.now(), "hash");
        };
        PythonStockDiscoveryClient client = new PythonStockDiscoveryClient("http://localhost:8000/", http, 900000);
        LocalDate day = LocalDate.of(2026, 12, 28);
        StockDiscoveryArchiveSummary summary = client.archiveSummary(day);
        assertEquals(StockDiscoveryArchiveStatus.AVAILABLE, summary.getStatus());
        assertEquals(316, summary.getQuantifiedCount());
        assertEquals(15, summary.getDeepReviewCount());
        assertEquals(0, summary.getFinalCount());
        body.set("{\"status\":\"MISSING\",\"asOfDate\":\"2026-12-28\"}");
        assertEquals(StockDiscoveryArchiveStatus.MISSING, client.archiveSummary(day).getStatus());

        for (String invalid : List.of(available.replace("12-28", "12-25"),
                available.replace("AVAILABLE", "MISSING"), available.replace("AVAILABLE", "UNKNOWN"),
                available.replace("316", "14"), available.replace("316", "316.5"),
                available.replace("18:23:33", "invalid"), available.replace(",\"finalCount\":0", ""))) {
            body.set(invalid);
            assertEquals("SCHEMA_DRIFT", assertThrows(ProviderContractException.class,
                    () -> client.archiveSummary(day)).getErrorType());
        }
    }

    @Test
    void distinguishesUnavailableArchiveFromAMissingFile() {
        FinanceHttpClient http = (code, uri, headers) -> new FinanceHttpResponse(503, "", Instant.now(), "hash");
        PythonStockDiscoveryClient client = new PythonStockDiscoveryClient("http://localhost:8000", http, 900000);
        assertEquals("UPSTREAM_ERROR", assertThrows(ProviderContractException.class,
                () -> client.archiveSummary(LocalDate.of(2026, 12, 28))).getErrorType());
    }

    @Test
    void acceptsLargeBoundedDiscoveryReportWithoutRaisingOtherResponseLimits() throws Exception {
        var server = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress(0), 0);
        byte[] response = (payload() + " ".repeat(2 * 1024 * 1024))
                .getBytes(java.nio.charset.StandardCharsets.UTF_8);
        server.createContext("/v1/quant/stock-discoveries", exchange -> {
            exchange.sendResponseHeaders(200, response.length);
            exchange.getResponseBody().write(response);
            exchange.close();
        });
        server.start();
        try {
            String url = "http://127.0.0.1:" + server.getAddress().getPort();
            var http = new com.finscope.rpc.marketintel.JdkFinanceHttpClient(1000, 3000, 2 * 1024 * 1024);
            var report = new PythonStockDiscoveryClient(url, http, 3000)
                    .discover(LocalDate.of(2026, 8, 14), 6000d, "stock-discovery-v2");
            assertEquals(2, report.getFinalCount());
            assertThrows(ProviderContractException.class, () -> http.postJson("OTHER",
                    URI.create(url + "/v1/quant/stock-discoveries"), "{}", Map.of(), 3000));
        } finally {
            server.stop(0);
        }
    }

    @Test
    void postsBoundedAutomaticDiscoveryRequestAndMapsSummary() {
        AtomicReference<String> body = new AtomicReference<String>();
        AtomicInteger timeout = new AtomicInteger();
        FinanceHttpClient http = new FinanceHttpClient() {
            @Override
            public FinanceHttpResponse get(String providerCode, URI uri, Map<String, String> headers) {
                throw new UnsupportedOperationException();
            }

            @Override
            public FinanceHttpResponse postJson(String providerCode, URI uri, String request,
                                                Map<String, String> headers, int requestTimeoutMs) {
                body.set(request);
                timeout.set(requestTimeoutMs);
                return new FinanceHttpResponse(200, payload(), Instant.now(), "hash");
            }
        };

        StockDiscoveryReport report = new PythonStockDiscoveryClient(
                "http://127.0.0.1:8000", http, 900_000)
                .discover(LocalDate.of(2026, 8, 14), 6000d, "stock-discovery-v2");

        assertEquals(1200, report.getJointTraining().get("trainingUniverseCount"));
        assertEquals("MARKET_RESIDUAL", report.getJointTraining().get("rankingTarget"));
        assertEquals(900_000, timeout.get());
        assertEquals(true, body.get().contains("\"deepLimit\":15"));
        assertEquals("2026-08-14", report.getAsOfDate());
        assertEquals(2, report.getFinalCount());
        assertEquals(2, report.getRelativeCandidates().size());
        assertEquals("TONGHUASHUN", report.getSourceFamily());
    }

    @Test
    void rejectsMismatchedFinalCount() {
        FinanceHttpClient http = new FinanceHttpClient() {
            @Override
            public FinanceHttpResponse get(String providerCode, URI uri, Map<String, String> headers) {
                throw new UnsupportedOperationException();
            }

            @Override
            public FinanceHttpResponse postJson(String providerCode, URI uri, String request,
                                                Map<String, String> headers, int requestTimeoutMs) {
                return new FinanceHttpResponse(200,
                        payload().replace("\"final_count\":2", "\"final_count\":5"),
                        Instant.now(), "hash");
            }
        };

        assertThrows(ProviderContractException.class, () -> new PythonStockDiscoveryClient(
                "http://127.0.0.1:8000", http, 900_000)
                .discover(LocalDate.of(2026, 8, 14), 6000d, "stock-discovery-v2"));
    }

    @Test
    void rejectsMalformedDatesAndNonHexFingerprints() {
        assertContractRejected(payload().replace("2026-08-14", "2026-8-14"));
        assertContractRejected(payload().replace(
                "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"));
    }

    @Test
    void rejectsFinalCandidateThatDidNotPassTheDeepGate() {
        assertContractRejected(payload().replace("\"qualified\":true", "\"qualified\":false"));
    }

    @Test
    void rejectsNonTonghuashunRankingAuthority() {
        assertContractRejected(payload().replace(
                "\"source_family\":\"TONGHUASHUN\"",
                "\"source_family\":\"EASTMONEY\""));
    }

    @Test
    void rejectsInconsistentTradingScopeFunnel() {
        assertContractRejected(payload().replace(
                "\"scope_excluded_count\":2",
                "\"scope_excluded_count\":1"));
    }

    private void assertContractRejected(String responseBody) {
        FinanceHttpClient http = new FinanceHttpClient() {
            @Override
            public FinanceHttpResponse get(String providerCode, URI uri, Map<String, String> headers) {
                throw new UnsupportedOperationException();
            }

            @Override
            public FinanceHttpResponse postJson(String providerCode, URI uri, String request,
                                                Map<String, String> headers, int requestTimeoutMs) {
                return new FinanceHttpResponse(200, responseBody, Instant.now(), "hash");
            }
        };
        assertThrows(ProviderContractException.class, () -> new PythonStockDiscoveryClient(
                "http://127.0.0.1:8000", http, 900_000)
                .discover(LocalDate.of(2026, 8, 14), 6000d, "stock-discovery-v2"));
    }

    @Test
    void mapsEventResearchWithoutRequiringHotSectors() throws Exception {
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var node = (com.fasterxml.jackson.databind.node.ObjectNode) mapper.readTree(payload());
        node.put("source_family", "EASTMONEY_EVENTS");
        node.put("source_code", "EVENT_ONLY");
        node.put("quality_status", "PARTIAL_FRESH");
        node.putArray("sectors");
        node.putObject("discovery_audit").put("event_count", 1);
        node.putArray("strength_watchlist").addObject().put("code", "605058");
        FinanceHttpClient http = new FinanceHttpClient() {
            @Override
            public FinanceHttpResponse get(String providerCode, URI uri, Map<String, String> headers) {
                throw new UnsupportedOperationException();
            }

            @Override
            public FinanceHttpResponse postJson(String providerCode, URI uri, String body,
                                                 Map<String, String> headers, int timeoutMs, int maxBytes) {
                return new FinanceHttpResponse(200, node.toString(), Instant.now(), "hash");
            }
        };
        var report = new PythonStockDiscoveryClient("http://localhost:8001", http, 3000)
                .discover(LocalDate.of(2026, 8, 14), 6000, "stock-discovery-v2");
        assertEquals(1, report.getDiscoveryAudit().get("event_count"));
        assertEquals("605058", report.getStrengthWatchlist().get(0).get("code"));
    }

    private String payload() {
        return "{\"joint_training\":{\"trainingUniverseCount\":1200,\"rankingTarget\":\"MARKET_RESIDUAL\"},\"schema_version\":\"1.0.0\",\"policy_version\":\"stock-discovery-v2\","
                + "\"as_of_date\":\"2026-08-14\",\"source_code\":\"THS\",\"source_family\":\"TONGHUASHUN\","
                + "\"quality_status\":\"FRESH_PRIMARY\",\"retrieved_at\":\"2026-08-14T15:35:00\","
                + "\"data_fingerprint\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\","
                + "\"budget\":6000,\"constituent_source_families\":[\"TONGHUASHUN\"],"
                + "\"constituent_quality_status\":\"COMPLETE\",\"sectors\":[{\"code\":\"881125\","
                + "\"name\":\"机器人\",\"category\":\"INDUSTRY\",\"source_code\":\"THS\","
                + "\"source_family\":\"TONGHUASHUN\",\"period\":\"1D\",\"source_rank\":1,"
                + "\"expected_constituent_count\":4,\"resolved_constituent_count\":4,"
                + "\"constituent_source_family\":\"TONGHUASHUN\","
                + "\"constituent_quality_status\":\"COMPLETE\",\"constituent_coverage\":1.0,"
                + "\"retrieved_at\":\"2026-08-14T15:35:00\"}],"
                + "\"candidates\":[{\"code\":\"000001\"},{\"code\":\"600001\"}],"
                + "\"deep_evidence\":[{\"code\":\"000001\"},{\"code\":\"600001\"}],"
                + "\"relative_candidates\":[{\"code\":\"000001\",\"relative_rank\":1,"
                + "\"relative_score\":0.72,\"research_tier\":\"ACTIONABLE\"},{"
                + "\"code\":\"600001\",\"relative_rank\":2,\"relative_score\":0.64,"
                + "\"research_tier\":\"CONDITIONAL\"}],"
                + "\"final_candidates\":[{\"code\":\"000001\",\"final_rank\":1,"
                + "\"qualified\":true,\"health_status\":\"HEALTHY\",\"conclusion\":\"ROBUST\","
                + "\"calibrated_probability\":0.64,\"probability_lower_bound\":0.55,"
                + "\"evidence\":[\"locked test\"],\"risks\":[],\"forecast_report\":{}},{"
                + "\"code\":\"600001\",\"final_rank\":2,\"qualified\":true,"
                + "\"health_status\":\"HEALTHY\",\"conclusion\":\"CONDITIONALLY_EFFECTIVE\","
                + "\"calibrated_probability\":0.61,\"probability_lower_bound\":0.53,"
                + "\"evidence\":[\"locked test\"],\"risks\":[],\"forecast_report\":{}}],"
                + "\"funnel\":{\"raw_constituent_count\":4,\"scope_excluded_count\":2,"
                + "\"star_market_excluded_count\":1,\"beijing_market_excluded_count\":1,"
                + "\"unsupported_scope_excluded_count\":0,\"constituent_count\":2,\"admitted_count\":2,"
                + "\"quantified_count\":2,\"deep_review_count\":2,\"final_count\":2},"
                + "\"warnings\":[],\"duration_ms\":12000}";
    }
}
