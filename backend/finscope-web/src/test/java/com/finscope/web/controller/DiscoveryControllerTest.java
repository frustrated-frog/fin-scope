package com.finscope.web.controller;

import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.domain.discoveries.IndustryHistory;
import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.service.discoveries.IndustryHistoryService;
import com.finscope.rpc.discoveries.IndustrySnapshotClient;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.service.discoveries.DiscoveryService;
import com.finscope.service.discoveries.DiscoveryStudyService;
import com.finscope.web.config.CorsConfig;
import com.finscope.web.config.FinScopeProperties;
import com.finscope.web.handler.ApiExceptionHandler;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.servlet.MockMvc;

import java.util.List;
import java.util.Map;

import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(controllers = DiscoveryController.class, properties = "finscope.discoveries.radar-delay-ms=3600000")
@Import({ApiExceptionHandler.class, FinScopeProperties.class, CorsConfig.class,
        IndustrySnapshotClient.class, DiscoveryService.class})
class DiscoveryControllerTest {
    @Autowired
    private MockMvc mvc;
    @MockBean
    private DiscoveryStudyService studies;
    @MockBean
    private DiscoveryRepository repository;
    @MockBean
    private FinanceHttpClient http;
    @MockBean
    private IndustryArchive archive;
    @MockBean
    private IndustryHistoryService history;

    @Test
    void summaryDoesNotFetchTheCompanyTableOrRescanPerRequest() throws Exception {
        when(history.history()).thenReturn(new IndustryHistory(List.of(), List.of()));
        when(repository.sectors()).thenReturn(List.of(
                new IndustryDay("2026-12-15", "A", "电池", 1d, null, null, null, null),
                new IndustryDay("2026-12-15", "B", "证券", 2d, null, null, null, null)));
        mvc.perform(get("/api/discoveries/indicators")).andExpect(jsonPath("$.data.series").isEmpty())
                .andExpect(jsonPath("$.data.sectors.length()").value(1))
                .andExpect(jsonPath("$.data.sectors[0].name").value("电池"));
        for (int i = 0; i < 2; i++) {
            mvc.perform(get("/api/discoveries/radar")).andExpect(status().isOk())
                    .andExpect(jsonPath("$.data.checked").value(0))
                    .andExpect(jsonPath("$.data.signals").isEmpty());
        }
        verify(repository).sectors();
        verify(repository, never()).institutionalSeats();
        verifyNoInteractions(http);
    }

    @Test
    void isolatesWrongDateAndInvalidPrices() throws Exception {
        when(repository.breadth()).thenReturn(List.of(Map.of("day", "2024-09-10", "payload", """
                {"indices":[{"name":"错日","businessDate":"2024-09-11","close":3},
                            {"name":"同期","businessDate":"2024-09-10","close":4}]}
                """)));
        when(repository.series()).thenReturn(List.of(Map.of("symbol", "A", "payload", """
                {"source":"feed","closes":{"2024-09-09":0,"2024-09-10":10}}
                """)));
        mvc.perform(get("/api/discoveries/tape")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.breadth[0].closes.同期").value(4))
                .andExpect(jsonPath("$.data.breadth[0].closes.错日").doesNotExist())
                .andExpect(jsonPath("$.data.markets[0].closes['2024-09-09']").doesNotExist());
        mvc.perform(get("/api/discoveries/topics")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.topics").isEmpty());
    }

    @Test
    void checksRemoteStatusAndShape() throws Exception {
        when(http.get(eq("INDUSTRY_SNAPSHOT"), argThat(uri -> uri.getPath().equals("/v1/discoveries/industries")),
                anyMap(), anyInt(), anyInt()))
                .thenReturn(new FinanceHttpResponse(200, "{\"companies\":[]}", null, null))
                .thenReturn(new FinanceHttpResponse(200, "{}", null, null))
                .thenReturn(new FinanceHttpResponse(503, "", null, null));
        mvc.perform(get("/api/discoveries/industries")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.companies").isEmpty());
        for (int i = 0; i < 2; i++) {
            mvc.perform(get("/api/discoveries/industries")).andExpect(jsonPath("$.success").value(false));
        }
    }
}
