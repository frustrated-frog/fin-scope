package com.finscope.domain.discoveries;

import java.util.List;
import java.util.Map;

public record DiscoveryTopic(String name, String sector, String unit, boolean macro,
                             Map<String, Integer> counts, List<Story> stories, List<Reading> readings) {
    public record Story(String published, String title, String excerpt, String source, String url) {}
    public record Reading(double value, Story story) {}
    public record Digest(Map<String, Integer> totals, List<DiscoveryTopic> topics, boolean truncated) {}
}
