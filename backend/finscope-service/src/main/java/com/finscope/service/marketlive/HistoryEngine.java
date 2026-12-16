package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteSample;
import com.finscope.domain.marketlive.PulseHistory;
import com.finscope.domain.marketlive.PulseHistory.Measure;
import com.finscope.domain.marketlive.PulseHistory.Reading;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

import static com.finscope.domain.marketlive.MinuteLine.*;
import static com.finscope.domain.marketlive.MinuteSample.slot;
import static com.finscope.service.marketlive.PulseEngine.*;

final class HistoryEngine {
    private static final int MINIMUM = 10;
    private final int end;
    private final int start;
    private final int open;

    HistoryEngine(int minute, int span) {
        this.end = slot(minute);
        this.start = end - span;
        this.open = minute <= BREAK ? 0 : slot(RESUME + 1);
    }

    private record Point(double move, Double amount, Integer rank, Integer streak) {}

    PulseHistory read(PulseEngine engine, Map<LocalDate, Map<String, MinuteSample>> history, boolean sameSide) {
        if (start < open) {
            return new PulseHistory(history.size(), MINIMUM, null, List.of());
        }
        var now = new HashMap<String, MinuteSample>();
        engine.all.forEach((code, s) -> now.put(code, MinuteSample.from(s.line)));
        Set<String> industries = new HashSet<>();
        now.forEach((code, s) -> {
            if (code.startsWith("bk_") && valid(s)) {
                industries.add(code);
            }
        });
        if (industries.size() < engine.required) {
            industries.clear();
        }
        var current = points(now, industries);
        var index = current.get(BENCHMARK);
        Map<String, List<Point>> samples = new HashMap<>();
        for (var day : history.values()) {
            var past = points(day, industries);
            var reference = past.get(BENCHMARK);
            if (sameSide && (index == null || reference == null || Math.signum(index.move) != Math.signum(reference.move))) {
                continue;
            }
            past.forEach((code, p) -> samples.computeIfAbsent(code, key -> new ArrayList<>()).add(p));
        }
        var rows = new ArrayList<Reading>();
        current.forEach((code, p) -> {
            var prior = samples.getOrDefault(code, List.of());
            rows.add(new Reading(code, measure(p, prior, Point::move), measure(p, prior, Point::amount),
                    measure(p, prior, Point::rank), measure(p, prior, Point::streak)));
        });
        return new PulseHistory(history.size(), MINIMUM, index == null ? null : index.move, rows);
    }

    private Measure measure(Point p, List<Point> prior, Function<Point, Number> field) {
        Number value = field.apply(p);
        if (value == null) {
            return null;
        }
        int count = 0;
        double below = 0;
        double magnitude = Math.abs(value.doubleValue());
        for (var sample : prior) {
            Number previous = field.apply(sample);
            if (previous != null) {
                double other = Math.abs(previous.doubleValue());
                below += other < magnitude ? 1 : other == magnitude ? .5 : 0;
                count++;
            }
        }
        return new Measure(value.doubleValue(), count, count < MINIMUM ? null : round(100 * below / count));
    }

    private boolean valid(MinuteSample sample) {
        if (sample == null) {
            return false;
        }
        for (int i = start; i <= end; i++) {
            if (sample.prices()[i] <= 0) {
                return false;
            }
        }
        return true;
    }

    private Map<String, Point> points(Map<String, MinuteSample> data, Set<String> industries) {
        boolean comparable = !industries.isEmpty() && industries.stream().allMatch(code -> valid(data.get(code)));
        var from = comparable ? ranks(data, industries, start) : Map.<String, Integer>of();
        var to = comparable ? ranks(data, industries, end) : Map.<String, Integer>of();
        var result = new HashMap<String, Point>();
        data.forEach((code, sample) -> {
            if (!valid(sample)) {
                return;
            }
            double amount = 0;
            for (int i = start + 1; i <= end; i++) {
                amount += sample.amounts()[i];
            }
            var prices = sample.prices();
            result.put(code, new Point(pct(prices[end], prices[start]), Double.isFinite(amount) ? round(amount) : null,
                    from.containsKey(code) ? from.get(code) - to.get(code) : null, streak(prices)));
        });
        return result;
    }

    private Integer streak(double[] prices) {
        int direction = Double.compare(prices[end], prices[end - 1]);
        if (direction == 0) {
            return 0;
        }
        int i = end;
        while (i > open) {
            if (prices[i - 1] == 0) {
                return null;
            }
            if (Double.compare(prices[i], prices[i - 1]) != direction) {
                break;
            }
            i--;
        }
        return direction * (end - i);
    }

    private Map<String, Integer> ranks(Map<String, MinuteSample> data, Collection<String> codes, int at) {
        var daily = new HashMap<String, Double>();
        for (String code : codes) {
            var s = data.get(code);
            daily.put(code, pct(s.prices()[at], s.previous()));
        }
        return PulseEngine.rankDaily(daily);
    }
}
