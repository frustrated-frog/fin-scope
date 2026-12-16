package com.finscope.service.discoveries;

import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.domain.discoveries.DiscoveryRadar;
import com.finscope.domain.discoveries.DiscoveryTape;
import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.domain.discoveries.IndustryHistory;
import org.junit.jupiter.api.Test;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class MarketAnomaliesTest {
    private static final LocalDateTime NOW = LocalDateTime.parse("2026-12-16T13:00");

    private String day(int ago) {
        return NOW.toLocalDate().minusDays(ago).toString();
    }

    private IndustryDay row(int ago, String name, Double share) {
        return new IndustryDay(day(ago), name, name, null, null, null, null, share);
    }

    private DiscoveryRadar scan(List<IndustryDay> rows) {
        var tape = new DiscoveryTape(List.of(), rows, List.of(), List.of());
        return MarketAnomalies.scan(tape, new IndustryHistory(List.of(), List.of()), NOW);
    }

    @Test
    void comparesOnlyValidJointDatesWithTodaysSpreadExcludedFromHistory() {
        var rows = new ArrayList<IndustryDay>();
        for (int i = 1; i <= 32; i++) {
            rows.add(row(i, "电池", i == 1 ? .8381 : .3544));
            rows.add(row(i, "能源金属", i == 1 ? .2308 : i == 6 ? 1.2 : .5));
        }
        rows.add(row(0, "电池", 0d));
        var signal = scan(rows).signals().stream().filter(s -> s.kind().equals("板块分化")).findFirst().orElseThrow();
        assertEquals(List.of("电池", "能源金属"), signal.sectors().stream().map(IndustryDay::name).toList());
        assertEquals(30, signal.prior());
        assertEquals(0, signal.matches());
        assertEquals(60.73, signal.recent().get(day(1)));
        assertEquals(-14.56, signal.recent().get(day(2)));
        assertFalse(signal.recent().containsKey(day(6)));
        assertFalse(signal.recent().containsKey(day(0)));
    }

    @Test
    void handlesTiesMissingDaysAndThinHistoryConservatively() {
        var rows = new ArrayList<IndustryDay>();
        for (int i = 1; i <= 20; i++) {
            rows.add(row(i, "电池", i == 1 ? .01001 : .7));
        }
        assertEquals(0, scan(rows).checked());
        rows.add(row(21, "电池", .01002));
        assertTrue(scan(rows).signals().isEmpty());
        rows.add(row(21, "电池", .9));
        assertEquals(1, scan(rows).signals().size());
        rows.add(row(1, "能源金属", null));
        assertTrue(scan(rows).signals().stream().noneMatch(s -> s.kind().equals("板块分化")));
        rows.removeIf(r -> r.day().compareTo(day(5)) > 0);
        assertEquals(0, scan(rows).checked());
    }

    @Test
    void matchesClosingIntervalsAndUsesAbsoluteWarrantChangesEvenAfterZero() {
        var us = new TreeMap<String, Double>();
        var hk = new TreeMap<String, Double>();
        var stock = new TreeMap<String, Double>();
        for (int i = 1; i <= 180; i++) {
            us.put(day(i), i == 1 ? 90d : i == 2 ? 300d : 100d);
            if (i != 2) {
                hk.put(day(i), 100d);
            }
            stock.put(day(i), i == 1 ? 25d : 0d);
        }
        var tape = new DiscoveryTape(List.of(), List.of(), List.of(new DiscoveryTape.Series("IXIC", "美", us),
                new DiscoveryTape.Series("HSTECH", "港", hk)), List.of());
        var series = new IndustryHistory.Series("CU", "沪铜", "原值", "工业金属", IndustryFeed.WARRANT, stock);
        var signals = MarketAnomalies.scan(tape, new IndustryHistory(List.of(series), List.of()), NOW).signals();
        assertEquals(2, signals.size());
        assertEquals(126, signals.getFirst().prior());
        assertEquals(32, signals.getFirst().recent().size());
        assertEquals(-10, signals.getFirst().recent().get(day(1)));
        assertEquals(25, signals.getLast().recent().get(day(1)));
    }
}
