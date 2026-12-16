package com.finscope.rpc.discoveries;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.common.exception.ErrorCode;
import com.finscope.common.exception.ExternalServiceException;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

@Component
public class IndustryHistoryClient {
    @Resource
    private FinanceHttpClient http;
    @Resource
    private ObjectMapper json;
    @Value("${finscope.discoveries.futures-url}")
    private String futuresUrl;
    @Value("${finscope.discoveries.indicators-url}")
    private String indicatorsUrl;

    public NavigableMap<LocalDate, Double> load(IndustryIndicator item, LocalDate through) {
        try {
            boolean futures = item.feed == IndustryFeed.FUTURES;
            String url = futures ? futuresUrl + item.symbol : reportUrl(item);
            var response = http.get(futures ? "SINA_FUTURES" : "EASTMONEY_INDUSTRY",
                    URI.create(url), Map.of(), 2 * 1024 * 1024, 6000);
            if (response.getStatus() != 200) {
                throw new IllegalStateException("产业源 HTTP " + response.getStatus());
            }
            String body = response.getBody();
            var rows = new TreeMap<LocalDate, Double>();
            if (futures) {
                int start = body.indexOf("([");
                int end = body.lastIndexOf("])");
                if (start < 0 || end <= start) {
                    throw new IllegalArgumentException("日线格式异常");
                }
                try (var parser = json.getFactory().createParser(body.substring(start + 1, end + 1))) {
                    parser.nextToken();
                    while (parser.nextToken() == com.fasterxml.jackson.core.JsonToken.START_OBJECT) {
                        var bar = parser.readValueAs(Bar.class);
                        put(rows, through, bar.d(), bar.c(), false);
                    }
                }
            } else {
                boolean stock = item.feed == IndustryFeed.WARRANT;
                for (JsonNode row : json.readTree(body).path("result").path("data")) {
                    if (!item.symbol.equals(row.path(stock ? "SECURITY_CODE" : "INDICATOR_ID").asText())) {
                        throw new IllegalArgumentException("产业指标代码不符");
                    }
                    var value = row.path(stock ? "ON_WARRANT_NUM" : "INDICATOR_VALUE");
                    if (value.isNumber()) {
                        put(rows, through, row.path(stock ? "TRADE_DATE" : "REPORT_DATE").asText().substring(0, 10),
                                value.doubleValue(), stock);
                    }
                }
            }
            if (rows.isEmpty()) {
                throw new IllegalArgumentException("无有效产业读数");
            }
            return rows;
        } catch (Exception error) {
            if (error instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            throw new ExternalServiceException(ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE, item.symbol + " 历史读取失败", error);
        }
    }

    private String reportUrl(IndustryIndicator item) {
        boolean stock = item.feed == IndustryFeed.WARRANT;
        String code = stock ? "SECURITY_CODE" : "INDICATOR_ID";
        String day = stock ? "TRADE_DATE" : "REPORT_DATE";
        String filter = "(" + code + "=\"" + item.symbol + "\")";
        return indicatorsUrl + "?reportName=" + (stock ? "RPT_FUTU_STOCKDATA" : "RPT_INDUSTRY_INDEX")
                + "&columns=" + code + "," + day + "," + (stock ? "ON_WARRANT_NUM" : "INDICATOR_VALUE")
                + "&sortColumns=" + day + "&sortTypes=-1&pageSize=500&pageNumber=1&source=WEB&client=WEB&filter="
                + URLEncoder.encode(filter, StandardCharsets.UTF_8);
    }

    private static void put(NavigableMap<LocalDate, Double> rows, LocalDate through,
                            String date, double value, boolean allowZero) {
        LocalDate day = LocalDate.parse(date);
        if (day.isAfter(through) || !Double.isFinite(value) || value < 0 || (!allowZero && value == 0)) {
            return;
        }
        Double prior = rows.putIfAbsent(day, value);
        if (prior != null && prior != value) {
            throw new IllegalArgumentException("同一日期存在冲突读数");
        }
        if (rows.size() > 500) {
            rows.pollFirstEntry();
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record Bar(String d, double c) {}
}
