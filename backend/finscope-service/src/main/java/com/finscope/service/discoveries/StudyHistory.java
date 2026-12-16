package com.finscope.service.discoveries;

import com.finscope.dao.discoveries.IndustryArchive;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.rpc.discoveries.SectorCloseClient;
import com.finscope.rpc.quote.PythonDailyBarClient;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

@Service
@Slf4j
public class StudyHistory {
    @Resource
    private IndustryArchive archive;
    @Resource
    private PythonDailyBarClient daily;
    @Resource
    private SectorCloseClient sectors;

    record Prices(Map<String, NavigableMap<String, Double>> data, List<String> warnings) {}

    Prices load(List<IndustryDay> quotes, List<Event> events, LocalDate through) {
        Map<String, Integer> codes = new HashMap<>();
        for (var row : quotes) {
            if (row.code().matches("88[0-9]{4}")) {
                codes.putIfAbsent(row.name(), Integer.parseInt(row.code()));
            }
        }
        var stored = archive.closes();
        var warnings = new ArrayList<String>();
        Map<String, NavigableMap<String, Double>> result = new HashMap<>();
        var benchmark = stored.computeIfAbsent(300, key -> new TreeMap<>());
        if (!benchmark.containsKey(through.toString())) {
            try {
                var history = daily.fetchHistory("000300", "SH", 500, false);
                var rows = new TreeMap<LocalDate, Double>();
                for (var bar : history.getBars()) {
                    if (!bar.getTradeDate().isAfter(through)) {
                        rows.put(bar.getTradeDate(), bar.getClose().doubleValue());
                    }
                }
                save(300, rows, benchmark);
            } catch (RuntimeException error) {
                log.warn("沪深300日线读取失败，沿用归档", error);
            }
        }
        var sessions = benchmark.headMap(through.toString(), true);
        result.put("沪深300", sessions);
        if (sessions.isEmpty()) {
            return new Prices(result, List.of("沪深300日线缺失，A 股窗口暂不结算"));
        }
        String last = sessions.lastKey();
        if (!last.equals(through.toString())) {
            warnings.add("沪深300可用收盘日截至 " + last);
        }
        var linked = IndustryRoutes.sectors();
        var needed = new LinkedHashSet<>(linked);
        for (var event : events) {
            if (event.sector() != null) {
                needed.add(event.sector());
                if (event.kind().equals("板块分化")) {
                    needed.add(event.name().split(" / ")[1]);
                }
            }
        }
        var missing = new ArrayList<String>();
        for (String name : needed) {
            var code = codes.get(name);
            if (code == null) {
                missing.add(name);
                continue;
            }
            var data = stored.computeIfAbsent(code, key -> new TreeMap<>());
            if (linked.contains(name)) {
                // One dated file per missing year. Never backfill membership or fund flows.
                int firstYear = Math.max(through.getYear() - 2, LocalDate.parse(sessions.firstKey()).getYear());
                for (int year = firstYear; year <= through.getYear(); year++) {
                    String from = year + "-01-01";
                    String first = sessions.ceilingKey(from);
                    if (first != null && first.startsWith(Integer.toString(year)) && !data.containsKey(first)) {
                        fetch(code, through, year, data);
                    }
                }
            }
            if (!data.containsKey(last)) {
                fetch(code, through, null, data);
            }
            if (!data.containsKey(last)) {
                missing.add(name);
            }
            result.put(name, data.headMap(last, true));
        }
        if (!missing.isEmpty()) {
            warnings.add("行业收盘数据未齐 · " + String.join("、", missing));
        }
        return new Prices(result, warnings);
    }

    private void fetch(int code, LocalDate through, Integer year, NavigableMap<String, Double> data) {
        if (Thread.currentThread().isInterrupted()) {
            return;
        }
        try {
            save(code, sectors.load(code, through, year), data);
        } catch (RuntimeException error) {
            log.warn("行业指数 {} {} 读取失败，保留归档", code, year == null ? "近期" : year, error);
        }
    }

    private void save(int code, Map<LocalDate, Double> rows, NavigableMap<String, Double> data) {
        rows.entrySet().removeIf(entry -> entry.getValue().equals(data.get(entry.getKey().toString())));
        if (!rows.isEmpty()) {
            archive.saveCloses(code, rows);
            rows.forEach((day, value) -> data.put(day.toString(), value));
        }
    }
}
