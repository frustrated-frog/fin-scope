package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.LivePanel.Row;
import com.finscope.domain.marketlive.LivePanel.Signal;
import com.finscope.domain.marketlive.MinuteLine;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

import static com.finscope.domain.marketlive.MinuteLine.*;

/** Each cut uses only complete, same-session series. Never rank two different sets of industries. */
final class PulseEngine {
    static final List<Integer> SPANS = List.of(1, 3, 5, 15, 30);
    private static final String START = "启动";
    private static final String WIDEN = "扩散";
    private static final String FADE = "退潮";
    private static final String ROTATE = "切换";
    static final String BENCHMARK = "sh000300";
    final Map<String, Series> all = new LinkedHashMap<>();
    private final Map<Integer, Map<String, Breadth>> observations;
    final int required;

    PulseEngine(Map<String, MinuteLine> lines, Map<Integer, Map<String, Breadth>> observations, int industries) {
        this.observations = observations;
        required = Math.max(5, (int) Math.ceil(industries * .8));
        lines.forEach((code, line) -> all.put(code, new Series(line)));
    }

    static final class Series {
        final MinuteLine line;
        final double[] prices = new double[CLOSE + 1];
        final double[] amounts = new double[CLOSE + 1];
        final int[] run = new int[CLOSE + 1];
        final int[] known = new int[CLOSE + 1];

        Series(MinuteLine line) {
            this.line = line;
            line.bars().forEach((time, bar) -> {
                prices[time] = bar.price();
                run[time] = run[time - 1] + 1;
                if (bar.amount() != null) {
                    amounts[time] = amounts[time - 1] + bar.amount();
                    known[time] = known[time - 1] + 1;
                }
            });
        }

        Double move(int t, int span) {
            return run[t] > span ? pct(prices[t], prices[t - span]) : null;
        }

        Double amount(int t, int span) {
            return run[t] > span && known[t] >= span ? amounts[t] - amounts[t - span] : null;
        }

        Double multiple(int t, int span) {
            Double previous = amount(t - span, span);
            Double current = amount(t, span);
            return previous == null || previous <= 0 || current == null ? null : round(current / previous);
        }

        double daily(int t) {
            return pct(prices[t], line.previous());
        }
    }

    static double round(double value) {
        return Math.round(value * 10000) / 10000d;
    }

    static double pct(double end, double start) {
        return round((end / start - 1) * 100);
    }

    Map<String, Integer> ranks(List<Series> group, int t) {
        if (group.size() < required) {
            return Map.of();
        }
        var daily = new HashMap<String, Double>();
        group.forEach(s -> daily.put(s.line.code(), s.daily(t)));
        return rankDaily(daily);
    }

    static Map<String, Integer> rankDaily(Map<String, Double> daily) {
        var ordered = daily.entrySet().stream().sorted(Map.Entry.<String, Double>comparingByValue().reversed()).toList();
        var result = new HashMap<String, Integer>();
        int rank = 1;
        for (int i = 0; i < ordered.size(); i++) {
            if (i > 0 && !ordered.get(i).getValue().equals(ordered.get(i - 1).getValue())) {
                rank = i + 1;
            }
            result.put(ordered.get(i).getKey(), rank);
        }
        return result;
    }

    Double breadth(Series s, int t) {
        var sample = observations.getOrDefault(t, Map.of()).get(s.line.code());
        // The industry directory has a capture time only. Reject inconsistent price snapshots.
        if (sample == null || s.prices[t] == 0 || Math.abs(sample.daily() - s.daily(t)) > .10) {
            return null;
        }
        return round(sample.percent());
    }

    private Signal detect(Series s, int t, int span, Integer from, Integer to, int size, Double benchmark) {
        Double move = s.move(t, span);
        if (move == null) {
            return null;
        }
        Double a = breadth(s, t - span);
        Double b = breadth(s, t);
        Double multiple = s.multiple(t, span);
        double unit = Math.sqrt(span);
        double scale = unit * (s.line.index() ? .10 : s.line.industry() ? .20 : .40);
        double magnitude = Math.abs(move) / scale;
        String phase;
        if (a != null && b != null && a < 55 && b >= 55 && b - a >= 12 && move >= .06 * unit) {
            phase = WIDEN;
        } else if (from != null && from > size * .25 && to <= size * .25 && from - to >= size * .10
                && move >= .08 * unit && benchmark != null && move - benchmark >= .06 * unit) {
            phase = START;
        } else if (from != null && from <= size * .25 && to > size * .25 && to - from >= size * .10
                && move <= -.08 * unit && benchmark != null && move - benchmark <= -.06 * unit) {
            phase = FADE;
        } else if (multiple != null && multiple >= 2 && magnitude >= .55) {
            phase = move > 0 ? "放量上行" : "放量下行";
        } else if (magnitude >= 1) {
            phase = move > 0 ? "急升" : "急跌";
        } else {
            return null;
        }
        double strength = magnitude + (from == null ? 0 : Math.abs(from - to) * 1.0 / size)
                + (multiple == null ? 0 : Math.min(3, multiple) * .1);
        return new Signal(time(t), s.line.code(), s.line.name(), phase, null, move, multiple, from, to, a, b, round(strength), List.of());
    }

