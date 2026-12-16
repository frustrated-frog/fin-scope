package com.finscope.service.discoveries;

import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.domain.discoveries.DiscoveryRadar;
import com.finscope.domain.discoveries.DiscoveryRadar.Signal;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryTape;
import com.finscope.domain.discoveries.IndustryHistory;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

/** Only compare measurements available on the same dates. No forward fills. */
final class MarketAnomalies {
    private static final int MIN_PRIOR = 20;
    private static final int MAX_PRIOR = 126;
    private static final String[][] SECTORS = {
            {"电池", "能源金属"}, {"光伏设备", "电池"}, {"汽车整车", "汽车零部件"},
            {"半导体", "消费电子"}, {"工业金属", "通用设备"}, {"电网设备", "电力"},
            {"房地产", "建筑材料"}, {"白色家电", "家居用品"}, {"钢铁", "工业金属"},
            {"通信设备", "计算机设备"}, {"油气开采及服务", "石油加工贸易"}, {"证券", "银行"}
    };
    private static final String[][] MARKETS = {
            {"恒生科技", "创业板指"}, {"恒生指数", "沪深300"}, {"纳指", "创业板指"},
            {"纳指", "恒生科技"}, {"纳指", "标普500"}, {"标普500", "沪深300"},
            {"伦敦金", "标普500"}, {"伦敦金", "沪深300"}, {"比特币", "纳指"},
            {"以太坊", "比特币"}, {"英伟达", "纳指"}, {"中证1000", "沪深300"},
            {"恒生科技", "恒生指数"}, {"道指", "标普500"}
    };
    private static final Map<String, String> NAMES = Map.of("HSTECH", "恒生科技", "HSI", "恒生指数",
            "IXIC", "纳指", "SPX", "标普500", "DJI", "道指", "XAU", "伦敦金",
            "BTC", "比特币", "ETH", "以太坊", "US-NVDA", "英伟达");
    private final List<Signal> signals = new ArrayList<>();
    private final List<DiscoveryTape.IndustryDay> quotes;
    private final Map<String, BitSet> tracks = new HashMap<>();
    private final List<Event> events = new ArrayList<>();
    private final Map<String, Map<String, Double>> prices = new HashMap<>();
    private final String through;
    private final String earliest;
    private int checked;
    private int skipped;

    private MarketAnomalies(LocalDateTime now, List<DiscoveryTape.IndustryDay> quotes) {
        this.quotes = quotes;
        through = now.toLocalDate().minusDays(now.getHour() < 16 ? 1 : 0).toString();
        earliest = now.toLocalDate().minusDays(4).toString();
    }

    static DiscoveryRadar scan(DiscoveryTape tape, IndustryHistory history, LocalDateTime now) {
        return analyze(tape, history, now).radar();
    }

    record Analysis(DiscoveryRadar radar, Map<String, BitSet> tracks, List<Event> events,
                    Map<String, Map<String, Double>> prices) {
        // A shorter rolling history must never turn a previously ordinary date into a new signal.
        List<Event> fresh(Map<String, BitSet> screened) {
            return events.stream().filter(event -> {
                var past = screened.get(event.seriesKey());
                return past == null || !past.get(epochDay(event.day()));
            }).toList();
        }

        Map<String, BitSet> changes(Map<String, BitSet> screened) {
            Map<String, BitSet> changes = new HashMap<>();
            tracks.forEach((key, days) -> {
                var all = (BitSet) days.clone();
                var past = screened.get(key);
                if (past != null) {
                    all.or(past);
                }
                if (!all.equals(past)) {
                    changes.put(key, all);
                }
            });
            return changes;
        }
    }

    static int epochDay(String day) {
        return Math.toIntExact(LocalDate.parse(day).toEpochDay());
    }

