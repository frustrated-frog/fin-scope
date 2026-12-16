package com.finscope.service.discoveries;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.finscope.common.enums.discoveries.IndustryFeed;
import com.finscope.domain.discoveries.DiscoveryStudy.Event;
import com.finscope.domain.discoveries.DiscoveryTape.IndustryDay;
import com.finscope.domain.discoveries.IndustryHistory;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class StudyBookTest {
    private String day(int i) {
        return LocalDate.of(2026, 9, 1).plusDays(i).toString();
    }

    private Event event(int i, int value) {
        return new Event(i, day(i), "板块分化", "电池 / 能源金属", "电池", value, 26, 0, day(i) + "T17:00");
    }

    private StudyBook sample() {
        var days = new ArrayList<IndustryDay>();
        var dates = new TreeMap<String, Double>();
        var prices = new TreeMap<String, Double>();
        for (int i = 0; i <= 30; i++) {
            dates.put(day(i), 100d);
            prices.put(day(i), 90d + i);
            if (i != 13) {
                days.add(new IndustryDay(day(i), "881281", "电池", 1d, null, null, 2e8, .9));
            }
        }
        var partial = new TreeMap<>(dates);
        partial.remove(day(11));
        var records = List.of(event(2, 80), event(4, -60), event(9, 75), event(10, 50), event(30, 73));
        var track = new BitSet();
        dates.keySet().forEach(day -> track.set(MarketAnomalies.epochDay(day)));
        var analysis = new MarketAnomalies.Analysis(null, Map.of(records.getFirst().seriesKey(), track), records, Map.of());
        var input = new IndustryHistory(List.of(
                new IndustryHistory.Series("LC0", "碳酸锂", "元/吨", "能源金属", IndustryFeed.FUTURES, prices),
                new IndustryHistory.Series("lc", "碳酸锂", "原值", "能源金属", IndustryFeed.WARRANT, prices)), List.of());
        var scan = new DiscoveryService.Scan(input, analysis, null, days);
        Map<String, NavigableMap<String, Double>> index = Map.of("电池", prices, "能源金属", partial, "沪深300", dates);
        return new StudyBook(scan, index, records, List.of(), analysis.tracks(), day(30));
    }

    @Test
    void settlesExactSessionsWithoutJumpingOverGapsOrUsingUnfinishedControls() {
        var book = sample();
        assertFalse(book.settle().isEmpty());
        assertTrue(book.settle().isEmpty());
        assertEquals(java.util.Set.of(2L, 4L, 9L, 10L), book.completed());
        var result = book.review(10);
        assertEquals(List.of(1, 3, 5, 10, 20), result.windows().stream().map(w -> w.span()).toList());
        assertNull(result.windows().getFirst().outcome());
        assertEquals(day(11), result.windows().getFirst().end());
        var five = result.windows().get(2);
        assertEquals(day(15), five.end());
        assertEquals(5, five.outcome().left());
        assertEquals(0, five.outcome().right());
        assertNull(five.outcome().leftFlow());
        assertEquals(5, five.outcome().stock());
        assertEquals(5, five.outcome().material());
        assertEquals(1, five.similar().count());
        assertEquals(4, five.ordinary().count());
        assertNull(book.review(30).windows().getFirst().end());
    }

    @Test
    void preservesDistinctCommodityUnitsAndRequiresComparableFilings() {
        var reports = new ObjectMapper().createObjectNode();
        var firms = reports.putArray("companies");
        for (int i = 0; i < 6; i++) {
            var firm = firms.addObject().put("sector", "电池").put("profit", i);
            if (i != 5) {
                firm.put("priorProfit", 1);
            }
        }
        var view = IndustryRoutes.build(sample(), reports, List.of());
        var lithium = view.routes().getFirst();
        assertEquals(6, view.routes().size());
        assertEquals(21, lithium.dates().size());
        assertEquals(2, lithium.stages().get(3).earnings().profit());
        assertNull(lithium.stages().get(3).earnings().revenue());
        assertEquals(4.3478, lithium.periods().get(1).changes().getFirst());
        assertEquals(5, lithium.periods().get(1).changes().get(1));
        assertEquals(10, lithium.periods().get(1).flows().get(3));
        assertNull(lithium.periods().get(1).changes().get(4));
    }
}
