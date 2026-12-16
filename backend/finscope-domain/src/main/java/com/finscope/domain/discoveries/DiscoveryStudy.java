package com.finscope.domain.discoveries;

import java.util.List;
import java.util.Map;

public record DiscoveryStudy(String scannedAt, String asOf, List<Event> events, List<String> warnings) {
    /** The trigger is immutable even when the upstream series is subsequently revised. */
    public record Event(long id, String day, String kind, String name, String sector, double value,
                        int prior, int matches, String seen) {
        public String key() {
            return kind + "/" + name + "/" + day;
        }
    }

    public record Review(Event event, String left, String right, boolean crossMarket, String indicator,
                         String warrant, List<Window> windows) {}

    public record Window(int span, String end, Outcome outcome, Comparison similar, Comparison ordinary) {}

    public record Comparison(int count, Double median, int positive) {}

    public record Outcome(long eventId, int span, String end, double left, Double right, Double benchmark,
                          Double leftFlow, Double rightFlow, Double material, Double stock) {
        public Double spread() {
            Double reference = right != null ? right : benchmark;
            return reference == null ? null : left - reference;
        }
    }

    public record Track(String kind, String name, String sector, Map<String, Double> eligible) {}
}
