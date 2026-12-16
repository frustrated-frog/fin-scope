package com.finscope.domain.marketlive;

import java.util.List;

/** Percent shares use a single common universe. Missing measurements stay null. */
public record PulseStructure(Market current, List<Market> splits, List<Contrast> contrasts,
                             Migration windows, Migration sessions) {
    public record Market(int minute, Double benchmark, Double median, int count, int up, int down,
                         Double leading, Double rest, int leaders, boolean split) {}

    public record Contrast(String code, String kind, double move, List<Double> evidence) {}

    public record Migration(List<Integer> ends, List<Double> totals, List<Share> shares) {}

    public record Share(String code, List<Double> percent) {}
}
