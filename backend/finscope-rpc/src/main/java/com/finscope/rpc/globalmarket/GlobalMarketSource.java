package com.finscope.rpc.globalmarket;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.domain.globalmarket.GlobalMarketCandle;
import com.finscope.domain.globalmarket.GlobalMarketSeries;
import com.finscope.domain.globalmarket.IntradaySeries;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import com.finscope.rpc.marketintel.ProviderContractException;
import com.finscope.rpc.quote.QuoteHttpTransport;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

@Component
public class GlobalMarketSource {
    private static final ZoneId NEW_YORK = ZoneId.of("America/New_York");
    private static final ZoneId BEIJING = ZoneId.of("Asia/Shanghai");
    private static final ZoneId HONG_KONG = ZoneId.of("Asia/Hong_Kong");
    private static final Set<String> HONG_KONG_INDEXES = Set.of("HSI", "HSTECH", "HSCEI");
    private static final DateTimeFormatter HONG_KONG_QUOTE_TIME = DateTimeFormatter.ofPattern("uuuu/MM/dd HH:mm:ss");
    private static final DateTimeFormatter MINUTE_TIME = DateTimeFormatter.ofPattern("HHmm");
    private static final Map<String, String> INDEXES = Map.of("SPX", "^GSPC", "DJI", "^DJI", "IXIC", "^IXIC");
    private static final Map<String, String> SINA_HEADERS = Map.of("Referer", "https://finance.sina.com.cn/");

    @Autowired
    private QuoteHttpTransport transport;
    @Autowired
    private ObjectMapper json;
    @Value("${finscope.global-market.tencent-url}")
    private String tencentUrl;
    @Value("${finscope.global-market.chart-url}")
    private String chartUrl;
    @Value("${finscope.global-market.coinbase-url}")
    private String coinbaseUrl;
    @Value("${finscope.global-market.gold-history-url}")
    private String goldHistoryUrl;
    @Value("${finscope.global-market.gold-quote-url}")
    private String goldQuoteUrl;

    @Value("${finscope.global-market.tencent-minute-url}")
    private String tencentMinuteUrl;
    @Value("${finscope.global-market.tencent-hk-url}")
    private String tencentHongKongUrl;
    @Value("${finscope.global-market.tencent-hk-minute-url}")
    private String tencentHongKongMinuteUrl;
    @Value("${finscope.global-market.gold-minute-url}")
    private String goldMinuteUrl;

    public IntradaySeries intraday(String id) throws IOException {
        if (HONG_KONG_INDEXES.contains(id)) {
            return hongKongIntraday(id);
        }
        if ("BTC".equals(id) || "ETH".equals(id)) {
            String base = coinbaseUrl + "/products/" + id + "-USD";
            JsonNode ticker = read("COINBASE", base + "/ticker", Map.of());
            Instant at = Instant.parse(ticker.path("time").asText());
            TreeMap<String, Double> points = new TreeMap<>();
            for (JsonNode bar : read("COINBASE", base + "/candles?granularity=300", Map.of())) {
                Instant close = time(bar.path(0)).plusSeconds(300);
                if (close.isAfter(at.minusSeconds(86400)) && !close.isAfter(at)) {
                    addPoint(points, close, bar.path(4).asDouble());
                }
            }
            addPoint(points, at, ticker.path("price").asDouble());
            return intradayResult("Coinbase Exchange", "滚动 24 小时 · 五分钟收盘与最新成交", points);
        }
        if ("XAU".equals(id)) {
            JsonNode rows = read("SINA_XAU", goldMinuteUrl, SINA_HEADERS).path("minLine_1d");
            LocalDate day = LocalDate.parse(rows.path(0).path(0).asText());
            LocalTime previous = null;
            TreeMap<String, Double> points = new TreeMap<>();
            for (int i = 0; i < rows.size(); i++) {
                JsonNode row = rows.get(i);
                int offset = i == 0 ? 4 : 0;
                LocalTime clock = LocalTime.parse(row.path(offset).asText());
                if (previous != null && previous.getHour() >= 20 && clock.getHour() < 6) {
                    day = day.plusDays(1);
                }
                addPoint(points, day.atTime(clock).atZone(BEIJING).toInstant(), row.path(offset + 1).asDouble());
                previous = clock;
            }
            return intradayResult("新浪财经 · 伦敦金", "最近交易时段 · 一分钟价格", points);
        }
        String code = INDEXES.containsKey(id) ? Map.of("SPX", ".INX", "DJI", ".DJI", "IXIC", ".IXIC").get(id)
                : id.substring(3).replace('-', '.');
        String key = "us" + code;
        JsonNode data = read("TENCENT_GLOBAL", tencentMinuteUrl + key, Map.of()).path("data").path(key);
        JsonNode quote = data.path("qt").path(key);
        String symbol = quote.path(2).asText();
        if (!(symbol.equals(code) || symbol.startsWith(code + ".")) || !"USD".equals(quote.path(35).asText())) {
            throw new IOException("缺少对应美股的分时报价");
        }
        LocalDate day = LocalDate.parse(data.at("/data/date").asText(), DateTimeFormatter.BASIC_ISO_DATE);
        TreeMap<String, Double> points = new TreeMap<>();
        for (JsonNode row : data.at("/data/data")) {
            String[] fields = row.asText().trim().split("\\s+");
            if (fields.length >= 2 && fields[0].matches("[0-9]{4}")) {
                LocalTime clock = LocalTime.parse(fields[0], MINUTE_TIME);
                if (!clock.isBefore(LocalTime.of(9, 30)) && !clock.isAfter(LocalTime.of(16, 0))) {
                    addPoint(points, day.atTime(clock).atZone(NEW_YORK).toInstant(), Double.parseDouble(fields[1]));
                }
            }
        }
        String mode = "delay".equals(quote.path(0).asText()) ? " · 延迟报价" : "";
        return intradayResult("腾讯行情", day + " 美股常规盘 · 一分钟价格" + mode, points);
    }

