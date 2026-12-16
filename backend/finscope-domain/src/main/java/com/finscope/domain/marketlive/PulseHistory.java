package com.finscope.domain.marketlive;

import java.util.List;

public record PulseHistory(int days, int minimum, Double benchmark, List<Reading> rows) {
    public record Reading(String code, Measure move, Measure amount, Measure rank, Measure streak) {}

    /** Percentile of magnitude; the displayed observation retains its sign. */
    public record Measure(double value, int count, Double percentile) {}
}
