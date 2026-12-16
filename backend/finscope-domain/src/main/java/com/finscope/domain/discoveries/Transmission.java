package com.finscope.domain.discoveries;

import java.util.List;

public record Transmission(String day, String quarter, String priorQuarter, String valuation, String base, List<Route> routes,
                           List<String> warnings) {
    public record Route(String name, String question, String caveat, List<Leg> stages,
                        List<Period> periods, List<String> dates) {}
    public record Leg(String name, String unit, String source, List<Double> values, Earnings earnings) {}
    public record Earnings(int count, Double revenue, Double profit, Double previous, Double implied, Double pe) {}
    public record Period(int span, String start, List<Double> changes, List<Double> flows) {}
}