    private static void addPoint(TreeMap<String, Double> points, Instant at, double price) {
        if (price > 0 && Double.isFinite(price) && !at.isAfter(Instant.now())) {
            points.put(at.truncatedTo(java.time.temporal.ChronoUnit.SECONDS).toString(), price);
        }
    }

    private static IntradaySeries intradayResult(String source, String window, TreeMap<String, Double> points) throws IOException {
        if (points.isEmpty()) {
            throw new IOException("缺少有效分时数据");
        }
        return new IntradaySeries(source, window, points);
    }

    public GlobalMarketSeries fetch(String id) throws IOException {
        if (HONG_KONG_INDEXES.contains(id)) {
            return hongKongIndex(id);
        }
        if ("XAU".equals(id)) {
            return gold();
        }
        if ("BTC".equals(id) || "ETH".equals(id)) {
            return crypto(id);
        }
        try {
            return tencent(id);
        } catch (ProviderContractException | IOException error) {
            return usMarket(id);
        }
    }

    private JsonNode read(String source, String url, Map<String, String> headers) throws IOException {
        return json.readTree(transport.get(source, URI.create(url), 8000, 2_000_000, headers, StandardCharsets.UTF_8));
    }

    private JsonNode tencentSnapshot(String key) throws IOException {
        return read("TENCENT_GLOBAL", tencentUrl + key + ",day,,,250,qfq", Map.of())
                .path("data").path(key);
    }

    private GlobalMarketSeries hongKongIndex(String id) throws IOException {
        String key = "hk" + id;
        JsonNode data = read("TENCENT_GLOBAL", tencentHongKongUrl + key + ",day,,,250,qfq", Map.of())
                .path("data").path(key);
        JsonNode quote = hongKongQuote(data, id, key);
        LocalDateTime local = LocalDateTime.parse(quote.path(30).asText(), HONG_KONG_QUOTE_TIME);
        DailyHistory history = tencentHistory(data.path("day"), local, true);
        return series(id, "腾讯行情", marketStatus(data, "HK", "最近报价"), local.atZone(HONG_KONG).toInstant(),
                quote.path(3).asDouble(), quote.path(4).asDouble(), history);
    }

    private IntradaySeries hongKongIntraday(String id) throws IOException {
        String key = "hk" + id;
        JsonNode data = read("TENCENT_GLOBAL", tencentHongKongMinuteUrl + key, Map.of()).path("data").path(key);
        JsonNode quote = hongKongQuote(data, id, key);
        LocalDateTime local = LocalDateTime.parse(quote.path(30).asText(), HONG_KONG_QUOTE_TIME);
        LocalDate day = LocalDate.parse(data.at("/data/date").asText(), DateTimeFormatter.BASIC_ISO_DATE);
        TreeMap<String, Double> points = new TreeMap<>();
        if (!day.equals(local.toLocalDate())) {
            throw new IOException("港股指数分时日期与报价不一致");
        }
        for (JsonNode row : data.at("/data/data")) {
            String[] fields = row.asText().trim().split("\\s+");
            if (fields.length >= 2 && fields[0].matches("[0-9]{4}")) {
                LocalTime clock = LocalTime.parse(fields[0], MINUTE_TIME);
                if (!clock.isAfter(local.toLocalTime())) {
                    addPoint(points, day.atTime(clock).atZone(HONG_KONG).toInstant(), Double.parseDouble(fields[1]));
                }
            }
        }
        return intradayResult("腾讯行情", day + " 港股指数 · 一分钟价格", points);
    }

