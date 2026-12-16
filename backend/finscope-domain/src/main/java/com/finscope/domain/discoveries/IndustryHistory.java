package com.finscope.domain.discoveries;

import com.finscope.common.enums.discoveries.IndustryFeed;

import java.util.List;
import java.util.Map;

public record IndustryHistory(List<Series> series, List<String> unavailable) {
    public record Panel(List<Series> series, List<String> unavailable, List<DiscoveryTape.IndustryDay> sectors,
                        List<DiscoveryTopic> topics) {}

    public record Series(String symbol, String name, String unit, String sector, IndustryFeed feed,
                         Map<String, Double> values) {}
}
