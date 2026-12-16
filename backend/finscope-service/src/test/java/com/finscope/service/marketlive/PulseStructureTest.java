package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.LivePanel.Breadth;
import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteLine.Bar;
import com.finscope.domain.marketlive.PulseStructure.Contrast;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class PulseStructureTest {
    private final Map<String, MinuteLine> lines = new HashMap<>();

    private MinuteLine line(String code, double move) {
        var line = new MinuteLine(code, code, LocalDate.of(2026, 12, 16), 100, new TreeMap<>());
        for (int t = 570; t <= 900; t++) {
            if (MinuteLine.tradingMinute(t)) {
                double amount = !code.equals("bk_A") ? 100 : t <= 590 ? 300 : t <= 595 ? 200 : 100;
                line.bars().put(t, new Bar(t <= 595 ? 100 : 100 + move, amount));
            }
        }
        lines.put(code, line);
        return line;
    }

    private StructureEngine sample() {
        line("sh000300", .2);
        line("bk_A", .4);
        for (int i = 1; i < 6; i++) {
            line("bk_" + i, -.3);
        }
        var width = Map.of(600, Map.of("bk_A", new Breadth(1, 9, .4, 3)));
        return new StructureEngine(new PulseEngine(lines, width, 6));
    }

    @Test
    void readsOnlyVisibleSplitsAndValidatedDivergenceEvidence() {
        var engine = sample();
        assertTrue(engine.read(595, 5).splits().isEmpty());
        var result = engine.read(596, 5);
        assertEquals(1, result.splits().size());
        assertEquals(-.3, result.current().median());
        assertEquals(5, result.current().down());
        assertNull(result.current().rest()); // all tied at the start
        assertEquals(List.of("逆势走强", "缩量新高"), result.contrasts().stream().map(Contrast::kind).toList());
        assertEquals(List.of(.4, 10d), engine.read(600, 5).contrasts().getLast().evidence());
        lines.get("bk_A").bars().remove(571);
        var gap = new StructureEngine(new PulseEngine(lines, Map.of(), 6)).read(596, 5);
        assertEquals(1, gap.contrasts().size());
    }

    @Test
    void sharesUsePairedNonzeroDenominatorsAndNeverSwitchUniverseForOlderData() {
        var engine = sample();
        var windows = engine.read(600, 5).windows();
        assertEquals(List.of(585, 590, 595, 600), windows.ends());
        assertEquals(List.of(4000d, 4000d, 3500d, 3000d), windows.totals());
        assertEquals(List.of(37.5, 37.5, 100000d / 3500, 50000d / 3000),
                windows.shares().stream().filter(s -> s.code().equals("bk_A")).findFirst().orElseThrow().percent());
        assertNull(engine.read(781, 5).sessions());
        assertNull(engine.read(785, 5).windows());
        assertEquals(List.of(690, 785), engine.read(785, 5).sessions().ends());
        lines.get("bk_1").bars().put(592, new Bar(100, null));
        lines.get("bk_2").bars().remove(588);
        var reduced = new StructureEngine(new PulseEngine(lines, Map.of(), 6)).read(600, 5).windows();
        assertEquals(5, reduced.shares().size());
        assertEquals(List.of(595, 600), reduced.ends());
        assertNull(new StructureEngine(new PulseEngine(lines, Map.of(), 7)).read(600, 5).windows());
        lines.values().forEach(l -> l.bars().put(600, new Bar(100, 0d)));
        assertNull(new StructureEngine(new PulseEngine(lines, Map.of(), 6)).read(600, 1).windows());
    }
}
