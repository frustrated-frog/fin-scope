package com.finscope.service.discoveries;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.dao.discoveries.DiscoveryRepository;
import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.DiscoveryRadar;
import com.finscope.domain.discoveries.DiscoveryTape;
import com.finscope.domain.discoveries.IndustryHistory;
import com.finscope.domain.discoveries.DiscoveryTape.IndexDay;
import com.finscope.domain.discoveries.DiscoveryTape.Series;
import com.finscope.domain.discoveries.DiscoveryTopic;
import com.finscope.rpc.discoveries.IndustrySnapshotClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

@Service
public class DiscoveryService {
    private static final ZoneId SHANGHAI = ZoneId.of("Asia/Shanghai");
    private static final int REPORT_LIMIT = 50000;
    @Resource
    private DiscoveryRepository repository;
    @Resource
    private IndustrySnapshotClient industry;
    @Resource
    private IndustryArchive archive;
    @Resource
    private ObjectMapper json;
    @Resource
    private IndustryHistoryService history;
    private volatile Scan latest;

    record Scan(IndustryHistory input, MarketAnomalies.Analysis analysis, IndustryHistory.Panel panel,
                List<DiscoveryTape.IndustryDay> sectors) {}

    public DiscoveryRadar radar() {
        return current().analysis().radar();
    }

    public IndustryHistory.Panel indicators() {
        return current().panel();
    }

    Scan current() {
        Scan cached = latest;
        return cached == null || cached.input() != history.history() ? scan(false) : cached;
    }

    @Scheduled(initialDelayString = "${finscope.discoveries.radar-delay-ms:2000}", fixedDelay = 300000)
    public void refreshRadar() {
        scan(true);
    }

    private synchronized Scan scan(boolean scheduled) {
        var input = history.history();
        if (!scheduled && latest != null && latest.input() == input) {
            return latest;
        }
        var tape = quotes(false);
        var analysis = MarketAnomalies.analyze(tape, input, LocalDateTime.now(SHANGHAI));
        var topics = TopicDigest.collect(List.of(), false, archive.readings()).topics();
        var linked = new HashSet<String>();
        linked.add("电池");
        topics.forEach(topic -> linked.add(topic.sector()));
        input.series().forEach(row -> linked.add(row.sector()));
        var sectors = tape.sectors().stream().filter(row -> linked.contains(row.name())).toList();
        var panel = new IndustryHistory.Panel(input.series(), input.unavailable(), sectors, topics);
        latest = new Scan(input, analysis, panel, tape.sectors());
        return latest;
    }

    public DiscoveryTape tape() {
        return quotes(true);
    }

    private DiscoveryTape quotes(boolean includeSeats) {
        return new DiscoveryTape(repository.breadth().stream().map(this::breadth).toList(),
                repository.sectors(), repository.series().stream().map(this::series).toList(),
                includeSeats ? repository.institutionalSeats() : List.of());
    }

    public DiscoveryTopic.Digest digest() {
        LocalDateTime now = LocalDateTime.now(SHANGHAI);
        var rows = repository.headlines(now.toLocalDate().minusDays(13).toString(), now.toString(), REPORT_LIMIT);
        return TopicDigest.collect(rows, rows.size() == REPORT_LIMIT, archive.readings());
    }

    public JsonNode industries() {
        return industry.load();
    }

    private IndexDay breadth(Map<String, Object> row) {
        String day = row.get("day").toString();
        JsonNode data = read(row);
        Map<String, Double> closes = new LinkedHashMap<>();
        for (JsonNode index : data.path("indices")) {
            if (day.equals(index.path("businessDate").asText()) && index.path("close").asDouble() > 0) {
                closes.put(index.path("name").asText(), index.path("close").asDouble());
            }
        }
        var median = data.path("medianChangePct");
        return new IndexDay(day, data.path("advanceCount").asInt(), data.path("validCount").asInt(),
                median.isNumber() ? median.doubleValue() : null, data.path("sourceCode").asText(), closes);
    }

    private Series series(Map<String, Object> row) {
        JsonNode data = read(row);
        String key = row.get("symbol").toString();
        Map<String, Double> closes = new TreeMap<>();
        data.path("closes").fields().forEachRemaining(entry -> {
            if (entry.getValue().isNumber() && entry.getValue().asDouble() > 0) {
                closes.put(entry.getKey(), entry.getValue().asDouble());
            }
        });
        return new Series(key, data.path("source").asText(), closes);
    }

    private JsonNode read(Map<String, Object> row) {
        try {
            return json.readTree(row.get("payload").toString());
        } catch (JsonProcessingException error) {
            throw new IllegalStateException("市场发现快照无法解析", error);
        }
    }
}