    private static JsonNode hongKongQuote(JsonNode data, String id, String key) throws IOException {
        JsonNode quote = data.path("qt").path(key);
        if (!id.equals(quote.path(2).asText()) || !positive(quote.path(3)) || !positive(quote.path(4))) {
            throw new IOException("缺少对应的港股指数报价");
        }
        return quote;
    }

    private static String marketStatus(JsonNode data, String region, String fallback) {
        for (String item : data.at("/qt/market/0").asText().split("\\|")) {
            if (item.startsWith(region + "_")) {
                String[] parts = item.split("_", 3);
                if (parts.length == 3 && !parts[2].isBlank() && parts[2].length() <= 20) {
                    return parts[2];
                }
            }
        }
        return fallback;
    }

    private GlobalMarketSeries tencent(String id) throws IOException {
        boolean index = INDEXES.containsKey(id);
        String code = index ? Map.of("SPX", ".INX", "DJI", ".DJI", "IXIC", ".IXIC").get(id)
                : id.substring(3).replace('-', '.');
        String key = "us" + code;
        JsonNode data = tencentSnapshot(key);
        JsonNode quote = data.path("qt").path(key);
        String listing = quote.path(2).asText();
        if (!index && listing.startsWith(code + ".") && listing.matches("[A-Z.]{1,14}")) {
            key = "us" + listing;
            data = tencentSnapshot(key);
            quote = data.path("qt").path(key);
        }
        String actual = quote.path(2).asText();
        if (!(actual.equals(code) || (!index && actual.equals(listing) && actual.startsWith(code + ".")))
                || !"USD".equals(quote.path(35).asText()) || !positive(quote.path(3))) {
            throw new IOException("缺少对应的美股报价");
        }
        LocalDateTime local = LocalDateTime.parse(quote.get(30).asText().replace(' ', 'T'));
        String status = marketStatus(data, "US", "常规盘报价");
        boolean adjusted = data.has("qfqday");
        DailyHistory history = tencentHistory(data.path(adjusted ? "qfqday" : "day"), local, false);
        return series(code, adjusted ? "腾讯行情 · 前复权日线" : "腾讯行情", status, local.atZone(NEW_YORK).toInstant(),
                quote.get(3).asDouble(), quote.path(4).asDouble(), history);
    }

    private static DailyHistory tencentHistory(JsonNode rows, LocalDateTime local, boolean hongKongIndex) {
        DailyHistory history = new DailyHistory();
        LocalDate quoteDay = local.toLocalDate();
        for (JsonNode bar : rows) {
            LocalDate day = LocalDate.parse(bar.path(0).asText());
            if (day.isBefore(quoteDay) || (day.equals(quoteDay) && local.getHour() >= 16)) {
                Double activity = traded(bar.path(5));
                // 腾讯港股指数日线的第六项是港元成交额，美股日线同一位置为成交股数。
                history.add(day, bar.path(1), bar.path(3), bar.path(4), bar.path(2),
                        hongKongIndex ? null : activity, hongKongIndex ? activity : null);
            }
        }
        return history;
    }

    private GlobalMarketSeries usMarket(String id) throws IOException {
        boolean index = INDEXES.containsKey(id);
        String symbol = index ? INDEXES.get(id) : id.substring("US-".length());
        JsonNode result = read("YAHOO_CHART", chartUrl + symbol.replace("^", "%5E")
                + "?interval=1d&range=1y", Map.of()).at("/chart/result/0");
        JsonNode meta = result.path("meta");
        if (!symbol.equals(meta.path("symbol").asText()) || !"USD".equals(meta.path("currency").asText())
                || !(index ? "INDEX" : "EQUITY").equals(meta.path("instrumentType").asText())
                || !NEW_YORK.getId().equals(meta.path("exchangeTimezoneName").asText())) {
            throw new IOException("未取得对应的美元美股行情");
        }
        Instant at = time(meta.path("regularMarketTime"));
        LocalDate quoteDay = at.atZone(NEW_YORK).toLocalDate();
        JsonNode prices = result.at("/indicators/quote/0");
        JsonNode stamps = result.path("timestamp");
        DailyHistory history = new DailyHistory();
        long sessionEnd = meta.at("/currentTradingPeriod/regular/end").asLong();
        for (int i = 0; i < stamps.size(); i++) {
            LocalDate day = time(stamps.path(i)).atZone(NEW_YORK).toLocalDate();
            if (day.isAfter(quoteDay)) {
                continue;
            }
            if (day.equals(quoteDay) && (sessionEnd <= 0 || at.getEpochSecond() < sessionEnd)) {
                continue;
            }
            history.add(day, prices.path("open").path(i), prices.path("high").path(i),
                    prices.path("low").path(i), prices.path("close").path(i), traded(prices.path("volume").path(i)), null);
        }
        Map.Entry<String, Double> prior = history.closes.lowerEntry(quoteDay.toString());
        if (prior == null) {
            throw new IOException("缺少前一交易日收盘价");
        }
        return series(symbol, "Yahoo Finance", "常规盘报价", at, meta.path("regularMarketPrice").asDouble(), prior.getValue(), history);
    }

