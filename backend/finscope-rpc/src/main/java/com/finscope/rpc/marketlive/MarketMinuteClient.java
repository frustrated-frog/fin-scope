package com.finscope.rpc.marketlive;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteLine.Bar;
import com.finscope.rpc.marketintel.FinanceHttpClient;
import com.finscope.rpc.marketintel.ProviderContractException;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.annotation.Resource;
import java.net.URI;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

@Component
@Slf4j
public class MarketMinuteClient {
    public static final int BATCH = 10;
    private static final DateTimeFormatter CLOCK = DateTimeFormatter.ofPattern("HHmm").withResolverStyle(ResolverStyle.STRICT);
    @Resource
    private FinanceHttpClient http;
    @Resource
    private ObjectMapper json;
    @Value("${finscope.market-live.ths-url}")
    private String ths;
    @Value("${finscope.market-live.ths-backup-url}")
    private String backup;
    @Value("${finscope.global-market.tencent-hk-minute-url}")
    private String tencent;

    public List<MinuteLine> fetch(List<String> codes) {
        if (codes.isEmpty() || codes.size() > BATCH) {
            throw new IllegalArgumentException("分时批量大小无效");
        }
        if (codes.size() == 1 && codes.getFirst().matches("(sh|sz)[0-9]{6}")) {
            String code = codes.getFirst();
            JsonNode data = read(tencent + code, "").path("data").path(code);
            var quote = data.path("qt").path(code);
            var series = data.path("data");
            if (!code.substring(2).equals(quote.path(2).asText()) || !series.path("data").isArray()) {
                throw invalid();
            }
            var rows = new ArrayList<String>();
            series.path("data").forEach(row -> rows.add(row.asText()));
            return List.of(parse(code, quote.path(1).asText(), quote.path(4).asText(),
                    series.path("date").asText(), rows, true));
        }
        if (!codes.stream().allMatch(code -> code.matches("(bk_88[0-9]{4}|hs_[036][0-9]{5})"))) {
            throw new IllegalArgumentException("分时代码无效");
        }
        String path = String.join(",", codes) + "/last.js";
        String callback = "_time_" + String.join("_", codes) + "_last(";
        JsonNode data;
        try {
            data = read(ths + path, "quotebridge_v6" + callback);
        } catch (ProviderContractException error) {
            if (!error.isRetryable() || "HTTP_429".equals(error.getErrorType()) || Thread.currentThread().isInterrupted()) {
                throw error;
            }
            data = read(backup + path, "quotebridge_v4" + callback);
        }
        var result = new ArrayList<MinuteLine>();
        for (String code : codes) {
            JsonNode node = data.path(code);
            if (!node.hasNonNull("data")) {
                continue;
            }
            try {
                result.add(parse(code, node.path("name").asText(), node.path("pre").asText(),
                        node.path("date").asText(), List.of(node.path("data").asText().split(";")), false));
            } catch (IllegalArgumentException | java.time.DateTimeException | ProviderContractException error) {
                log.warn("分时序列校验失败 code={} error={}", code, error.getClass().getSimpleName());
            }
        }
        return result;
    }

    private JsonNode read(String url, String prefix) {
        try {
            boolean index = prefix.isEmpty();
            var response = http.get(index ? "TENCENT_MINUTE" : "THS_MINUTE", URI.create(url),
                    Map.of("Referer", index ? "https://gu.qq.com/" : "https://q.10jqka.com.cn/"), 256 * 1024, 4000);
            if (response.getStatus() != 200) {
                throw new ProviderContractException("HTTP_" + response.getStatus(), "分时源请求失败", response.getStatus() >= 500);
            }
            String body = response.getBody().strip();
            if (!index) {
                if (!body.startsWith(prefix) || !body.endsWith(")")) {
                    throw invalid();
                }
                body = body.substring(prefix.length(), body.length() - 1);
            }
            var data = json.readTree(body);
            if (data == null || !data.isObject() || index && data.path("code").asInt(-1) != 0) {
                throw invalid();
            }
            return data;
        } catch (ProviderContractException error) {
            throw error;
        } catch (Exception error) {
            if (error instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            throw new ProviderContractException("MINUTE_SOURCE", "分时源不可用", true, error);
        }
    }

    private MinuteLine parse(String code, String name, String previous, String day, List<String> rows, boolean cumulative) {
        double close = Double.parseDouble(previous);
        if (!Double.isFinite(close) || close <= 0 || name.isBlank() || rows.size() > 330) {
            throw invalid();
        }
        var bars = new TreeMap<Integer, Bar>();
        Double lastAmount = null;
        int last = -1;
        for (var row : rows) {
            var fields = row.split(cumulative ? " +" : ",", 5);
            if (fields.length < (cumulative ? 4 : 3)) {
                throw invalid();
            }
            int minute = LocalTime.parse(fields[0], CLOCK).toSecondOfDay() / 60;
            // Some feeds duplicate 13:01 at 13:00 and include fixed-price after-hours prints.
            if (!MinuteLine.tradingMinute(minute)) {
                continue;
            }
            double price = Double.parseDouble(fields[1]);
            if (!Double.isFinite(price) || price <= 0 || minute <= last) {
                throw invalid();
            }
            String input = fields[cumulative ? 3 : 2];
            Double amount = input.isBlank() || input.equals("--") ? null : Double.valueOf(input);
            if (amount != null && (!Double.isFinite(amount) || amount < 0)) {
                throw invalid();
            }
            Double yuan = amount;
            if (cumulative && minute != MinuteLine.OPEN) {
                boolean adjacent = minute == last + 1 || last == MinuteLine.BREAK && minute == MinuteLine.RESUME + 1;
                yuan = adjacent && lastAmount != null && amount != null && amount >= lastAmount
                        ? amount - lastAmount : null;
            }
            bars.put(minute, new Bar(price, yuan));
            lastAmount = amount;
            last = minute;
        }
        if (bars.isEmpty()) {
            throw invalid();
        }
        return new MinuteLine(code, name, LocalDate.parse(day, DateTimeFormatter.BASIC_ISO_DATE), close, bars);
    }

    private static ProviderContractException invalid() {
        return new ProviderContractException("SCHEMA_DRIFT", "分时数据格式或标的异常", false);
    }
}
