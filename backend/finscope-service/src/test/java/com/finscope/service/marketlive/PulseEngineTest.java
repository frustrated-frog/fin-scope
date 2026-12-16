package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteLine.Bar;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class PulseEngineTest {
    private final LocalDate day = LocalDate.parse("2026-12-16");
    private final Map<String, MinuteLine> lines = new LinkedHashMap<>();

    private MinuteLine line(String key, double from, double to) {
        var bars = new TreeMap<Integer, Bar>();
        for (int i = 570; i <= 620; i++) {
            bars.put(i, new Bar(i < 596 ? from : to, i < 596 ? 100d : 200d));
        }
        var result = new MinuteLine(key, key, day, 100, bars);
        lines.put(key, result);
        return result;
    }

    @Test
    void requiresConsecutiveBarsInBothWindowsAndNeverCrossesLunch() {
        var s = line("hs_600519", 100, 102);
        s.bars().put(690, new Bar(100, 2d));
        s.bars().put(781, new Bar(104, 3d));
        s.bars().put(782, new Bar(105, null));
        var engine = new PulseEngine(lines, Map.of(), 0);
        var row = engine.frame(600, 5).rows().getFirst();
        assertEquals(2, row.moves().get(2));
        assertEquals(1000d, row.amount());
        assertEquals(2, row.multiple());
        assertEquals(1, engine.frame(600, 5).signals().size());
        assertNull(engine.frame(781, 1).rows().getFirst().moves().getFirst());
        assertNull(engine.frame(782, 1).rows().getFirst().amount());
        s.bars().remove(599);
        var gap = new PulseEngine(lines, Map.of(), 0).frame(600, 5).rows().getFirst();
        assertNull(gap.moves().get(2));
        assertNull(gap.multiple());
        assertNull(gap.amount());
        assertNull(gap.phase());
    }

    @Test
    void comparesPairedRanksAndRequiresConfirmationForRotationAndBreadth() {
        line("sh000300", 100, 100);
        line("bk_A", 100, 101);
        line("bk_B", 102, 99);
        line("bk_C", 100.1, 100.6);
        line("bk_D", 100.2, 100.2);
        line("bk_E", 100.3, 100.3);
        line("bk_F", 100.4, 100.4);
        var samples = Map.of(595, Map.of("bk_C", new Breadth(22, 78, .1, 10)),
                600, Map.of("bk_C", new Breadth(72, 28, .6, 12)));
        var result = new PulseEngine(lines, samples, 6).frame(600, 5);
        assertEquals(6, result.ranked());
        var leader = result.rows().get(1);
        assertEquals("切换", leader.phase());
        assertEquals("bk_B", leader.counterpart());
        assertEquals(6, leader.before());
        assertEquals(1, leader.rank());
        assertEquals("退潮", result.rows().get(2).phase());
        assertEquals("扩散", result.rows().get(3).phase());
        line("bk_B", 99, 99);
        line("bk_C", 100.1, 101.5);
        var changed = new PulseEngine(lines, samples, 6).frame(600, 5);
        assertNull(changed.rows().get(3).upNow());
        assertEquals("启动", changed.rows().get(3).phase());
        lines.get("bk_F").bars().remove(597);
        assertEquals(5, new PulseEngine(lines, samples, 6).frame(600, 5).ranked());
        assertEquals(0, new PulseEngine(lines, samples, 8).frame(600, 5).ranked());
    }

    @Test
    void groupsSimultaneousMovesBySideAndUniverseWithoutDiscardingDetail() {
        line("bk_A", 100, 103);
        line("bk_B", 100, 101);
        line("bk_C", 100, 98);
        line("hs_600001", 100, 104);
        var frame = new PulseEngine(lines, Map.of(), 3).frame(600, 5);
        assertEquals(4, frame.rows().size());
        assertEquals(3, frame.signals().size());
        var event = frame.signals().stream().filter(e -> e.code().equals("bk_A")).findFirst().orElseThrow();
        assertEquals(List.of("bk_B"), event.related());
        assertEquals("急升", event.phase());
    }

    @Test
    void setsTheCorrectTargetDuringBreaksHolidaysAndBeforeOpen() {
        assertEquals(day, LiveSession.reference(day.atTime(9, 29)));
        assertEquals(day.plusDays(1), LiveSession.reference(day.atTime(9, 30)));
        assertEquals(690, LiveSession.at(day.atTime(12, 0), day).minute());
        assertFalse(LiveSession.at(day.atTime(13, 0), day).polling());
        assertTrue(LiveSession.at(day.atTime(13, 1), day).polling());
        assertEquals(900, LiveSession.at(day.atTime(15, 1), day).minute());
        assertFalse(LiveSession.at(LocalDateTime.of(2026, 12, 19, 10, 0), day).polling());
    }
}
