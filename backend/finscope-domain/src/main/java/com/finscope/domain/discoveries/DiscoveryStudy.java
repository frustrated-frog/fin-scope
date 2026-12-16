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

    public record Track(String kind, String name, String sector, Map<String, Double> eligible) {}
}
