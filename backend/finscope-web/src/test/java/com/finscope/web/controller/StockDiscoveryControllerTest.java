package com.finscope.web.controller;

import com.finscope.common.enums.quant.StockDiscoveryArchiveStatus;
import com.finscope.domain.quant.discovery.StockDiscoveryArchiveSummary;
import com.finscope.domain.quant.discovery.StockDiscoveryRun;
import com.finscope.domain.quant.discovery.StockDiscoveryAccuracyReport;
import com.finscope.service.quant.discovery.StockDiscoveryOutcomeService;
import com.finscope.service.quant.discovery.StockDiscoveryService;
import com.finscope.service.quant.discovery.StockDiscoveryCalendarService;
import com.finscope.web.config.CorsConfig;
import com.finscope.web.config.FinScopeProperties;
import com.finscope.web.handler.ApiExceptionHandler;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.servlet.MockMvc;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.Collections;
import java.util.List;

import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(StockDiscoveryController.class)
@Import({ApiExceptionHandler.class, FinScopeProperties.class, CorsConfig.class})
class StockDiscoveryControllerTest {
    @Autowired
    private MockMvc mvc;
    @MockBean
    private StockDiscoveryService service;
    @MockBean
    private StockDiscoveryOutcomeService outcomeService;
    @MockBean
    private StockDiscoveryCalendarService calendar;

    @BeforeEach
    void verifiedSchedule() {
        when(calendar.nextScheduledAt(org.mockito.ArgumentMatchers.any())).thenReturn("2026-10-08T15:30+08:00");
    }

    @Test
    void returnsDatedArchiveSummaryWithoutCandidateLists() throws Exception {
        StockDiscoveryArchiveSummary summary = new StockDiscoveryArchiveSummary();
        summary.setStatus(StockDiscoveryArchiveStatus.AVAILABLE);
        summary.setAsOfDate("2026-12-28");
        summary.setQuantifiedCount(316);
        summary.setDeepReviewCount(15);
        summary.setFinalCount(0);
        when(service.archiveSummary(8L)).thenReturn(summary);
        mvc.perform(get("/api/quant/stock-discoveries/runs/8/archive-summary"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("AVAILABLE"))
                .andExpect(jsonPath("$.data.asOfDate").value("2026-12-28"))
                .andExpect(jsonPath("$.data.quantifiedCount").value(316))
                .andExpect(jsonPath("$.data.finalCount").value(0))
                .andExpect(jsonPath("$.data.candidates").doesNotExist());
    }

    @Test
    void exhaustedRunDoesNotAdvertiseAnotherRetry() throws Exception {
        StockDiscoveryRun run = new StockDiscoveryRun();
        run.setId(8L);
        run.setStatus("FAILED");
        run.setAttemptCount(3);
        when(service.history(1)).thenReturn(java.util.List.of(run));
        when(service.isRetryPending(run)).thenReturn(false);
        mvc.perform(get("/api/quant/stock-discoveries/status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.retryPending").value(false))
                .andExpect(jsonPath("$.data.attemptCount").value(3));
    }

    @Test
    void exposesRealOutcomeAccuracy() throws Exception {
        StockDiscoveryAccuracyReport report = new StockDiscoveryAccuracyReport();
        report.setSchemaVersion("stock-discovery-evaluation-v1");
        report.setStatus("ACCUMULATING");
        report.setPendingCount(12);
        when(outcomeService.accuracy()).thenReturn(report);

        mvc.perform(get("/api/quant/stock-discoveries/accuracy"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.schemaVersion").value("stock-discovery-evaluation-v1"))
                .andExpect(jsonPath("$.data.status").value("ACCUMULATING"))
                .andExpect(jsonPath("$.data.pendingCount").value(12));
    }

    @Test
    void exposesNextAutomaticScheduleEvenBeforeTheFirstRun() throws Exception {
        when(service.history(1)).thenReturn(Collections.emptyList());

        mvc.perform(get("/api/quant/stock-discoveries/status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("EMPTY"))
                .andExpect(jsonPath("$.data.nextScheduledAt").isString());
    }

    @Test
    void distinguishesDeliveredTaskFromFailedBusinessCalculation() throws Exception {
        StockDiscoveryRun run = new StockDiscoveryRun();
        run.setId(7L);
        run.setBusinessDate(LocalDate.of(2026, 8, 14));
        run.setStatus("FAILED");
        when(service.isRetryPending(run)).thenReturn(true);
        run.setStartedAt(LocalDateTime.of(2026, 8, 14, 15, 31));
        run.setErrorMessage("所有热门板块数据源不可用");
        when(service.history(1)).thenReturn(List.of(run));

        mvc.perform(get("/api/quant/stock-discoveries/status"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.deliveryStatus").value("DELIVERED"))
                .andExpect(jsonPath("$.data.businessStatus").value("FAILED"))
                .andExpect(jsonPath("$.data.retryPending").value(true))
                .andExpect(jsonPath("$.data.errorMessage").value("所有热门板块数据源不可用"));
    }
}