    static Analysis analyze(DiscoveryTape tape, IndustryHistory history, LocalDateTime now) {
        var scan = new MarketAnomalies(now, tape.sectors());
        scan.sectors(tape);
        scan.markets(tape);
        for (var series : history.series()) {
            scan.industry(series);
        }
        scan.signals.sort(Comparator.comparingDouble((Signal s) -> (s.matches() + 1d) / (s.prior() + 1)));
        var radar = new DiscoveryRadar(now.truncatedTo(ChronoUnit.MINUTES).toString(), scan.checked, scan.skipped,
                history.unavailable(), List.copyOf(scan.signals));
        return new Analysis(radar, scan.tracks, scan.events, scan.prices);
    }

    private void sectors(DiscoveryTape tape) {
        Map<String, NavigableMap<String, Double>> breadth = new TreeMap<>();
        String last = "";
        for (var row : tape.sectors()) {
            if (row.day().compareTo(through) > 0) {
                continue;
            }
            if (row.day().compareTo(last) > 0) {
                last = row.day();
            }
            Double share = row.participation();
            if (share != null && share >= 0 && share <= 1) {
                breadth.computeIfAbsent(row.name(), key -> new TreeMap<>()).put(row.day(), share * 100);
            }
        }
        for (var entry : breadth.entrySet()) {
            var values = entry.getValue();
            if (!last.equals(values.lastKey())) {
                skipped++;
                continue;
            }
            check("板块广度", entry.getKey(), entry.getKey(), "板块收盘快照", "%", "板块内上涨个股占比", values, 50);
        }
        for (var pair : SECTORS) {
            var left = breadth.get(pair[0]);
            var right = breadth.get(pair[1]);
            if (left == null || right == null || !left.containsKey(last) || !right.containsKey(last)) {
                skipped++;
                continue;
            }
            var gap = new TreeMap<String, Double>();
            for (var day : left.keySet()) {
                if (right.containsKey(day)) {
                    gap.put(day, left.get(day) - right.get(day));
                }
            }
            check("板块分化", pair[0] + " / " + pair[1], pair[0], "板块收盘快照", "个百分点",
                    pair[0] + "上涨占比 " + pct(left.get(last)) + "，" + pair[1] + " " + pct(right.get(last)), gap, 0);
        }
    }

    private void markets(DiscoveryTape tape) {
        Map<String, String> sources = new HashMap<>();
        for (var market : tape.markets()) {
            String name = NAMES.get(market.key());
            if (name != null) {
                prices.put(name, market.closes());
                sources.put(name, market.source());
            }
        }
        for (var day : tape.breadth()) {
            day.closes().forEach((key, price) -> {
                prices.computeIfAbsent(key, k -> new TreeMap<>()).put(day.day(), price);
                sources.put(key, "A 股主源收盘");
            });
        }
        for (var pair : MARKETS) {
            var a = prices.getOrDefault(pair[0], Map.of());
            var b = prices.getOrDefault(pair[1], Map.of());
            var days = a.keySet().stream().filter(d -> d.compareTo(through) <= 0 && b.containsKey(d)
                    && a.get(d) > 0 && b.get(d) > 0).sorted().toList();
            if (days.size() < MIN_PRIOR + 2) {
                skipped++;
                continue;
            }
            var gap = new TreeMap<String, Double>();
            double left = 0;
            double right = 0;
            for (int i = 1; i < days.size(); i++) {
                String day = days.get(i);
                String start = days.get(i - 1);
                left = change(a.get(start), a.get(day));
                right = change(b.get(start), b.get(day));
                gap.put(day, left - right);
            }
            String source = sources.get(pair[0]) + "、" + sources.get(pair[1]) + "，同日收盘存在时差";
            check("跨市涨跌差", pair[0] + " / " + pair[1], null, source, "个百分点",
                    "自共同收盘日 " + days.get(days.size() - 2) + " 起，" + pair[0] + " " + pct(left)
                            + "，" + pair[1] + " " + pct(right), gap, 0);
        }
    }

