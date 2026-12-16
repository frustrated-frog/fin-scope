package com.finscope.domain.discoveries;

import java.util.List;
import java.util.Map;

public record DiscoveryRadar(String scannedAt, int checked, int skipped, List<String> unavailable,
                             List<Signal> signals) {
    public record Signal(String kind, String name, String sector, String source, String unit, String detail,
                         String start, int prior, int matches, String extremeDay, double extreme,
                         Map<String, Double> recent, List<DiscoveryTape.IndustryDay> sectors) {}
}
