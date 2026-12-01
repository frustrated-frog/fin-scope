package com.finscope.service.quant.statistics;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.BusinessException;
import com.finscope.dao.quant.PaperStockNameRepository;
import com.finscope.domain.quant.paper.ObservedIndustry;
import com.finscope.domain.quant.statistics.PortfolioAllocationInput;
import com.finscope.rpc.quant.PythonPaperClient;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class PortfolioAllocationServiceTest {
    @Test
    void usesHistoricalStockMembershipWithoutAssigningItToAnIndexWithTheSameDigits() {
        var json = new ObjectMapper();
        var stocks = mock(PaperStockNameRepository.class);
        var paper = mock(PythonPaperClient.class);
        var service = new PortfolioAllocationService();
        ReflectionTestUtils.setField(service, "json", json);
        ReflectionTestUtils.setField(service, "stocks", stocks);
        ReflectionTestUtils.setField(service, "paper", paper);
        var day = LocalDate.of(2026, 3, 2);
        var policy = new PortfolioAllocationInput.Policy(null, null, null, .7, null, null, null, null);
        var index = new PortfolioAllocationInput.Asset("SH:000001", .5, null);
        var stock = new PortfolioAllocationInput.Asset("SZ:000001", .5, null);
        when(stocks.industriesAt(List.of("000001"), day.atTime(15, 0)))
                .thenReturn(Map.of("000001", new ObservedIndustry("银行", day)));
        service.analyze(new PortfolioAllocationInput("STOCK", day, 90, List.of(index, stock), policy));
        var request = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).portfolioAllocation(request.capture());
        var assets = request.getValue().required("assets");
        assertFalse(assets.get(0).has("sector"));
        assertEquals("银行", assets.get(1).required("sector").asText());
        assertFalse(assets.get(1).has("budget"));
        assertThrows(BusinessException.class, () -> service.analyze(
                new PortfolioAllocationInput("STOCK", day, 90, List.of(stock, stock), policy)));
    }

    @Test
    void forwardsInvestmentHorizonAndRelativeOpinionWithOptionalDefaults() {
        var json = new ObjectMapper();
        var paper = mock(PythonPaperClient.class);
        var service = new PortfolioAllocationService();
        ReflectionTestUtils.setField(service, "json", json);
        ReflectionTestUtils.setField(service, "paper", paper);
        var assets = List.of(new PortfolioAllocationInput.Asset("3", .6, null),
                new PortfolioAllocationInput.Asset("4", .4, null));
        var view = new PortfolioAllocationInput.View("3", "4", .02, .8);
        var forecast = new PortfolioAllocationInput.Forecast("BLACK_LITTERMAN", null, 42, 3., null, List.of(view));
        var policy = new PortfolioAllocationInput.Policy("MAX_UTILITY", null, null, null, null, 10., null, null);
        service.analyze(new PortfolioAllocationInput("HISTORY", LocalDate.of(2026, 3, 2), 90, assets, policy, forecast));
        var request = ArgumentCaptor.forClass(JsonNode.class);
        verify(paper).portfolioAllocation(request.capture());
        var sent = request.getValue().required("forecast");
        assertEquals(42, sent.required("horizon").asInt());
        assertEquals("4", sent.required("views").get(0).required("relativeTo").asText());
        assertFalse(sent.has("prior"));
    }
}
