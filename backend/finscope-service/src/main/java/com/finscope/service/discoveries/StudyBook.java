package com.finscope.service.discoveries;

import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.common.enums.discoveries.IndustryIndicator;
import com.finscope.common.exception.ResourceNotFoundException;
import com.finscope.domain.discoveries.DiscoveryStudy.Comparison;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryStudy.Outcome;
import com.finscope.domain.discoveries.DiscoveryStudy.Review;
import com.finscope.domain.discoveries.DiscoveryStudy.Window;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.Set;
import java.util.TreeMap;

/** Immutable after publication. Prices and control sets are shared by all events in a scan. */
final class StudyBook {
    private static final List<Integer> SPANS = List.of(1, 3, 5, 10, 20);
    final List<String> calendar;
    private final Map<String, Map<String, Double>> prices = new HashMap<>();
    private final Map<String, Map<String, Double>> flows = new HashMap<>();
    private final Map<Long, Event> events = new HashMap<>();
    private final Map<String, Map<String, Event>> byDay = new HashMap<>();
    private final Map<String, BitSet> eligible;
    private final Map<Long, Map<Integer, Outcome>> settled = new HashMap<>();
    private final String through;

    StudyBook(DiscoveryService.Scan scan, Map<String, NavigableMap<String, Double>> history,
              List<Event> records, List<Outcome> outcomes, Map<String, BitSet> eligible, String through) {
        this.eligible = eligible;
        this.through = through;
        prices.putAll(scan.analysis().prices());
        prices.putAll(history);
        scan.input().series().forEach(row -> prices.put(row.symbol(), row.values()));
        calendar = series("沪深300").keySet().stream().filter(day -> day.compareTo(through) <= 0).sorted().toList();
        for (var row : scan.sectors()) {
            if (row.inflow() != null) {
                flows.computeIfAbsent(row.name(), key -> new HashMap<>()).put(row.day(), row.inflow());
            }
        }
        for (var e : records) {
            events.put(e.id(), e);
            byDay.computeIfAbsent(e.seriesKey(), k -> new TreeMap<>()).put(e.day(), e);
        }
        outcomes.forEach(this::remember);
    }

    Set<Long> completed() {
        return Set.copyOf(settled.keySet());
    }

    private void remember(Outcome result) {
        settled.computeIfAbsent(result.eventId(), key -> new HashMap<>()).put(result.span(), result);
    }

    private Map<String, Double> series(String name) {
        return prices.getOrDefault(name, Map.of());
    }

    List<Double> values(String name, List<String> dates) {
        return dates.stream().map(series(name)::get).toList();
    }

    Double flow(String name, List<String> days, int start, int span) {
        var byDate = flows.get(name);
        if (byDate == null) {
            return null;
        }
        double sum = 0;
        for (int i = start + 1; i <= start + span; i++) {
            var amount = byDate.get(days.get(i));
            if (amount == null) {
                return null;
            }
            sum += amount;
        }
        return round(sum / 1e8);
    }

    static Double delta(Double start, Double end, boolean absolute) {
        if (start == null || end == null || (!absolute && start <= 0)) {
            return null;
        }
        return round(absolute ? end - start : (end / start - 1) * 100);
    }

    private static double round(double value) {
        return Math.round(value * 10000) / 10000d;
    }

    static Double median(List<Double> values) {
        if (values.isEmpty()) {
            return null;
        }
        var ordered = values.stream().sorted().toList();
        int i = ordered.size() / 2;
        return round((ordered.get(i) + ordered.get((ordered.size() - 1) / 2)) / 2);
    }

    private Double change(String name, String start, String end) {
        var row = series(name);
        return delta(row.get(start), row.get(end), false);
    }

    private record Path(String left, String right, boolean cross, List<String> dates,
                        IndustryIndicator material, IndustryIndicator stock) {}

    private Path path(Event event) {
        boolean cross = event.kind().equals("跨市涨跌差");
        String[] pair = event.name().split(" / ");
        String left = cross ? pair[0] : event.sector();
        String right = pair.length > 1 ? pair[1] : null;
        var days = cross ? series(left).keySet().stream()
                .filter(day -> day.compareTo(through) <= 0 && series(right).containsKey(day)).sorted().toList() : calendar;
        var inputs = cross ? List.<IndustryIndicator>of() : IndustryRoutes.inputs(event.name(), left);
        var material = inputs.stream().filter(i -> i.feed != IndustryFeed.WARRANT && i.label.equals(event.name()))
                .findFirst().orElse(inputs.isEmpty() ? null : inputs.getFirst());
        var stock = inputs.stream().filter(i -> i.feed == IndustryFeed.WARRANT).findFirst().orElse(null);
        return new Path(left, right, cross, days, material, stock);
    }

