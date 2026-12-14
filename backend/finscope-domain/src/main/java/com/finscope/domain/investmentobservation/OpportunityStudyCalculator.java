package com.finscope.domain.investmentobservation;

import com.finscope.common.enums.investmentobservation.ReactionEventSubtype;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.TreeMap;
import java.util.function.ToDoubleFunction;

import static com.finscope.domain.investmentobservation.OpportunityStudy.*;

/** 先按当时能知道的事件去重，再读取结果。每个入场日等权，避免集中披露日主导均值。 */
public record OpportunityStudyCalculator(long id, ReactionEventSubtype subtype, LocalDateTime asOf,
                                         int exit, int costBp, boolean afternoon, boolean isolated) {
    private static final int MIN_DATES = 3;
    private static final LocalTime CLOSE = LocalTime.of(15, 0);

    public OpportunityStudyCalculator {
        if (id <= 0 || subtype == null || !subtype.isSpecific() || asOf == null || (exit != 3 && exit != 5)
                || costBp < 0 || costBp > 200) {
            throw new IllegalArgumentException("请选择明确事件子类、3 或 5 日窗口及 0 至 200 个基点的往返成本");
        }
    }

    public LocalDate from() {
        return asOf.toLocalDate().minusDays(180);
    }

    public LocalTime cutoff() {
        return afternoon ? LocalTime.of(14, 45) : LocalTime.of(9, 30);
    }

    public OpportunityStudy calculate(List<OpportunityObservation> earlier) {
        int repeats = 0, late = 0, mixed = 0, pending = 0, missing = 0, included = 0;
        var events = new HashSet<String>();
        var windows = new HashSet<String>();
        var groups = new TreeMap<LocalDate, List<Result>>(Comparator.reverseOrder());
        var eligible = earlier.stream().filter(this::visible).sorted(Comparator.comparing(OpportunityObservation::published)
                .thenComparingLong(OpportunityObservation::id)).toList();
        for (var item : eligible) {
            if (!events.add(item.code() + "|" + item.event())) {
                repeats++;
                continue;
            }
            if (item.entryDate() == null || item.exitDate() == null || !item.exitDate().isAfter(item.entryDate())) {
                missing++;
                continue;
            }
            var deadline = item.entryDate().atTime(cutoff());
            if (item.backfill() || item.captured() == null || !item.captured().isBefore(deadline)
                    || !item.registered().isBefore(deadline) || !item.published().isBefore(deadline)) {
                late++;
                continue;
            }
            if (!windows.add(item.code() + "|" + item.entryDate())) {
                repeats++;
                continue;
            }
            if (isolated && item.mixed()) {
                mixed++;
                continue;
            }
            if (!item.exitDate().atTime(CLOSE).isBefore(asOf)) {
                pending++;
                continue;
            }
            if (item.failed() || !valid(item.entryStock()) || !valid(item.entryIndex())
                    || !valid(item.exitStock()) || !valid(item.exitIndex())) {
                missing++;
                continue;
            }
            double net = rebase(item.entryStock(), item.exitStock()) - costBp / 100d;
            double index = rebase(item.entryIndex(), item.exitIndex());
            var example = new Example(item.id(), item.name(), item.code(), net, net - index);
            groups.computeIfAbsent(item.entryDate(), key -> new ArrayList<>())
                    .add(new Result(item.exitDate(), item.exitStock() - item.exitIndex(), index, example));
            included++;
        }
        var days = new ArrayList<Day>();
        if (groups.size() >= MIN_DATES) {
            groups.forEach((entry, values) -> days.add(day(entry, values)));
        }
        return new OpportunityStudy(id, subtype, asOf, from(), exit, costBp, afternoon, isolated, eligible.size(),
                repeats, late, mixed, pending, missing, included, groups.size(),
                days.isEmpty() ? null : (int) days.stream().filter(day -> day.netPp() > 0).count(),
                mean(days, Day::fullPp), mean(days, Day::netPct), mean(days, Day::indexPct),
                mean(days, Day::netPp), median(days), days);
    }

    private boolean visible(OpportunityObservation item) {
        return item.id() != id && item.published() != null && item.registered() != null
                && !item.published().toLocalDate().isBefore(from()) && item.published().isBefore(asOf)
                && item.registered().isBefore(asOf) && (item.captured() == null || item.captured().isBefore(asOf));
    }

    private boolean valid(Double value) {
        return value != null && Double.isFinite(value) && value > -100;
    }

    private double rebase(double start, double end) {
        return 100 * (end - start) / (100 + start);
    }

    private record Result(LocalDate exit, double full, double index, Example example) { }

    private Day day(LocalDate date, List<Result> values) {
        double full = values.stream().mapToDouble(Result::full).average().orElseThrow();
        double index = values.stream().mapToDouble(Result::index).average().orElseThrow();
        double net = values.stream().mapToDouble(value -> value.example().netPct()).average().orElseThrow();
        return new Day(date, values.getFirst().exit(), values.size(), full, net, index, net - index,
                values.stream().limit(5).map(Result::example).toList());
    }

    private Double mean(List<Day> days, ToDoubleFunction<Day> metric) {
        return days.isEmpty() ? null : days.stream().mapToDouble(metric).average().orElseThrow();
    }

    private Double median(List<Day> days) {
        if (days.isEmpty()) {
            return null;
        }
        var ordered = days.stream().mapToDouble(Day::netPp).sorted().toArray();
        return (ordered[(ordered.length - 1) / 2] + ordered[ordered.length / 2]) / 2;
    }
}
