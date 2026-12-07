package com.finscope.rpc.globalmarket;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.domain.globalmarket.GlobalMarketCandle;
import com.finscope.domain.globalmarket.GlobalMarketSeries;
import com.finscope.rpc.quote.QuoteHttpTransport;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.IOException;
import java.net.URI;
import java.nio.charset.Charset;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class GlobalMarketSourceTest {
    private final GlobalMarketSource source = new GlobalMarketSource();
    private final QuoteHttpTransport http = mock(QuoteHttpTransport.class);

    @BeforeEach
    void setup() {
        ReflectionTestUtils.setField(source, "transport", http);
        ReflectionTestUtils.setField(source, "json", new ObjectMapper());
        for (String key : new String[]{"tencentUrl", "chartUrl", "coinbaseUrl", "goldHistoryUrl", "goldQuoteUrl",
                "goldMinuteUrl", "tencentMinuteUrl", "tencentHongKongUrl", "tencentHongKongMinuteUrl"}) {
            ReflectionTestUtils.setField(source, key, "https://fixture/" + key + "/");
        }
    }

    private void response(String url, String text) {
        when(http.get(anyString(), eq(URI.create(url)), anyInt(), anyInt(), anyMap(), any(Charset.class))).thenReturn(text);
    }

    @Test
    void goldMinutesRollIntoNextBeijingDay() throws Exception {
        response("https://fixture/goldMinuteUrl/", """
                {"minLine_1d":[["2024-01-02","0","LIFFE","金","23:59","2000"],
                ["00:00","2001"],["00:01","0"]]}
                """);
        assertEquals(Map.of("2024-01-02T15:59:00Z", 2000d, "2024-01-02T16:00:00Z", 2001d),
                source.intraday("XAU").points());
    }

    @Test
    void indexUsesPreviousSessionNotRangeBaselineAndDropsUnfinishedSession() throws Exception {
        response("https://fixture/tencentUrl/us.INX,day,,,250,qfq", "{}");
        String chart = """
                {"chart":{"result":[{"meta":{"symbol":"^GSPC","instrumentType":"INDEX","currency":"USD",
                "exchangeTimezoneName":"America/New_York","regularMarketTime":1704294000,
                "regularMarketPrice":115,"chartPreviousClose":10,"currentTradingPeriod":{"regular":{"end":1704315600}}},
                "timestamp":[1703856600,1704202200,1704294000],
                "indicators":{"quote":[{"open":[98,102,114],"high":[105,113,117],"low":[96,100,111],
                "close":[100,110,115],"volume":[null,2000,3000]}]}}]}}
                """;
        response("https://fixture/chartUrl/%5EGSPC?interval=1d&range=1y", chart);
        GlobalMarketSeries data = source.fetch("SPX");
        assertEquals(110, data.reference());
        assertEquals(2, data.closes().size());
        assertEquals(new GlobalMarketCandle(102, 113, 100, 110, 2000d, null), data.candles().get("2024-01-02"));
        assertNull(data.candles().get("2023-12-29").volume());
        assertFalse(data.candles().containsKey("2024-01-03"));
        response("https://fixture/chartUrl/%5EGSPC?interval=1d&range=1y", chart.replace("INDEX", "ETF"));
        assertThrows(IOException.class, () -> source.fetch("SPX"));
    }

    @Test
    void tencentIndexRetainsMarketHolidayAndActualExchangeTimestamp() throws Exception {
        var data = new ObjectMapper().createObjectNode();
        var record = data.putObject("data").putObject("us.INX");
        var quotes = record.putObject("qt");
        var fields = quotes.putArray("us.INX");
        for (int i = 0; i < 36; i++) {
            fields.add("");
        }
        Map.of(2, ".INX", 3, "110", 4, "100", 30, "2024-07-03 16:32:00", 35, "USD")
                .forEach((i, value) -> fields.set(i, new com.fasterxml.jackson.databind.node.TextNode(value)));
        quotes.putArray("market").add("2024-07-04 12:00:00|HK_open_交易中|US_close_独立日休市");
        var days = record.putArray("day");
        days.addArray().add("2024-07-02").add("99").add("100");
        days.addArray().add("2024-07-03").add("100").add("110").add("115").add("95").add("2300");
        response("https://fixture/tencentUrl/us.INX,day,,,250,qfq", data.toString());
        GlobalMarketSeries series = source.fetch("SPX");
        assertEquals("独立日休市", series.marketStatus());
        assertEquals("2024-07-03T20:32:00Z", series.asOf());
        assertEquals(110d, series.closes().get("2024-07-03"));
        assertEquals(2300d, series.candles().get("2024-07-03").volume());
    }

    @Test
    void hongKongIndexUsesHongKongQuoteTimePriorCloseAndFinishedSessions() throws Exception {
        String url = "https://fixture/tencentHongKongUrl/hkHSTECH,day,,,250,qfq";
        String payload = hongKongPayload("HSTECH", "2024/07/03 12:01:21", "午间休市", """
                "day":[["2024-06-28","99","100","99","98"],["2024-07-02","100","109","112","98","6000000000"],
                       ["2024-07-03","109","110","111","106","7100000000"]]
                """);
        response(url, payload);
        GlobalMarketSeries series = source.fetch("HSTECH");
        assertEquals("HSTECH", series.symbol());
        assertEquals("2024-07-03T04:01:21Z", series.asOf());
        assertEquals("午间休市", series.marketStatus());
        assertEquals(110, series.price());
        assertEquals(109, series.reference());
        assertEquals(Map.of("2024-06-28", 100d, "2024-07-02", 109d), series.closes());
        assertEquals(Map.of("2024-07-02", new GlobalMarketCandle(100, 112, 98, 109, null, 6_000_000_000d)), series.candles());

        response(url, payload.replace("12:01:21", "16:08:34"));
        assertEquals(110d, source.fetch("HSTECH").closes().get("2024-07-03"));
        assertEquals(new GlobalMarketCandle(109, 111, 106, 110, null, 7_100_000_000d),
                source.fetch("HSTECH").candles().get("2024-07-03"));
        response(url, payload.replace("\"100\",\"\",\"HSTECH\"", "\"100\",\"\",\"HSI\""));
        assertThrows(IOException.class, () -> source.fetch("HSTECH"));
    }

    @Test
    void hongKongIntradayKeepsProviderClosingPointAndRejectsMismatchedDates() throws Exception {
        String url = "https://fixture/tencentHongKongMinuteUrl/hkHSI";
        String payload = hongKongPayload("HSI", "2024/07/03 18:31:13", "已休市", """
                "data":{"date":"20240703","data":["0930 109 1","1559 108 2","1831 110 3","1832 111 4"]}
                """);
        response(url, payload);
        assertEquals(Map.of("2024-07-03T01:30:00Z", 109d, "2024-07-03T07:59:00Z", 108d,
                "2024-07-03T10:31:00Z", 110d), source.intraday("HSI").points());

        response(url, payload.replace("20240703", "20240702"));
        assertThrows(IOException.class, () -> source.intraday("HSI"));
    }

    private static String hongKongPayload(String id, String time, String status, String values) {
        return """
                {"data":{"hk%s":{"qt":{"hk%s":["100","","%s","110","109","","","","","","","","","","","",
                "","","","","","","","","","","","","","","%s"],
                "market":["2024-07-03 16:08:34|HK_close_%s|US_open_交易中"]},%s}}}
                """.formatted(id, id, id, time, status, values);
    }

    @Test
    void cryptoUsesRollingReferenceAndClosedUtcCandles() throws Exception {
        String base = "https://fixture/coinbaseUrl//products/BTC-USD";
        response(base + "/ticker", "{\"time\":\"2024-01-03T01:00:00Z\",\"price\":\"90\"}");
        response(base + "/stats", "{\"open\":\"95\"}");
        response(base + "/candles?granularity=86400", """
                [[1704240000,87,94,88,90,120.5],[1704153600,86,93,90,89,230.75],[1704067200,84,90,87,88,0]]
                """);
        GlobalMarketSeries data = source.fetch("BTC");
        assertEquals(95, data.reference());
        assertEquals(Map.of("2024-01-02", 89d, "2024-01-01", 88d), data.closes());
        assertEquals(new GlobalMarketCandle(90, 93, 86, 89, 230.75, null), data.candles().get("2024-01-02"));
        assertNull(data.candles().get("2024-01-01").volume());
        assertFalse(data.candles().containsKey("2024-01-03"));
    }

    @Test
    void goldUsesSpotQuoteDateAndProviderPriorClose() throws Exception {
        response("https://fixture/goldQuoteUrl/", "var hq_str_hf_XAU=\"2010,0,0,0,0,0,13:00:00,2000,0,0,0,0,2024-01-03,伦敦金\";");
        response("https://fixture/goldHistoryUrl/", """
                [{"date":"2024-01-01","close":1998},
                 {"date":"2024-01-02","open":"1999","high":"2005","low":"1997","close":"2000","volume":"0"}]
                """);
        GlobalMarketSeries data = source.fetch("XAU");
        assertEquals("2024-01-03T05:00:00Z", data.asOf());
        assertEquals(2000, data.reference());
        assertEquals(2010, data.price());
        assertEquals(Map.of("2024-01-02", new GlobalMarketCandle(1999, 2005, 1997, 2000, null, null)), data.candles());
    }
}