    private Outcome evaluate(Event event, Path path, int start, int span) {
        if (start < 0 || start + span >= path.dates.size()) {
            return null;
        }
        String a = event.day();
        String b = path.dates.get(start + span);
        Double left = change(path.left, a, b);
        Double right = path.right == null ? null : change(path.right, a, b);
        Double benchmark = change("沪深300", a, b);
        if (left == null || (path.right != null && right == null) || (!path.cross && benchmark == null)) {
            return null;
        }
        var stock = path.stock == null ? Map.<String, Double>of() : series(path.stock.symbol);
        return new Outcome(event.id(), span, b, left, right, benchmark, flow(path.left, path.dates, start, span),
                flow(path.right, path.dates, start, span), path.material == null ? null : change(path.material.symbol, a, b),
                delta(stock.get(a), stock.get(b), true));
    }

    // Preserve completed windows. Late sources may only fill missing evidence at the same endpoint.
    List<Outcome> settle() {
        var changes = new ArrayList<Outcome>();
        for (Event event : events.values()) {
            Path path = path(event);
            int start = Collections.binarySearch(path.dates, event.day());
            for (int span : SPANS) {
                Outcome row = evaluate(event, path, start, span);
                if (row == null) {
                    continue;
                }
                var old = settled.getOrDefault(event.id(), Map.of()).get(span);
                if (old != null) {
                    if (!old.end().equals(row.end())) {
                        continue;
                    }
                    row = new Outcome(old.eventId(), span, old.end(), old.left(), old.right(),
                            keep(old.benchmark(), row.benchmark()), keep(old.leftFlow(), row.leftFlow()),
                            keep(old.rightFlow(), row.rightFlow()), keep(old.material(), row.material()),
                            keep(old.stock(), row.stock()));
                }
                if (!row.equals(old)) {
                    changes.add(row);
                    remember(row);
                }
            }
        }
        return changes;
    }

    private static Double keep(Double known, Double next) {
        return known == null ? next : known;
    }

    Review review(long id) {
        var event = events.get(id);
        if (event == null) {
            throw new ResourceNotFoundException("未找到这次异象，请更新列表");
        }
        Path path = path(event);
        var triggers = byDay.get(event.seriesKey());
        var dates = eligible.getOrDefault(event.seriesKey(), new BitSet());
        int cutoff = MarketAnomalies.epochDay(event.day());
        var candidates = dates.stream().takeWhile(i -> i < cutoff)
                .mapToObj(i -> LocalDate.ofEpochDay(i).toString()).filter(day -> !triggers.containsKey(day)).toList();
        int index = Collections.binarySearch(path.dates, event.day());
        int center = event.kind().equals("板块广度") ? 50 : 0;
        var windows = new ArrayList<Window>();
        for (int span : SPANS) {
            var samples = new ArrayList<Double>();
            var ordinary = new ArrayList<Double>();
            for (Event past : triggers.values()) {
                if (past.day().compareTo(event.day()) >= 0 || (past.value() - center) * (event.value() - center) <= 0) {
                    continue;
                }
                var out = settled.getOrDefault(past.id(), Map.of()).get(span);
                if (out != null && out.end().compareTo(event.day()) <= 0 && out.spread() != null) {
                    samples.add(out.spread());
                }
            }
            for (String day : candidates) {
                int from = Collections.binarySearch(path.dates, day);
                if (from < 0 || from + span >= path.dates.size()) {
                    continue;
                }
                String end = path.dates.get(from + span);
                if (end.compareTo(event.day()) > 0) {
                    continue;
                }
                Double a = change(path.left, day, end);
                Double b = change(path.right == null ? "沪深300" : path.right, day, end);
                if (a != null && b != null) {
                    ordinary.add(a - b);
                }
            }
            var result = settled.getOrDefault(event.id(), Map.of()).get(span);
            String end = index < 0 ? "" : index + span < path.dates.size() ? path.dates.get(index + span) : null;
            windows.add(new Window(span, result == null ? end : result.end(), result, stats(samples), stats(ordinary)));
        }
        return new Review(event, path.left, path.right, path.cross, path.material == null ? null : path.material.label,
                path.stock == null ? null : path.stock.label, windows);
    }

    private static Comparison stats(List<Double> values) {
        return new Comparison(values.size(), median(values), (int) values.stream().filter(n -> n > 0).count());
    }
}
