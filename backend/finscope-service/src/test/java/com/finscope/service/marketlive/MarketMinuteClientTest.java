package com.finscope.service.marketlive;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.FinanceHttpResponse;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.marketlive.MarketMinuteClient;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.junit.jupiter.SpringJUnitConfig;

import javax.annotation.Resource;
import java.net.URI;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.when;

@SpringJUnitConfig({MarketMinuteClient.class, ObjectMapper.class})
@TestPropertySource(properties = {"finscope.market-live.ths-url=https://example.org/time/",
        "finscope.market-live.ths-backup-url=https://example.org/backup/",
        "finscope.global-market.tencent-hk-minute-url=https://example.org/minute?code="})
class MarketMinuteClientTest {
    @Resource
    private MarketMinuteClient client;
    @MockBean
    private FinanceHttpClient http;

    private FinanceHttpResponse ok(String body) {
        return new FinanceHttpResponse(200, body.strip(), null, null);
    }

    @Test
    void isolatesBadLinesAndDropsDuplicatedLunchAndAfterHours() throws Exception {
        String json = """
                quotebridge_v6_time_bk_881129_hs_600519_last({"bk_881129":{"name":"通信设备","date":"20261216",
                "pre":"10","data":"1130,10,120;1300,12,140;1301,12,140;1500,11,0;1505,12,25"},
                "hs_600519":{"name":"个股","date":"20261216","pre":"12","data":"0931,0,33"}})
                """;
        when(http.get(eq("THS_MINUTE"), eq(URI.create("https://example.org/time/bk_881129,hs_600519/last.js")),
                anyMap(), anyInt(), anyInt())).thenReturn(ok(json), ok(json.replace("881129", "881128")));
        var codes = List.of("bk_881129", "hs_600519");
        var rows = client.fetch(codes);
        assertEquals(1, rows.size());
        assertEquals(List.of(690, 781, 900), List.copyOf(rows.getFirst().bars().keySet()));
        assertEquals(140d, rows.getFirst().bars().get(781).amount());
        assertThrows(ProviderContractException.class, () -> client.fetch(codes));
        assertThrows(IllegalArgumentException.class, () -> client.fetch(List.of("../url")));
    }

    @Test
    void validatesTheFallbackCallbackAfterGatewayErrors() throws Exception {
        when(http.get(eq("THS_MINUTE"), eq(URI.create("https://example.org/time/bk_881129/last.js")),
                anyMap(), anyInt(), anyInt())).thenReturn(new FinanceHttpResponse(502, "", null, null));
        when(http.get(eq("THS_MINUTE"), eq(URI.create("https://example.org/backup/bk_881129/last.js")),
                anyMap(), anyInt(), anyInt())).thenReturn(ok("""
                quotebridge_v4_time_bk_881129_last({"bk_881129":{"name":"通信设备","date":"20261216",
                "pre":"10","data":"1130,10,120;1301,12,140"}})
                """));
        assertEquals(12, client.fetch(List.of("bk_881129")).getFirst().bars().get(781).price());
    }

    @Test
    void requiresMatchingIndexAndAdjacentCumulativeAmounts() throws Exception {
        String json = """
                {"code":0,"data":{"sh000300":{"qt":{"sh000300":["1","沪深300","000300","3","18"]},
                "data":{"date":"20261216","data":["0930 18 1 99","0931 19 2 201","0933 17 4 406","0934 18 5 91"]}}}}
                """;
        when(http.get(eq("TENCENT_MINUTE"), eq(URI.create("https://example.org/minute?code=sh000300")),
                anyMap(), anyInt(), anyInt())).thenReturn(ok(json), ok(json.replace("\"000300\"", "\"000301\"")))
                .thenThrow(new java.net.SocketTimeoutException());
        var codes = List.of("sh000300");
        var bars = client.fetch(codes).getFirst().bars();
        assertEquals(102d, bars.get(571).amount());
        assertNull(bars.get(573).amount());
        assertNull(bars.get(574).amount());
        assertThrows(ProviderContractException.class, () -> client.fetch(codes));
        assertThrows(ProviderContractException.class, () -> client.fetch(codes));
    }
}
