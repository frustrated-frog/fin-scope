package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.PulseStructure;
import com.finscope.domain.marketlive.PulseStructure.*;
import com.finscope.service.marketlive.PulseEngine.Series;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;

import static com.finscope.domain.marketlive.MinuteLine.*;
import static com.finscope.service.marketlive.PulseEngine.*;

/** Uses only observations through the selected minute, including when scanning earlier splits. */
final class StructureEngine {
    private final PulseEngine engine;
    private final List<Series> industries;

    StructureEngine(PulseEngine engine) {
        this.engine = engine;
        industries = engine.all.values().stream().filter(s -> s.line.industry()).toList();
    }

    PulseStructure read(int end, int span) {
        var splits = new ArrayList<Market>();
        for (int t = OPEN + span; t < end; t++) {
            if (tradingMinute(t) && tradingMinute(t - span)) {
                var earlier = market(t, span, false);
                if (earlier.split()) {
                    splits.add(earlier);
                }
            }
        }
        var current = market(end, span, true);
        if (current.split()) {
            splits.add(current);
        }
        var contrasts = contrasts(current, span);
        var windows = new ArrayList<Interval>();
        windows.add(new Interval(end, span));
        windows.addFirst(new Interval(end - span, span));
        var paired = comparable(windows);
        // Extend the sparkline only when earlier intervals cover this exact same universe.
        for (int i = 2; i < 4 && paired.size() >= engine.required; i++) {
            var previous = new Interval(end - i * span, span);
            if (paired.stream().anyMatch(s -> previous.amount(s) == null) || total(paired, previous) <= 0) {
                break;
            }
            windows.addFirst(previous);
        }
        Migration sessions = null;
        if (end > RESUME + 1) {
            var halves = List.of(new Interval(BREAK, BREAK - OPEN), new Interval(end, end - RESUME - 1));
            sessions = migration(halves, comparable(halves));
        }
        return new PulseStructure(current, splits.reversed(), contrasts, migration(windows, paired), sessions);
    }

    private Market market(int t, int span, boolean withRanks) {
        var valid = industries.stream().filter(s -> s.run[t] > span).toList();
        var index = engine.all.get(BENCHMARK);
        Double benchmark = index == null ? null : index.move(t, span);
        if (valid.size() < engine.required) {
            return new Market(t, benchmark, null, valid.size(), 0, 0, null, null, 0, false);
        }
        double[] moves = new double[valid.size()];
        int up = 0;
        int down = 0;
        for (int i = 0; i < valid.size(); i++) {
            var s = valid.get(i);
            double move = s.move(t, span);
            moves[i] = move;
            up += move > 0 ? 1 : 0;
            down += move < 0 ? 1 : 0;
        }
        Double leading = null;
        Double rest = null;
        int heads = 0;
        if (withRanks) {
            var ranks = engine.ranks(valid, t - span);
            var headMoves = new double[valid.size()];
            var others = new double[valid.size()];
            int tail = 0;
            for (int i = 0; i < valid.size(); i++) {
                if (ranks.get(valid.get(i).line.code()) <= valid.size() * .25) {
                    headMoves[heads++] = moves[i];
                } else {
                    others[tail++] = moves[i];
                }
            }
            leading = median(headMoves, heads);
            rest = median(others, tail);
        }
        double median = median(moves, moves.length);
        boolean split = benchmark != null && benchmark * median < 0
                && Math.abs(benchmark - median) >= .10 * Math.sqrt(span)
                && (benchmark > 0 ? down : up) >= valid.size() * .65;
        return new Market(t, benchmark, median, valid.size(), up, down,
                leading, rest, heads, split);
    }

    private Double median(double[] values, int to) {
        if (to == 0) {
            return null;
        }
        Arrays.sort(values, 0, to);
        return round((values[(to - 1) / 2] + values[to / 2]) / 2);
    }

    private List<Contrast> contrasts(Market current, int span) {
        var rows = new ArrayList<Contrast>();
        int t = current.minute();
        for (var s : industries) {
            var move = s.move(t, span);
            if (move == null) {
                continue;
            }
            String code = s.line.code();
            if (current.median() != null && Math.max(current.up(), current.down()) >= current.count() * .65
                    && move * current.median() < 0 && Math.abs(move) >= .08 * Math.sqrt(span)) {
                rows.add(new Contrast(code, move > 0 ? "逆势走强" : "逆势走弱", move, List.of(current.median())));
            }
            Double up = engine.breadth(s, t);
            if (up != null && up <= 35 && s.daily(t) >= .3 && move > 0) {
                rows.add(new Contrast(code, "少数股上涨", move, List.of(s.daily(t), up)));
            }
            if (move > 0 && newHigh(s, t, span)) {
                var amounts = List.of(s.amount(t - 2 * span, span), s.amount(t - span, span), s.amount(t, span));
                rows.add(new Contrast(code, "缩量新高", move, amounts));
            }
        }
        rows.sort(Comparator.comparingDouble((Contrast r) -> -Math.abs(r.move())).thenComparing(Contrast::code));
        return rows;
    }

    private boolean newHigh(Series s, int t, int span) {
        Double first = s.amount(t - 2 * span, span);
        Double middle = s.amount(t - span, span);
        Double last = s.amount(t, span);
        if (first == null || middle == null || last == null || first <= middle || middle <= last
                || last > .75 * first || last <= 0) {
            return false;
        }
        for (int i = OPEN; i < t; i++) {
            if (tradingMinute(i) && (s.prices[i] == 0 || s.prices[i] >= s.prices[t])) {
                return false;
            }
        }
        return true;
    }

    private record Interval(int end, int span) {
        Double amount(Series series) {
            return series.amount(end, span);
        }
    }

    private List<Series> comparable(List<Interval> intervals) {
        return industries.stream().filter(s -> intervals.stream().allMatch(i -> i.amount(s) != null)).toList();
    }

    private double total(List<Series> paired, Interval interval) {
        return paired.stream().mapToDouble(interval::amount).sum();
    }

    private Migration migration(List<Interval> intervals, List<Series> paired) {
        if (paired.size() < engine.required) {
            return null;
        }
        var totals = intervals.stream().map(i -> total(paired, i)).toList();
        if (totals.stream().anyMatch(v -> v <= 0)) {
            return null;
        }
        var shares = new ArrayList<Share>();
        for (var s : paired) {
            var values = new ArrayList<Double>();
            for (int j = 0; j < intervals.size(); j++) {
                values.add(round(intervals.get(j).amount(s) * 100 / totals.get(j)));
            }
            shares.add(new Share(s.line.code(), values));
        }
        return new Migration(intervals.stream().map(Interval::end).toList(), totals, shares);
    }
}