    record Cut(Map<String, Integer> before, Map<String, Integer> rank, Map<String, Signal> events, Double benchmark) {}

    Cut cut(int t, int span) {
        var group = all.values().stream().filter(s -> s.line.industry() && s.run[t] > span).toList();
        var before = ranks(group, t - span);
        var rank = ranks(group, t);
        Double benchmark = all.containsKey(BENCHMARK) ? all.get(BENCHMARK).move(t, span) : null;
        var events = new HashMap<String, Signal>();
        Signal leader = null;
        Signal fading = null;
        for (var s : all.values()) {
            String code = s.line.code();
            var event = detect(s, t, span, before.get(code), rank.get(code), rank.size(), benchmark);
            if (event == null) {
                continue;
            }
            events.put(code, event);
            if (START.equals(event.phase()) && (leader == null || event.rank() < leader.rank())) {
                leader = event;
            }
            if (FADE.equals(event.phase()) && (fading == null || event.before() < fading.before())) {
                fading = event;
            }
        }
        if (leader != null && fading != null) {
            events.put(leader.code(), new Signal(leader.time(), leader.code(), leader.name(), ROTATE,
                    fading.name(), leader.move(), leader.multiple(), leader.before(), leader.rank(),
                    leader.upBefore(), leader.upNow(), leader.strength(), List.of()));
        }
        return new Cut(before, rank, events, benchmark);
    }

    record Frame(int ranked, List<Row> rows, List<Signal> signals) {}

    Frame frame(int end, int span) {
        var recent = new HashMap<String, Integer>();
        var events = new ArrayList<Signal>();
        for (int t = Math.max(OPEN, end - 59); t < end; t++) {
            if (tradingMinute(t)) {
                collect(events, recent, cut(t, span));
            }
        }
        var latest = cut(end, span);
        collect(events, recent, latest);
        var rows = new ArrayList<Row>();
        for (var s : all.values()) {
            String code = s.line.code();
            if (s.prices[end] == 0) {
                continue;
            }
            Signal event = latest.events.get(code);
            var moves = SPANS.stream().map(n -> s.move(end, n)).toList();
            var move = s.move(end, span);
            var excess = latest.benchmark == null || move == null ? null
                    : round((s.prices[end] / s.prices[end - span]
                    - all.get(BENCHMARK).prices[end] / all.get(BENCHMARK).prices[end - span]) * 100);
            rows.add(new Row(code, s.line.name(), s.prices[end], s.daily(end), moves, s.amount(end, span),
                    s.multiple(end, span), latest.before.get(code), latest.rank.get(code),
                    breadth(s, end - span), breadth(s, end), event == null ? null : event.phase(),
                    event == null ? null : event.counterpart(), excess));
        }
        var sorted = events.stream().sorted(Comparator.comparing(Signal::time).reversed()
                .thenComparing(Comparator.comparingDouble(Signal::strength).reversed()).thenComparing(Signal::code)).toList();
        return new Frame(latest.rank.size(), rows, group(sorted));
    }

    // Collapse simultaneous price waves only. Keep each structural transition independently inspectable.
    private List<Signal> group(List<Signal> sorted) {
        var groups = sorted.stream().collect(Collectors.groupingBy(e -> {
            String phase = cluster(e.phase());
            if (!phase.equals("急升") && !phase.equals("急跌")) {
                return e.time() + e.code();
            }
            var line = all.get(e.code()).line;
            return e.time() + phase + (line.industry() ? "行业" : line.index() ? "指数" : "自选");
        }, LinkedHashMap::new, Collectors.toList()));
        return groups.values().stream().map(items -> {
            var e = items.getFirst();
            if (items.size() == 1) {
                return e;
            }
            return new Signal(e.time(), e.code(), e.name(), cluster(e.phase()), null, e.move(), e.multiple(),
                    e.before(), e.rank(), e.upBefore(), e.upNow(), e.strength(),
                    items.stream().skip(1).map(Signal::code).toList());
        }).toList();
    }

    private String cluster(String phase) {
        return switch (phase) {
            case "放量上行" -> "急升";
            case "放量下行" -> "急跌";
            default -> phase;
        };
    }

    private void collect(List<Signal> events, Map<String, Integer> recent, Cut cut) {
        recent.keySet().retainAll(cut.events.keySet());
        for (var event : cut.events.values()) {
            Integer previous = recent.get(event.code());
            if (previous != null && cluster(events.get(previous).phase()).equals(cluster(event.phase()))) {
                events.set(previous, event);
            } else {
                recent.put(event.code(), events.size());
                events.add(event);
            }
        }
    }
}
