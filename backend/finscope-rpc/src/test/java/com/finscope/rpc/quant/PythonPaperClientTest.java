package com.finscope.rpc.quant;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.URI;
import java.time.Instant;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class PythonPaperClientTest {
    @Mock
    private FinanceHttpClient http;
    @InjectMocks
    private PythonPaperClient client;

    @Test
    void onlyAlphaResearchUsesAnExpandedResponseBudget() throws Exception {
        ObjectMapper mapper = new ObjectMapper();
        ReflectionTestUtils.setField(client, "json", mapper);
        ReflectionTestUtils.setField(client, "baseUrl", "http://127.0.0.1:8000");
        ReflectionTestUtils.setField(client, "timeoutMs", 30000);
        URI uri = URI.create("http://127.0.0.1:8000/v1/paper/versions/desk-studies");
        String alpha = "{\"mode\":\"alphaResearch\",\"researchJob\":40}";
        String monitor = "{\"mode\":\"accountMonitor\"}";
        String body = "{\"detail\":\"" + "a".repeat(2 * 1024 * 1024) + "\",\"job\":40}";
        when(http.postJson("PYTHON_PAPER", uri, alpha, Map.of(), 30000, 8 * 1024 * 1024))
                .thenReturn(new FinanceHttpResponse(200, body, Instant.now(), "alpha"));
        when(http.postJson("PYTHON_PAPER", uri, monitor, Map.of(), 30000))
                .thenReturn(new FinanceHttpResponse(200, "{}", Instant.now(), "monitor"));

        assertEquals(40, client.deskStudy(mapper.readTree(alpha)).path("job").asInt());
        assertEquals(0, client.deskStudy(mapper.readTree(monitor)).size());
    }
}
