package com.finscope.service.quant.paper;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.BusinessException;
import com.finscope.rpc.llm.LunaResponsesClient;
import com.finscope.rpc.quant.PythonPaperClient;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class StrategyBasketServiceTest {
    @Test
    void lessonUsesTheTwoRequestedClosingBooksAndOrderedContributions() throws Exception {
        var mapper = new ObjectMapper();
        var service = new StrategyBasketService();
        var rpc = mock(PythonPaperClient.class);
        var luna = mock(LunaResponsesClient.class);
        ReflectionTestUtils.setField(service, "paper", rpc);
        ReflectionTestUtils.setField(service, "exposures", mock(PaperPortfolioRiskService.class));
        ReflectionTestUtils.setField(service, "luna", luna);
        var request = mapper.createObjectNode().put("mode", "HISTORY");
        var report = mapper.readTree("""
                {"common":2,"mode":"HISTORY","drawdown":{"start":"2026-11-26","end":"2026-11-27",
                "change":-0.02,"contributions":[-0.03,0.01]},"dailySamples":1,"pairs":[],
                "sleeves":[{"version":4,"name":"趋势","initial":0.5},{"version":6,"name":"反转","initial":0.5}],
                "exposure":{"day":"2026-11-27","cash":0.2,"missing":[],"holdings":[]}}
                """);
        when(rpc.observeBasket(request)).thenReturn(report);
        when(rpc.observeBasket(request.deepCopy().put("day", "2026-11-26"))).thenReturn(mapper.readTree("""
                {"exposure":{"day":"2026-11-26","cash":0.7,"missing":[],"holdings":[]}}
                """));
        when(luna.isConfigured()).thenReturn(true);
        when(luna.completeText(anyString(), anyString(), anyInt())).thenReturn("账本讲解");
        assertThrows(BusinessException.class, () -> service.explain(request, "week"));
        var result = service.explain(request, "drawdown");
        var evidence = ArgumentCaptor.forClass(String.class);
        verify(luna).completeText(anyString(), evidence.capture(), anyInt());
        var lesson = mapper.readTree(evidence.getValue());
        assertEquals(0.7, lesson.at("/opening/cash").asDouble());
        assertEquals(0.2, lesson.at("/closing/cash").asDouble());
        assertEquals(-0.03, lesson.at("/window/contributions/0").asDouble());
        assertEquals("2026-11-26", result.path("start").asText());
    }
}