    private GlobalMarketSeries gold() throws IOException {
        String raw = transport.get("SINA_XAU", URI.create(goldQuoteUrl), 8000, 8192, SINA_HEADERS, Charset.forName("GBK")).strip();
        String prefix = "var hq_str_hf_XAU=\"";
        if (!raw.startsWith(prefix) || !raw.endsWith("\";")) {
            throw new IOException("现货黄金报价格式异常");
        }
        String[] fields = raw.substring(prefix.length(), raw.length() - 2).split(",", -1);
        if (fields.length < 13) {
            throw new IOException("缺少黄金报价时间");
        }
        LocalDateTime local = LocalDateTime.parse(fields[12] + "T" + fields[6]);
        DailyHistory history = new DailyHistory();
        for (JsonNode bar : read("SINA_XAU", goldHistoryUrl, SINA_HEADERS)) {
            LocalDate day = LocalDate.parse(bar.path("date").asText());
            if (day.isBefore(local.toLocalDate())) {
                history.add(day, bar.path("open"), bar.path("high"), bar.path("low"), bar.path("close"), null, null);
            }
        }
        return series("XAU/USD", "新浪财经 · 伦敦金", "现货报价", local.atZone(BEIJING).toInstant(),
                Double.parseDouble(fields[0]), Double.parseDouble(fields[7]), history);
    }

    private GlobalMarketSeries crypto(String id) throws IOException {
        String product = id + "-USD";
        String base = coinbaseUrl + "/products/" + product;
        JsonNode ticker = read("COINBASE", base + "/ticker", Map.of());
        Instant at = Instant.parse(ticker.path("time").asText());
        JsonNode stats = read("COINBASE", base + "/stats", Map.of());
        DailyHistory history = new DailyHistory();
        for (JsonNode bar : read("COINBASE", base + "/candles?granularity=86400", Map.of())) {
            LocalDate day = time(bar.path(0)).atZone(ZoneOffset.UTC).toLocalDate();
            if (day.isBefore(at.atZone(ZoneOffset.UTC).toLocalDate())) {
                history.add(day, bar.path(3), bar.path(2), bar.path(1), bar.path(4), traded(bar.path(5)), null);
            }
        }
        return series(product, "Coinbase Exchange", "全天交易", at, ticker.path("price").asDouble(), stats.path("open").asDouble(), history);
    }

    private static Instant time(JsonNode value) throws IOException {
        if (!value.canConvertToLong() || value.asLong() <= 0) {
            throw new IOException("行情时间戳无效");
        }
        return Instant.ofEpochSecond(value.asLong());
    }

    private static boolean positive(JsonNode value) {
        return value.asDouble() > 0 && Double.isFinite(value.asDouble());
    }

    private static Double traded(JsonNode value) {
        return positive(value) ? value.asDouble() : null;
    }

    private GlobalMarketSeries series(String symbol, String source, String status, Instant at, double price, double reference,
                                      DailyHistory history) throws IOException {
        if (!Double.isFinite(price) || !Double.isFinite(reference) || price <= 0 || reference <= 0 || history.closes.size() < 2
                || at.isAfter(Instant.now().plusSeconds(300))) {
            throw new IOException("缺少可验证的报价或历史日线");
        }
        return new GlobalMarketSeries(symbol, source, status, at.toString(), price, reference, history.closes, history.candles);
    }

    private static final class DailyHistory {
        private final TreeMap<String, Double> closes = new TreeMap<>();
        private final TreeMap<String, GlobalMarketCandle> candles = new TreeMap<>();

        private void add(LocalDate day, JsonNode open, JsonNode high, JsonNode low, JsonNode close,
                         Double volume, Double turnover) {
            if (!positive(close)) {
                return;
            }
            String date = day.toString();
            double closePrice = close.asDouble();
            closes.put(date, closePrice);
            if (positive(open) && positive(high) && positive(low)
                    && high.asDouble() >= Math.max(open.asDouble(), closePrice)
                    && low.asDouble() <= Math.min(open.asDouble(), closePrice)) {
                candles.put(date, new GlobalMarketCandle(open.asDouble(), high.asDouble(), low.asDouble(), closePrice,
                        volume, turnover));
            } else {
                candles.remove(date);
            }
        }
    }
}
