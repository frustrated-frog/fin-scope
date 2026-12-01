package com.finscope.service.quant.statistics;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.exception.BusinessException;
import com.finscope.rpc.llm.LunaResponsesClient;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FinancialResearchTeachingServiceTest {
    @Test
    void explainsTheOriginalViewWithOnlyItsComputedSummary() throws Exception {
        var service = new FinancialResearchTeachingService();
        var json = new ObjectMapper();
        var luna = mock(LunaResponsesClient.class);
        ReflectionTestUtils.setField(service, "luna", luna);
        when(luna.isConfigured()).thenReturn(true);
        when(luna.completeText(anyString(), anyString(), anyInt())).thenReturn("财报讲解");
        var query = json.createObjectNode().put("event", "EARNINGS").put("earnings", "GROWTH");
        var result = json.createObjectNode();
        var events = result.putObject("events");
        events.put("eligible", 12);
        events.putArray("observations").addObject().put("name", "样本");
        String id = service.remember(query, result);
        query.put("earnings", "DECLINE");
        assertEquals("财报讲解", service.explain(id, "event").path("text").asText());
        var body = ArgumentCaptor.forClass(String.class);
        verify(luna).completeText(anyString(), body.capture(), anyInt());
        var evidence = json.readTree(body.getValue());
        assertEquals("GROWTH", evidence.path("query").path("earnings").asText());
        assertEquals(1, evidence.path("event").path("completeWindows").asInt());
        assertEquals(12, evidence.path("event").path("eligible").asInt());
        assertFalse(evidence.has("sample") || evidence.path("event").has("observations"));
        assertThrows(BusinessException.class, () -> service.explain(id, "other"));
        assertThrows(BusinessException.class, () -> service.explain("expired", "event"));
    }
}
