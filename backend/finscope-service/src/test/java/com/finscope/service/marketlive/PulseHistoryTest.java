package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteSample;
import com.finscope.domain.marketlive.PulseHistory;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.HashMap;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class PulseHistoryTest {
    private final LocalDate day = LocalDate.parse("2026-12-16");

    private MinuteLine line(String code, double move) {
        var bars = new TreeMap<Integer, MinuteLine.Bar>();
        for (int t = 570; t <= 580; t++) {
            bars.put(t, new MinuteLine.Bar(100 + (t - 570) * move, 10d));
        }
        return new MinuteLine(code, code, day, 100, bars);
    }

    private PulseHistory.Reading first(PulseHistory result) {
        return result.rows().stream().filter(r -> r.code().equals("bk_0")).findFirst().orElseThrow();
    }

    @Test
    void measuresSameMinuteMagnitudeWithTiesMissingPeersAndOptionalIndexDirection() {
        Map<String, MinuteLine> lines = new HashMap<>();
        lines.put("sh000300", line("sh000300", .2));
        for (int i = 0; i < 5; i++) {
            lines.put("bk_" + i, line("bk_" + i, i == 0 ? -.5 : 0));
        }
        var live = new PulseEngine(lines, Map.of(), 5);
        var past = new HashMap<LocalDate, Map<String, MinuteSample>>();
        for (int i = 1; i <= 10; i++) {
            var data = new HashMap<String, MinuteSample>();
            lines.forEach((code, l) -> data.put(code, MinuteSample.from(l)));
            data.put("bk_0", MinuteSample.from(line("bk_0", .05)));
            past.put(day.minusDays(i), data);
        }
        var engine = new HistoryEngine(575, 5);
        var row = first(engine.read(live, past, false));
        assertEquals(-2.5, row.move().value());
        assertEquals(100d, row.move().percentile());
        assertEquals(-4, row.rank().value());
        assertEquals(50d, row.amount().percentile());
        assertEquals(-5, row.streak().value());
        var prior = past.get(day.minusDays(1));
        prior.remove("bk_1");
        prior.get("bk_0").amounts()[5] = Double.NaN;
        prior.put("sh000300", MinuteSample.from(line("sh000300", -.2)));
        var partial = first(engine.read(live, past, false));
        assertNull(partial.rank().percentile());
        assertEquals(9, partial.amount().count());
        assertEquals(10, partial.move().count());
        assertNull(first(engine.read(live, past, true)).move().percentile());
        assertTrue(new HistoryEngine(781, 1).read(live, past, false).rows().isEmpty());
        assertTrue(new HistoryEngine(570, 1).read(live, past, false).rows().isEmpty());
    }
}
