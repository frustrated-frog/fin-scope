package com.finscope.domain.discoveries;

import java.util.List;
import java.util.Map;

/** Immutable observations. Null measurements signify missing coverage. */
public record DiscoveryTape(List<IndexDay> breadth, List<IndustryDay> sectors,
                            List<Series> markets, List<Seat> seats) {
    public record IndexDay(String day, int rising, int total, Double median, String source,
                           Map<String, Double> closes) {}

    public record IndustryDay(String day, String code, String name, Double move, Double week,
                              Double month, Double inflow, Double participation) {}

    public record Series(String key, String source, Map<String, Double> closes) {}

    public record Seat(String day, String code, String name, String reason, String direction,
                       int rank, String seat, String net, String change) {}
}