    private void industry(IndustryHistory.Series series) {
        boolean stock = series.feed() == IndustryFeed.WARRANT;
        String source = switch (series.feed()) {
            case FUTURES -> "新浪期货 · 连续合约收盘，换月可能影响涨跌";
            case WARRANT -> "东方财富 · 国内仓单数量，按源值计算增减";
            case FREIGHT -> "东方财富 · 航运指数";
        };
        var moves = new TreeMap<String, Double>();
        var prices = new TreeMap<>(series.values()).headMap(through, true);
        if (prices.size() < MIN_PRIOR + 2) {
            skipped++;
            return;
        }
        var end = prices.lastEntry();
        var start = prices.lowerEntry(end.getKey());
        var current = end;
        while (current != null) {
            var prev = prices.lowerEntry(current.getKey());
            if (prev == null) {
                break;
            }
            double a = prev.getValue();
            double b = current.getValue();
            moves.put(current.getKey(), stock ? b - a : change(a, b));
            current = prev;
        }
        check(stock ? "仓单增减" : series.feed() == IndustryFeed.FUTURES ? "期货涨跌" : "运价涨跌",
                series.name(), series.sector(), source + " · " + series.symbol(), stock ? "原值" : "%",
                "从 " + start.getKey() + " 的 " + start.getValue() + " 变为 " + end.getValue() + "（" + series.unit() + "）",
                moves, 0);
    }

    private void check(String kind, String name, String sector, String source, String unit, String detail,
                       NavigableMap<String, Double> values, int center) {
        if (values.size() <= MIN_PRIOR) {
            skipped++;
            return;
        }
        // Rank each date using only the prefix then available. Keep ordinary dates for controls.
        var days = List.copyOf(values.keySet());
        double[] data = values.values().stream().mapToDouble(MarketAnomalies::rounded).toArray();
        var eligible = new BitSet();
        int window = sector != null && kind.startsWith("板块") ? 64 : MAX_PRIOR;
        Event latest = null;
        for (int i = MIN_PRIOR; i < data.length; i++) {
            double value = data[i];
            int start = Math.max(0, i - window);
            int matches = 0;
            eligible.set(epochDay(days.get(i)));
            for (int j = start; j < i; j++) {
                if (value > center ? data[j] >= value : data[j] <= value) {
                    matches++;
                }
            }
            if (value != center && (matches + 1) * 20 <= i - start + 1) {
                latest = new Event(0, days.get(i), kind, name, sector, value, i - start, matches, null);
                events.add(latest);
            }
        }
        tracks.put(kind + "/" + name, eligible);
        if (values.lastKey().compareTo(earliest) < 0) {
            skipped++;
            return;
        }
        checked++;
        if (latest == null || !latest.day().equals(values.lastKey())) {
            return;
        }
        var now = values.lastEntry();
        int start = data.length - latest.prior() - 1;
        int extreme = start;
        for (int j = start + 1; j < data.length - 1; j++) {
            if (latest.value() > center ? data[j] > data[extreme] : data[j] < data[extreme]) {
                extreme = j;
            }
        }
        var recent = new TreeMap<String, Double>();
        for (var entry : values.descendingMap().entrySet()) {
            recent.put(entry.getKey(), rounded(entry.getValue()));
            if (recent.size() == 32) {
                break;
            }
        }
        List<DiscoveryTape.IndustryDay> context = new ArrayList<>();
        if (sector != null) {
            var names = kind.equals("板块分化") ? List.of(name.split(" / ")) : List.of(sector);
            for (String key : names) {
                quotes.stream().filter(row -> row.day().equals(now.getKey()) && row.name().equals(key))
                        .findFirst().ifPresent(context::add);
            }
        }
        signals.add(new Signal(kind, name, sector, source, unit, detail, days.get(start), latest.prior(), latest.matches(),
                days.get(extreme), data[extreme], recent, context));
    }

    private static double change(double start, double end) {
        return (end / start - 1) * 100;
    }

    private static String pct(double value) {
        return String.format(Locale.ROOT, "%.2f%%", value);
    }

    private static double rounded(double value) {
        return Math.round(value * 100) / 100d;
    }
}
