package com.finscope.service.discoveries;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.DiscoveryTopic.Story;
import com.finscope.rpc.discoveries.IndustryHistoryClient;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.Executor;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@SpringJUnitConfig({IndustryHistoryService.class, IndustryHistoryClient.class, IndustryArchive.class, ObjectMapper.class})
class IndustryHistoryTest {
    @TempDir
    static Path root;
    @MockBean
    private FinanceHttpClient http;
    @MockBean
    private DiscoveryRepository evidence;
    @MockBean
    private Executor quoteTaskExecutor;
    @Resource
    private IndustryHistoryClient client;
    @Resource
    private IndustryHistoryService service;
    @Resource
    private IndustryArchive archive;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("finscope.data-root", () -> root.toString());
        registry.add("finscope.discoveries.futures-url", () -> "https://example.org/?symbol=");
        registry.add("finscope.discoveries.indicators-url", () -> "https://example.org/industry");
    }

    private FinanceHttpResponse response(String body) {
        return new FinanceHttpResponse(200, body, null, null);
    }

    @Test
    void capsHistoryAtCompletedDaysAndRetainsLastGoodIndependentSeries() throws Exception {
        var now = LocalDateTime.parse("2026-12-16T13:00");
        when(http.get(eq("SINA_FUTURES"), any(), anyMap(), anyInt(), anyInt())).thenReturn(response("""
                var _x=([{"d":"2026-12-14","c":"0"},{"d":"2026-12-15","c":"90000","v":"5"},
                {"d":"2026-12-16","c":"1"}]);
                """));
        when(http.get(eq("EASTMONEY_INDUSTRY"), any(), anyMap(), anyInt(), anyInt())).thenReturn(response("""
                {"result":{"data":[{"TRADE_DATE":"2026-12-15 00:00:00","SECURITY_CODE":"CU","ON_WARRANT_NUM":0}]}}
                """));
        var stored = new TreeMap<LocalDate, Double>();
        for (int i = 1; i <= 502; i++) {
            stored.put(now.toLocalDate().minusDays(i), 123d);
        }
        archive.save(IndustryIndicator.COPPER, stored);
        service.refresh(now);
        var rows = service.history().series();
        assertEquals(7, rows.size());
        assertEquals(500, rows.get(1).values().size());
        assertEquals(123d, rows.get(1).values().get("2026-12-15"));
        assertEquals(Map.of("2026-12-15", 90000d), rows.getFirst().values());
        assertEquals(Map.of("2026-12-15", 0d), rows.getLast().values());
        assertTrue(service.history().unavailable().contains("lc"));
        service.refresh(now.plusMinutes(15));
        service.refresh(now.plusHours(1));
        verify(http, times(5)).get(eq("SINA_FUTURES"), any(), anyMap(), anyInt(), anyInt());
        reset(http);
        when(http.get(any(), any(), anyMap(), anyInt(), anyInt())).thenReturn(response("bad"));
        service.refresh(now.plusDays(1));
        assertEquals(12, service.history().unavailable().size());
        assertEquals(rows, archive.history());
    }

    @Test
    void rejectsConflictingDatesAndFiltersMissingFreightUnits() throws Exception {
        when(http.get(any(), any(), anyMap(), anyInt(), anyInt())).thenReturn(response("""
                var _x=([{"d":"2026-12-14","c":"4"},{"d":"2026-12-14","c":"5"}]);
                """), response("""
                {"result":{"data":[{"INDICATOR_ID":"EMI00107664","REPORT_DATE":"2026-12-14","INDICATOR_VALUE":null},
                {"INDICATOR_ID":"EMI00107664","REPORT_DATE":"2026-12-15","INDICATOR_VALUE":3223}]}}
                """));
        LocalDate through = LocalDate.parse("2026-12-15");
        assertThrows(ExternalServiceException.class, () -> client.load(IndustryIndicator.COPPER, through));
        assertEquals(Map.of(through, 3223d), client.load(IndustryIndicator.BDI, through));
    }

    @Test
    void pruneDoesNotEraseReadingsOrInventNewsVolume() {
        var recent = new Story("2026-12-15T17:10", "伦铜库存减少20吨", "铜库存减少20吨", "源", null);
        var old = new Story("2026-12-15T16:10", "伦铜库存增加10吨", "铜库存增加10吨", "源", null);
        for (var row : List.of(old, recent, recent, old)) {
            archive.saveReadings(TopicDigest.collect(List.of(row), false).topics());
        }
        var digest = TopicDigest.collect(List.of(), false, archive.readings());
        assertTrue(digest.totals().isEmpty());
        var readings = digest.topics().getFirst().readings();
        assertEquals(1, readings.size());
        assertEquals(-20, readings.getFirst().value());
        assertEquals(recent, readings.getFirst().story());
    }
}
